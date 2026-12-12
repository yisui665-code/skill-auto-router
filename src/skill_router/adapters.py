"""Multi-agent Hook protocol adapters (Antigravity, Claude Code, WorkBuddy, Qwen Code, Gemini CLI, Codex, Cursor)."""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

from .config import load_config, log_error
from .feedback import record_accept
from .indexer import build_global_index
from .scanner import scan_workspace_skills
from .scorer import build_injection_message, route_prompt


def detect_agent_and_event(
    payload: dict[str, Any],
    explicit_agent: str = "auto",
) -> tuple[str, str]:
    """Identify (agent_name, event_name) from hook stdin JSON and optional CLI override."""
    exp = (explicit_agent or "auto").strip().lower()
    event = str(
        payload.get("hookEventName")
        or payload.get("hook_event_name")
        or payload.get("event")
        or ""
    ).strip()

    if exp != "auto":
        if not event:
            default_events = {
                "antigravity": "PreInvocation",
                "claude": "UserPromptSubmit",
                "workbuddy": "UserPromptSubmit",
                "qwen": "UserPromptSubmit",
                "gemini": "BeforeAgent",
                "codex": "UserPromptSubmit",
                "cursor": "beforeSubmitPrompt",
            }
            event = default_events.get(exp, "UserPromptSubmit")
        return exp, event

    # Auto-detect from payload keys / event names
    if "lastUserInput" in payload or event == "PreInvocation":
        return "antigravity", event or "PreInvocation"
    if event == "BeforeAgent":
        return "gemini", "BeforeAgent"
    if event in ("sessionStart", "beforeSubmitPrompt") or "cursor_version" in payload or "workspace_roots" in payload:
        return "cursor", event or "beforeSubmitPrompt"
    if event == "PostToolUse":
        return "claude", "PostToolUse"
    if event == "UserPromptSubmit" or "prompt" in payload:
        return "claude", event or "UserPromptSubmit"

    return "antigravity", event or "PreInvocation"


def _extract_candidate_paths_from_tool_input(obj: Any) -> list[str]:
    found: list[str] = []
    if isinstance(obj, str):
        if "SKILL.md" in obj or obj.endswith(".md"):
            found.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in ("path", "file_path", "filepath", "target_file", "file", "skill", "skill_name"):
                if isinstance(v, str) and v.strip():
                    found.append(v.strip())
            elif isinstance(v, (dict, list)):
                found.extend(_extract_candidate_paths_from_tool_input(v))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_extract_candidate_paths_from_tool_input(item))
    return found


def handle_post_tool_use(payload: dict[str, Any], active_agent: str) -> dict[str, Any]:
    """Capture automatic skill acceptance when an agent reads a recommended SKILL.md."""
    tool_input = payload.get("tool_input") or payload.get("toolInput") or {}
    raw_items = _extract_candidate_paths_from_tool_input(tool_input)
    if not raw_items:
        return {}

    cwd = str(payload.get("cwd") or "")
    cfg = load_config([cwd] if cwd else None)
    if not cfg.get("feedback", {}).get("enabled", True):
        return {}

    index = build_global_index(force=False, active_agent=active_agent, config=cfg)
    ws_skills = scan_workspace_skills([cwd]) if cwd else []
    all_skills = ws_skills + index.get("skills", [])

    path_to_name: dict[str, str] = {}
    name_set: set[str] = set()
    for sk in all_skills:
        name = sk["name"]
        name_set.add(name)
        try:
            path_to_name[str(pathlib.Path(sk["path"]).resolve()).lower()] = name
        except Exception:
            path_to_name[str(sk["path"]).lower()] = name

    recorded: set[str] = set()
    for item in raw_items:
        if item in name_set and item not in recorded:
            record_accept(item)
            recorded.add(item)
            continue
        try:
            resolved = str(pathlib.Path(item).resolve()).lower()
        except Exception:
            resolved = item.lower()
        if resolved in path_to_name:
            sname = path_to_name[resolved]
            if sname not in recorded:
                record_accept(sname)
                recorded.add(sname)
            continue
        # Fallback: match .../skills/<skill-name>/SKILL.md
        norm_p = item.replace("\\", "/")
        if norm_p.endswith("/SKILL.md"):
            parent_name = norm_p.split("/")[-2]
            if parent_name in name_set and parent_name not in recorded:
                record_accept(parent_name)
                recorded.add(parent_name)
    return {}


