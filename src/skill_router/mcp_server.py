"""Zero-dependency stdio MCP Server (supports both NDJSON and Content-Length framing)."""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

from . import __version__
from .config import load_config, log_error
from .feedback import apply_manual_feedback, get_stats_summary, record_accept
from .indexer import build_global_index
from .scanner import scan_workspace_skills
from .scorer import route_prompt

PROTOCOL_VERSION = "2024-11-05"

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "route_skills",
        "description": (
            "Search all installed local Agent Skills (including skills excluded by context budget limits) "
            "using bilingual intent matching, workspace tech-stack awareness, usage preference weighting, "
            "and optional semantic rerank. Call this before starting specialized tasks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Natural-language task description in Chinese or English.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Optional current workspace directory for tech-stack awareness and project-local skills.",
                },
                "top_k": {
                    "type": "integer",
                    "description": "Maximum number of skill candidates to return (default 4, max 10).",
                    "minimum": 1,
                    "maximum": 10,
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_skill",
        "description": (
            "Safely read the full SKILL.md content of an indexed local skill by exact name "
            "and automatically record a positive acceptance signal for ranking."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Exact skill name returned by route_skills.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Optional workspace directory if reading a project-local skill.",
                },
            },
            "required": ["name"],
        },
    },
    {
        "name": "skill_feedback",
        "description": (
            "Adjust local ranking preference for a skill: like (boost), dislike (demote), "
            "mute (never recommend), unmute, or reset."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Skill name to update.",
                },
                "action": {
                    "type": "string",
                    "enum": ["like", "dislike", "mute", "unmute", "reset"],
                    "description": "Feedback action to apply.",
                },
            },
            "required": ["name", "action"],
        },
    },
    {
        "name": "router_stats",
        "description": (
            "Return summary statistics of indexed local skills, source breakdown, "
            "most accepted skills, and muted skills."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


def _tool_route_skills(args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    cwd = str(args.get("cwd") or "").strip()
    top_k_raw = args.get("top_k")
    top_k = max(1, min(10, int(top_k_raw))) if top_k_raw is not None else 4
    res = route_prompt(
        prompt=query,
        cwd=cwd,
        use_dedup=False,
        active_agent="mcp",
        top_k=top_k,
        record_stats=True,
    )
    return {
        "skipped": res.get("skipped", False),
        "reason": res.get("reason", ""),
        "workspace": res.get("workspace", {}),
        "candidates": res.get("candidates", []),
    }


def _tool_read_skill(args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    name = str(args.get("name") or "").strip()
    cwd = str(args.get("cwd") or "").strip()
    if not name:
        return {"error": "Parameter 'name' is required."}, True

    cfg = load_config([cwd] if cwd else None)
    idx = build_global_index(force=False, active_agent="mcp", config=cfg)
    ws_skills = scan_workspace_skills([cwd]) if cwd else []

    # Whitelist lookup only — prevents path traversal
    skill_entry: dict[str, Any] | None = None
    for sk in ws_skills + idx.get("skills", []):
        if sk["name"] == name:
            skill_entry = sk
            break

    if skill_entry is None:
        return {"error": f"Skill '{name}' not found in indexed local skills."}, True

    skill_path = pathlib.Path(skill_entry["path"])
    if not skill_path.is_file():
        return {"error": f"Skill file no longer exists: {skill_path}"}, True

    content = skill_path.read_text(encoding="utf-8", errors="replace")
    if cfg.get("feedback", {}).get("enabled", True):
        record_accept(name)

    return {
        "name": name,
        "path": str(skill_path),
        "source": skill_entry.get("source", ""),
        "content": content,
    }, False


def _tool_skill_feedback(args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    name = str(args.get("name") or "").strip()
    action = str(args.get("action") or "").strip().lower()
    res = apply_manual_feedback(name, action)
    return res, res.get("status") != "ok"


def _tool_router_stats() -> dict[str, Any]:
    cfg = load_config()
    idx = build_global_index(force=False, active_agent="mcp", config=cfg)
    by_source: dict[str, int] = {}
    for sk in idx.get("skills", []):
        src = sk.get("source") or "unknown"
        by_source[src] = by_source.get(src, 0) + 1
    return {
        "version": __version__,
        "skill_count": idx.get("skill_count", 0),
        "sources": by_source,
        "usage": get_stats_summary(),
    }


def dispatch_jsonrpc(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 request and return response dict (or None for notifications)."""
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized" or (req_id is None and str(method).startswith("notifications/")):
        return None

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        client_proto = str(params.get("protocolVersion") or PROTOCOL_VERSION)
        return ok(
            {
                "protocolVersion": client_proto,
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": "skill-auto-router",
                    "version": __version__,
                },
            }
        )

    if method == "ping":
        return ok({})

    if method == "tools/list":
        return ok({"tools": TOOLS_SPEC})

    if method == "tools/call":
        tname = str(params.get("name") or "")
        targs = params.get("arguments") or {}
        if not isinstance(targs, dict):
            targs = {}

        try:
            is_error = False
            if tname == "route_skills":
                result_obj = _tool_route_skills(targs)
            elif tname == "read_skill":
                result_obj, is_error = _tool_read_skill(targs)
            elif tname == "skill_feedback":
                result_obj, is_error = _tool_skill_feedback(targs)
            elif tname == "router_stats":
                result_obj = _tool_router_stats()
            else:
                return err(-32601, f"Unknown tool: {tname}")

            return ok(
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result_obj, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": is_error,
                }
            )
        except Exception as exc:
            log_error(f"MCP tool '{tname}' failed: {exc!r}")
            return ok(
                {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                    "isError": True,
                }
            )

    if req_id is None:
        return None
    return err(-32601, f"Method not found: {method}")


def _read_mcp_message(stdin_buf: Any) -> tuple[dict[str, Any] | None, str]:
    """
    Read one JSON-RPC message supporting both:
      - Content-Length header framing (LSP / classic MCP stdio)
      - Newline-delimited JSON (MCP 2024-11-05+ stdio)
    Returns (parsed_dict_or_None_on_EOF, framing_mode).
    """
    while True:
        first_line = stdin_buf.readline()
        if not first_line:
            return None, "ndjson"
        stripped = first_line.strip()
        if not stripped:
            continue

        lower = stripped.lower()
        if lower.startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            # Drain remaining headers until blank line
            while True:
                hdr = stdin_buf.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stdin_buf.read(length)
            if not body:
                return None, "content-length"
            return json.loads(body.decode("utf-8", errors="replace")), "content-length"

        # NDJSON line
        return json.loads(stripped.decode("utf-8", errors="replace")), "ndjson"


def _write_mcp_message(stdout_buf: Any, payload: dict[str, Any], framing: str) -> None:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if framing == "content-length":
        header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        stdout_buf.write(header + raw)
    else:
        stdout_buf.write(raw + b"\n")
    stdout_buf.flush()


def serve_mcp_stdio() -> int:
    stdin_buf = sys.stdin.buffer
    stdout_buf = sys.stdout.buffer
    while True:
        try:
            msg, framing = _read_mcp_message(stdin_buf)
            if msg is None:
                return 0
            resp = dispatch_jsonrpc(msg)
            if resp is not None:
                _write_mcp_message(stdout_buf, resp, framing)
        except json.JSONDecodeError as exc:
            log_error(f"MCP JSON decode error: {exc!r}")
        except KeyboardInterrupt:
            return 0
        except Exception as exc:
            log_error(f"MCP server loop error: {exc!r}")
            return 0
