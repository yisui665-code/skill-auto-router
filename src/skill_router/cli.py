"""Unified CLI entry point for hooks, queries, indexing, MCP server, feedback, stats, and diagnostics."""

from __future__ import annotations

import argparse
import json
import pathlib
import platform
import sys
import time
from typing import Any

from . import __version__
from .adapters import run_hook_stdio
from .config import (
    get_alias_source_paths,
    get_cache_dir,
    get_config_path,
    get_data_dir,
    get_index_path,
    get_repo_root,
    load_config,
)
from .feedback import apply_manual_feedback, get_stats_summary
from .indexer import build_global_index
from .mcp_server import serve_mcp_stdio
from .scanner import get_home_dir
from .scorer import route_prompt
from .workspace import detect_workspace_context

SUBCOMMANDS = {"hook", "query", "index", "mcp", "feedback", "stats", "doctor", "install", "uninstall"}


def _ensure_utf8_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _cmd_query(
    query: str,
    cwd: str = "",
    agent: str = "auto",
    top_k: int | None = None,
    record_stats: bool = False,
) -> int:
    t0 = time.perf_counter()
    res = route_prompt(
        prompt=query,
        cwd=cwd,
        use_dedup=False,
        active_agent=agent,
        top_k=top_k,
        record_stats=record_stats,
    )
    res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_index(force: bool = False, build_semantic: bool = False, agent: str = "auto") -> int:
    t0 = time.perf_counter()
    cfg = load_config()
    data = build_global_index(force=force, active_agent=agent, config=cfg, build_semantic=build_semantic)
    dt_ms = (time.perf_counter() - t0) * 1000
    with_zh = sum(1 for s in data["skills"] if s.get("zh_summary") or s.get("triggers"))
    by_source: dict[str, int] = {}
    for s in data["skills"]:
        src = s.get("source", "unknown")
        by_source[src] = by_source.get(src, 0) + 1
    out: dict[str, Any] = {
        "status": "ok",
        "version": __version__,
        "index_path": str(get_index_path(data.get("scope", "auto"))),
        "skill_count": data["skill_count"],
        "zh_enriched_count": with_zh,
        "sources": by_source,
        "elapsed_ms": round(dt_ms, 1),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _cmd_stats(cwd: str = "") -> int:
    cfg = load_config([cwd] if cwd else None)
    idx = build_global_index(force=False, config=cfg)
    ws_ctx = detect_workspace_context([cwd]) if cwd else {}
    by_family: dict[str, int] = {}
    for sk in idx.get("skills", []):
        fam = sk.get("agent_family") or "unknown"
        by_family[fam] = by_family.get(fam, 0) + 1
    out = {
        "version": __version__,
        "data_dir": str(get_data_dir()),
        "skill_count": idx.get("skill_count", 0),
        "by_agent_family": by_family,
        "workspace": ws_ctx,
        "usage": get_stats_summary(),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _detect_installed_agents() -> dict[str, bool]:
    home = get_home_dir()
    return {
        "antigravity": (home / ".gemini" / "config").is_dir(),
        "claude": (home / ".claude").is_dir(),
        "workbuddy": (home / ".codebuddy").is_dir() or (home / ".workbuddy").is_dir(),
        "qwen": (home / ".qwen").is_dir(),
        "gemini": (home / ".gemini").is_dir(),
        "codex": (home / ".codex").is_dir(),
        "cursor": (home / ".cursor").is_dir(),
        "kimi": (home / ".kimi").is_dir(),
        "trae": (home / ".trae").is_dir(),
        "opencode": (home / ".config" / "opencode").is_dir() or (home / ".opencode").is_dir(),
    }


def _cmd_doctor(cwd: str = "") -> int:
    t0 = time.perf_counter()
    cfg = load_config([cwd] if cwd else None)
    idx = build_global_index(force=False, config=cfg)
    dt_ms = (time.perf_counter() - t0) * 1000
    detected = _detect_installed_agents()
    repo_root = get_repo_root()
    py_cmd = "python" if platform.system() == "Windows" else "python3"
    route_script = str((repo_root / "scripts" / "route_hook.py").resolve())

    report = {
        "version": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "data_dir": str(get_data_dir()),
        "cache_dir": str(get_cache_dir()),
        "config_path": str(get_config_path()),
        "alias_sources": [str(p) for p in get_alias_source_paths([cwd] if cwd else None)],
        "detected_agents": [k for k, v in detected.items() if v],
        "skill_count": idx.get("skill_count", 0),
        "index_load_ms": round(dt_ms, 1),
        "workspace_detected": detect_workspace_context([cwd]) if cwd else {},
        "semantic_enabled": bool(cfg.get("semantic", {}).get("enabled", False)),
        "mcp_snippet": {
            "mcpServers": {
                "skill-auto-router": {
                    "command": py_cmd,
                    "args": ["-X", "utf8", route_script, "--mcp"],
                }
            }
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _delegate_installer(argv: list[str], uninstall: bool = False) -> int:
    repo_root = get_repo_root()
    inst_path = repo_root / "scripts" / "install.py"
    if not inst_path.is_file():
        print(json.dumps({"status": "error", "message": f"Installer not found: {inst_path}"}))
        return 1
    import importlib.util

    spec = importlib.util.spec_from_file_location("_sar_installer", str(inst_path))
    if spec is None or spec.loader is None:
        return 1
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    extra = ["--uninstall"] + argv if uninstall and "--uninstall" not in argv else argv
    return int(mod.main(extra))


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdout()
    raw_args = list(sys.argv[1:] if argv is None else argv)

    # Subcommand mode
    if raw_args and raw_args[0] in SUBCOMMANDS:
        cmd = raw_args[0]
        rest = raw_args[1:]

        if cmd == "hook":
            p = argparse.ArgumentParser(prog="skill-router hook")
            p.add_argument("--agent", default="auto")
            p.add_argument("--format", dest="fmt", choices=["json", "text"], default="json")
            ns = p.parse_args(rest)
            return run_hook_stdio(explicit_agent=ns.agent, output_format=ns.fmt)

        if cmd == "query":
            p = argparse.ArgumentParser(prog="skill-router query")
            p.add_argument("prompt", nargs="+", help="Natural-language query text")
            p.add_argument("--cwd", default="")
            p.add_argument("--agent", default="auto")
            p.add_argument("--top-k", type=int, default=None)
            p.add_argument("--record-stats", action="store_true")
            ns = p.parse_args(rest)
            return _cmd_query(
                " ".join(ns.prompt),
                cwd=ns.cwd,
                agent=ns.agent,
                top_k=ns.top_k,
                record_stats=ns.record_stats,
            )

        if cmd == "index":
            p = argparse.ArgumentParser(prog="skill-router index")
            p.add_argument("--force", action="store_true")
            p.add_argument("--semantic", action="store_true")
            p.add_argument("--agent", default="auto")
            ns = p.parse_args(rest)
            return _cmd_index(force=ns.force, build_semantic=ns.semantic, agent=ns.agent)

        if cmd == "mcp":
            return serve_mcp_stdio()

        if cmd == "feedback":
            p = argparse.ArgumentParser(prog="skill-router feedback")
            p.add_argument("skill", nargs="?", default="")
            p.add_argument("--action", choices=["like", "dislike", "mute", "unmute", "reset"], required=True)
            p.add_argument("--all", dest="reset_all", action="store_true")
            ns = p.parse_args(rest)
            res = apply_manual_feedback(ns.skill, ns.action, reset_all=ns.reset_all)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("status") == "ok" else 1

        if cmd == "stats":
            p = argparse.ArgumentParser(prog="skill-router stats")
            p.add_argument("--cwd", default="")
            ns = p.parse_args(rest)
            return _cmd_stats(cwd=ns.cwd)

        if cmd == "doctor":
            p = argparse.ArgumentParser(prog="skill-router doctor")
            p.add_argument("--cwd", default="")
            ns = p.parse_args(rest)
            return _cmd_doctor(cwd=ns.cwd)

        if cmd == "install":
            return _delegate_installer(rest, uninstall=False)

        if cmd == "uninstall":
            return _delegate_installer(rest, uninstall=True)

    # Backward-compatible flat flag mode (used by hooks.json and legacy CLI calls)
    parser = argparse.ArgumentParser(description=f"Skill Auto Router v{__version__}")
    parser.add_argument("--query", type=str, default="", help="Run a one-shot routing query")
    parser.add_argument("--cwd", type=str, default="", help="Workspace path for context awareness")
    parser.add_argument("--agent", type=str, default="auto", help="Explicit agent adapter override")
    parser.add_argument("--format", dest="fmt", choices=["json", "text"], default="json")
    parser.add_argument("--top-k", type=int, default=None)
    parser.add_argument("--record-stats", action="store_true")
    parser.add_argument("--mcp", action="store_true", help="Run as stdio MCP server")
    parser.add_argument("--version", action="store_true")
    ns, _ = parser.parse_known_args(raw_args)

    if ns.version:
        print(__version__)
        return 0
    if ns.mcp:
        return serve_mcp_stdio()
    if ns.query:
        return _cmd_query(
            ns.query,
            cwd=ns.cwd,
            agent=ns.agent,
            top_k=ns.top_k,
            record_stats=ns.record_stats,
        )
    return run_hook_stdio(explicit_agent=ns.agent, output_format=ns.fmt)


if __name__ == "__main__":
    raise SystemExit(main())