def handle_cursor_hook(payload: dict[str, Any], event: str) -> dict[str, Any]:
    """Cursor hook adapter: sessionStart injects concise routing guide; beforeSubmitPrompt always continues."""
    if event == "sessionStart":
        ws_roots = payload.get("workspace_roots") or []
        if not isinstance(ws_roots, list):
            ws_roots = []
        cwd = str(payload.get("cwd") or (ws_roots[0] if ws_roots else ""))
        cfg = load_config([str(p) for p in ws_roots] if ws_roots else ([cwd] if cwd else None))
        idx = build_global_index(force=False, active_agent="cursor", config=cfg)
        count = idx.get("skill_count", 0)
        guide = (
            f"[skill-auto-router] {count} local skills are indexed across your system. "
            "For specialized tasks (design, 3D, video, game dev, debugging, workflows), run the "
            "`route_skills` MCP tool or `skill-router query \"<task>\"` before acting, evaluate the "
            "returned candidates, and read matching `SKILL.md` files."
        )
        return {"continue": True, "additional_context": guide}

    return {"continue": True}


def handle_hook_payload(
    payload: dict[str, Any],
    explicit_agent: str = "auto",
    output_format: str = "json",
) -> tuple[dict[str, Any] | str, str]:
    """
    Process a hook JSON payload and return (response_payload_or_text, detected_agent).
    """
    agent, event = detect_agent_and_event(payload, explicit_agent=explicit_agent)

    if event == "PostToolUse":
        return handle_post_tool_use(payload, agent), agent

    if agent == "cursor":
        return handle_cursor_hook(payload, event), agent

    prompt = str(
        payload.get("lastUserInput")
        or payload.get("prompt")
        or payload.get("user_prompt")
        or ""
    )
    conv_id = str(
        payload.get("conversationId")
        or payload.get("session_id")
        or payload.get("conversation_id")
        or ""
    )
    cwd = str(payload.get("cwd") or "")
    ws_paths_raw = payload.get("workspacePaths") or payload.get("workspace_roots") or []
    ws_paths = [str(p) for p in ws_paths_raw] if isinstance(ws_paths_raw, list) else []

    # Antigravity PreInvocation may fire multiple times per turn -> dedup enabled
    use_dedup = agent == "antigravity" or bool(payload.get("invocationNum"))

    res = route_prompt(
        prompt=prompt,
        cwd=cwd,
        workspace_paths=ws_paths,
        conversation_id=conv_id,
        use_dedup=use_dedup,
        active_agent=agent,
        record_stats=True,
    )

    candidates = res.get("candidates", [])
    if not candidates:
        return ("" if output_format == "text" else {}), agent

    msg = build_injection_message(
        candidates=candidates,
        prompt=prompt,
        agent=agent,
        ws_ctx=res.get("workspace"),
    )

    if output_format == "text":
        return msg, agent

    if agent == "antigravity":
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": msg,
                    }
                }
            ]
        }, agent

    if agent == "gemini":
        return {
            "hookSpecificOutput": {
                "hookEventName": "BeforeAgent",
                "additionalContext": msg,
            }
        }, agent

    # Claude Code, WorkBuddy/CodeBuddy, Qwen Code, Codex CLI (UserPromptSubmit)
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": msg,
        }
    }, agent


def run_hook_stdio(explicit_agent: str = "auto", output_format: str = "json") -> int:
    """Read hook JSON from stdin, write protocol-compliant response to stdout, always exit 0."""
    detected_agent = explicit_agent
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace").strip()
        if not raw:
            fallback = '{"continue": true}\n' if explicit_agent == "cursor" else "{}\n"
            sys.stdout.buffer.write(fallback.encode("utf-8"))
            sys.stdout.buffer.flush()
            return 0

        payload = json.loads(raw)
        if not isinstance(payload, dict):
            payload = {}

        out, detected_agent = handle_hook_payload(
            payload=payload,
            explicit_agent=explicit_agent,
            output_format=output_format,
        )
        if isinstance(out, str):
            text = (out + "\n") if out else ""
            sys.stdout.buffer.write(text.encode("utf-8"))
        else:
            sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()
        return 0
    except Exception as exc:
        log_error(f"Unhandled hook exception ({detected_agent}): {exc!r}")
        if detected_agent == "cursor":
            sys.stdout.buffer.write(b'{"continue": true}\n')
        elif output_format == "text":
            pass
        else:
            sys.stdout.buffer.write(b"{}\n")
        sys.stdout.buffer.flush()
        return 0
