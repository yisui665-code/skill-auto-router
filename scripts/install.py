#!/usr/bin/env python3
"""
Cross-platform multi-agent installer, uninstaller, and diagnostics for skill-auto-router v2.0.

Supported targets:
  antigravity, claude, workbuddy, qwen, gemini, codex, cursor, kimi, trae, opencode, generic, mcp
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import platform
import shutil
import subprocess
import sys
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
SRC_DIR = REPO_ROOT / "src"
if SRC_DIR.is_dir() and str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from skill_router.config import get_data_dir  # noqa: E402
from skill_router.scanner import get_home_dir  # noqa: E402

MARKER_TOKEN = "skill-auto-router"
ALL_TARGETS = [
    "antigravity",
    "claude",
    "workbuddy",
    "qwen",
    "gemini",
    "codex",
    "cursor",
    "kimi",
    "trae",
    "opencode",
    "generic",
    "mcp",
]


def _pick_python_cmd() -> str:
    if platform.system() == "Windows":
        if shutil.which("python"):
            return "python"
        return sys.executable
    if shutil.which("python3"):
        return "python3"
    if shutil.which("python"):
        return "python"
    return sys.executable


def _quote_cmd_path(path: pathlib.Path) -> str:
    s = str(path)
    if " " in s:
        return f'"{s}"'
    return s


def _copy_runtime(dst_dir: pathlib.Path, dry_run: bool = False) -> None:
    items = [
        "plugin.json",
        "hooks.json",
        "rules",
        "skills",
        "scripts",
        "src",
        "data",
    ]
    if dry_run:
        return
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in items:
        src = REPO_ROOT / item
        if not src.exists():
            continue
        dst = dst_dir / item
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(
                src,
                dst,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".cache", "*.tmp"),
            )
        else:
            shutil.copy2(src, dst)


def _backup_file(path: pathlib.Path, dry_run: bool = False) -> None:
    if dry_run or not path.is_file():
        return
    bak = path.with_suffix(path.suffix + ".bak")
    shutil.copy2(path, bak)


def _read_json(path: pathlib.Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json(path: pathlib.Path, data: dict[str, Any], dry_run: bool = False) -> None:
    if dry_run:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _is_our_command(entry: Any) -> bool:
    if isinstance(entry, str):
        return MARKER_TOKEN in entry or "route_hook.py" in entry
    if isinstance(entry, dict):
        cmd = str(entry.get("command") or "")
        name = str(entry.get("name") or "")
        if MARKER_TOKEN in cmd or "route_hook.py" in cmd or MARKER_TOKEN in name:
            return True
        nested = entry.get("hooks")
        if isinstance(nested, list):
            return any(_is_our_command(h) for h in nested)
    return False


def _merge_claude_style_hooks(
    settings_path: pathlib.Path,
    hook_cmd: str,
    include_post_tool: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Idempotently merge UserPromptSubmit (+ optional PostToolUse) into Claude/WorkBuddy/Qwen settings.json."""
    _backup_file(settings_path, dry_run=dry_run)
    cfg = _read_json(settings_path)
    hooks = cfg.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        cfg["hooks"] = hooks

    # UserPromptSubmit
    ups = [e for e in hooks.get("UserPromptSubmit", []) if not _is_our_command(e)]
    ups.append(
        {
            "hooks": [
                {
                    "type": "command",
                    "command": hook_cmd,
                    "timeout": 10,
                }
            ]
        }
    )
    hooks["UserPromptSubmit"] = ups

    if include_post_tool:
        ptu = [e for e in hooks.get("PostToolUse", []) if not _is_our_command(e)]
        ptu.append(
            {
                "matcher": "Read|read_file|View|Skill",
                "hooks": [
                    {
                        "type": "command",
                        "command": hook_cmd,
                        "timeout": 5,
                    }
                ],
            }
        )
        hooks["PostToolUse"] = ptu

    _write_json(settings_path, cfg, dry_run=dry_run)
    return {"file": str(settings_path), "events": ["UserPromptSubmit"] + (["PostToolUse"] if include_post_tool else [])}


def _remove_claude_style_hooks(settings_path: pathlib.Path, dry_run: bool = False) -> bool:
    if not settings_path.is_file():
        return False
    _backup_file(settings_path, dry_run=dry_run)
    cfg = _read_json(settings_path)
    hooks = cfg.get("hooks")
    if not isinstance(hooks, dict):
        return False
    changed = False
    for ev in ("UserPromptSubmit", "PostToolUse", "BeforeAgent", "sessionStart"):
        if ev in hooks and isinstance(hooks[ev], list):
            filtered = [e for e in hooks[ev] if not _is_our_command(e)]
            if len(filtered) != len(hooks[ev]):
                changed = True
                if filtered:
                    hooks[ev] = filtered
                else:
                    hooks.pop(ev, None)
    if changed:
        _write_json(settings_path, cfg, dry_run=dry_run)
    return changed


def _merge_gemini_hooks(settings_path: pathlib.Path, hook_cmd: str, dry_run: bool = False) -> dict[str, Any]:
    _backup_file(settings_path, dry_run=dry_run)
    cfg = _read_json(settings_path)
    hooks = cfg.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        cfg["hooks"] = hooks
    ba = [e for e in hooks.get("BeforeAgent", []) if not _is_our_command(e)]
    ba.append(
        {
            "name": "skill-auto-router",
            "type": "command",
            "command": hook_cmd,
            "timeout": 10000,
        }
    )
    hooks["BeforeAgent"] = ba
    _write_json(settings_path, cfg, dry_run=dry_run)
    return {"file": str(settings_path), "events": ["BeforeAgent"]}


def _merge_codex_hooks(hooks_path: pathlib.Path, hook_cmd: str, dry_run: bool = False) -> dict[str, Any]:
    _backup_file(hooks_path, dry_run=dry_run)
    cfg = _read_json(hooks_path)
    ups = [e for e in cfg.get("UserPromptSubmit", []) if not _is_our_command(e)]
    ups.append(
        {
            "hooks": [
                {
                    "type": "command",
                    "command": hook_cmd,
                    "timeout": 10,
                }
            ]
        }
    )
    cfg["UserPromptSubmit"] = ups
    _write_json(hooks_path, cfg, dry_run=dry_run)
    return {"file": str(hooks_path), "events": ["UserPromptSubmit"]}


def _remove_codex_hooks(hooks_path: pathlib.Path, dry_run: bool = False) -> bool:
    if not hooks_path.is_file():
        return False
    _backup_file(hooks_path, dry_run=dry_run)
    cfg = _read_json(hooks_path)
    if "UserPromptSubmit" in cfg and isinstance(cfg["UserPromptSubmit"], list):
        filtered = [e for e in cfg["UserPromptSubmit"] if not _is_our_command(e)]
        if len(filtered) != len(cfg["UserPromptSubmit"]):
            if filtered:
                cfg["UserPromptSubmit"] = filtered
            else:
                cfg.pop("UserPromptSubmit", None)
            _write_json(hooks_path, cfg, dry_run=dry_run)
            return True
    return False


def _merge_cursor_hooks(hooks_path: pathlib.Path, hook_cmd: str, dry_run: bool = False) -> dict[str, Any]:
    _backup_file(hooks_path, dry_run=dry_run)
    cfg = _read_json(hooks_path)
    cfg.setdefault("version", 1)
    hooks = cfg.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        cfg["hooks"] = hooks
    ss = [e for e in hooks.get("sessionStart", []) if not _is_our_command(e)]
    ss.append({"command": hook_cmd, "timeout": 5000})
    hooks["sessionStart"] = ss
    _write_json(hooks_path, cfg, dry_run=dry_run)
    return {"file": str(hooks_path), "events": ["sessionStart"]}


def _install_skill_copy(skills_parent: pathlib.Path, dry_run: bool = False) -> str:
    dst = skills_parent / "skill-auto-router"
    src = REPO_ROOT / "skills" / "skill-auto-router"
    if not dry_run and src.is_dir():
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
    return str(dst)


def _uninstall_dir(path: pathlib.Path, dry_run: bool = False) -> bool:
    if path.exists():
        if not dry_run:
            shutil.rmtree(path)
        return True
    return False


def migrate_legacy_aliases(antigravity_plugin_dir: pathlib.Path, dry_run: bool = False) -> str:
    """Losslessly migrate legacy Antigravity scripts/aliases_zh.json into ~/.skill-auto-router/aliases.json."""
    legacy_file = antigravity_plugin_dir / "scripts" / "aliases_zh.json"
    if not legacy_file.is_file():
        return ""
    data_dir = get_data_dir()
    dst_aliases = data_dir / "aliases.json"
    bak_legacy = data_dir / "aliases_zh.legacy.bak.json"
    if dry_run:
        return f"would migrate {legacy_file} -> {dst_aliases}"
    data_dir.mkdir(parents=True, exist_ok=True)
    if not bak_legacy.exists():
        shutil.copy2(legacy_file, bak_legacy)
    if not dst_aliases.exists():
        shutil.copy2(legacy_file, dst_aliases)
        return f"migrated {legacy_file} -> {dst_aliases}"
    return f"preserved existing {dst_aliases} (legacy backup at {bak_legacy})"


def detect_available_targets() -> list[str]:
    home = get_home_dir()
    found: list[str] = []
    checks = [
        ("antigravity", home / ".gemini" / "config"),
        ("claude", home / ".claude"),
        ("workbuddy", home / ".codebuddy"),
        ("workbuddy", home / ".workbuddy"),
        ("qwen", home / ".qwen"),
        ("gemini", home / ".gemini"),
        ("codex", home / ".codex"),
        ("cursor", home / ".cursor"),
        ("kimi", home / ".kimi"),
        ("trae", home / ".trae"),
        ("opencode", home / ".config" / "opencode"),
    ]
    for name, path in checks:
        if path.is_dir() and name not in found:
            found.append(name)
    if not found:
        found.append("generic")
    return found


def install_targets(
    targets: list[str],
    dry_run: bool = False,
    link_repo: bool = False,
    migrate_legacy: bool = True,
) -> dict[str, Any]:
    home = get_home_dir()
    data_dir = get_data_dir()
    py_cmd = _pick_python_cmd()

    # Shared runtime location for non-plugin hook targets
    runtime_root = REPO_ROOT if link_repo else (data_dir / "runtime")
    need_shared_runtime = any(t != "antigravity" for t in targets)
    if need_shared_runtime and not link_repo:
        _copy_runtime(runtime_root, dry_run=dry_run)

    route_script = runtime_root / "scripts" / "route_hook.py"
    base_cmd = f"{py_cmd} -X utf8 {_quote_cmd_path(route_script)}"

    results: dict[str, Any] = {"status": "ok", "dry_run": dry_run, "actions": {}}

    for target in targets:
        if target == "antigravity":
            plug_dir = home / ".gemini" / "config" / "plugins" / "skill-auto-router"
            mig_msg = migrate_legacy_aliases(plug_dir, dry_run=dry_run) if migrate_legacy else ""
            _copy_runtime(plug_dir, dry_run=dry_run)
            # Ensure hooks.json uses platform-appropriate python command
            hooks_file = plug_dir / "hooks.json"
            if not dry_run and hooks_file.is_file():
                hdata = _read_json(hooks_file)
                if "skill-auto-router" in hdata:
                    hdata["skill-auto-router"]["PreInvocation"] = [
                        {
                            "type": "command",
                            "command": f"{py_cmd} -X utf8 scripts/route_hook.py",
                            "timeout": 10,
                        }
                    ]
                    _write_json(hooks_file, hdata, dry_run=False)
            results["actions"]["antigravity"] = {
                "plugin_dir": str(plug_dir),
                "migration": mig_msg,
            }

        elif target == "claude":
            cmd = f"{base_cmd} --agent claude"
            info = _merge_claude_style_hooks(home / ".claude" / "settings.json", cmd, include_post_tool=True, dry_run=dry_run)
            info["skill_dir"] = _install_skill_copy(home / ".claude" / "skills", dry_run=dry_run)
            results["actions"]["claude"] = info

        elif target == "workbuddy":
            cmd = f"{base_cmd} --agent workbuddy"
            cb_dir = home / ".codebuddy"
            info = _merge_claude_style_hooks(cb_dir / "settings.json", cmd, include_post_tool=True, dry_run=dry_run)
            info["skill_dir"] = _install_skill_copy(cb_dir / "skills", dry_run=dry_run)
            results["actions"]["workbuddy"] = info

        elif target == "qwen":
            cmd = f"{base_cmd} --agent qwen"
            q_dir = home / ".qwen"
            info = _merge_claude_style_hooks(q_dir / "settings.json", cmd, include_post_tool=False, dry_run=dry_run)
            info["skill_dir"] = _install_skill_copy(q_dir / "skills", dry_run=dry_run)
            results["actions"]["qwen"] = info

        elif target == "gemini":
            cmd = f"{base_cmd} --agent gemini"
            g_dir = home / ".gemini"
            info = _merge_gemini_hooks(g_dir / "settings.json", cmd, dry_run=dry_run)
            info["skill_dir"] = _install_skill_copy(g_dir / "skills", dry_run=dry_run)
            results["actions"]["gemini"] = info

        elif target == "codex":
            cmd = f"{base_cmd} --agent codex"
            c_dir = home / ".codex"
            info = _merge_codex_hooks(c_dir / "hooks.json", cmd, dry_run=dry_run)
            info["skill_dir"] = _install_skill_copy(c_dir / "skills", dry_run=dry_run)
            results["actions"]["codex"] = info

        elif target == "cursor":
            cmd = f"{base_cmd} --agent cursor"
            cur_dir = home / ".cursor"
            info = _merge_cursor_hooks(cur_dir / "hooks.json", cmd, dry_run=dry_run)
            info["skill_dir"] = _install_skill_copy(cur_dir / "skills", dry_run=dry_run)
            # Install Cursor rule template
            src_mdc = REPO_ROOT / "adapters" / "cursor" / "skill-auto-router.mdc"
            dst_mdc = cur_dir / "rules" / "skill-auto-router.mdc"
            if not dry_run and src_mdc.is_file():
                dst_mdc.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_mdc, dst_mdc)
            info["rule_file"] = str(dst_mdc)
            results["actions"]["cursor"] = info

        elif target == "kimi":
            k_dir = home / ".kimi"
            results["actions"]["kimi"] = {
                "skill_dir": _install_skill_copy(k_dir / "skills", dry_run=dry_run),
                "mode": "meta-skill+cli+mcp",
            }

        elif target == "trae":
            t_dir = home / ".trae"
            info: dict[str, Any] = {
                "skill_dir": _install_skill_copy(t_dir / "skills", dry_run=dry_run),
                "mode": "skill+rule+mcp",
            }
            src_rule = REPO_ROOT / "adapters" / "trae" / "skill-auto-router-rule.md"
            dst_rule = t_dir / "rules" / "skill-auto-router-rule.md"
            if not dry_run and src_rule.is_file():
                dst_rule.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_rule, dst_rule)
            info["rule_file"] = str(dst_rule)
            results["actions"]["trae"] = info

        elif target == "opencode":
            oc_dir = home / ".config" / "opencode"
            results["actions"]["opencode"] = {
                "skill_dir": _install_skill_copy(oc_dir / "skills", dry_run=dry_run),
                "mode": "meta-skill+cli+mcp",
            }

        elif target == "generic":
            results["actions"]["generic"] = {
                "skill_dir": _install_skill_copy(home / ".agents" / "skills", dry_run=dry_run),
                "runtime_dir": str(runtime_root),
            }

        elif target == "mcp":
            results["actions"]["mcp"] = {
                "mcpServers": {
                    "skill-auto-router": {
                        "command": py_cmd,
                        "args": ["-X", "utf8", str(route_script), "--mcp"],
                    }
                }
            }

    # Rebuild global index after real installation
    if not dry_run and any(t != "mcp" for t in targets):
        build_script = (
            home / ".gemini" / "config" / "plugins" / "skill-auto-router" / "scripts" / "build_index.py"
            if targets == ["antigravity"]
            else runtime_root / "scripts" / "build_index.py"
        )
        if build_script.is_file():
            env = os.environ.copy()
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", str(build_script), "--force"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                timeout=30,
            )
            if proc.returncode == 0:
                try:
                    results["index"] = json.loads(proc.stdout.decode("utf-8", errors="replace"))
                except Exception:
                    pass

    return results


def uninstall_targets(targets: list[str], dry_run: bool = False) -> dict[str, Any]:
    home = get_home_dir()
    results: dict[str, Any] = {"status": "ok", "dry_run": dry_run, "removed": {}}

    for target in targets:
        if target == "antigravity":
            plug_dir = home / ".gemini" / "config" / "plugins" / "skill-auto-router"
            results["removed"]["antigravity"] = _uninstall_dir(plug_dir, dry_run=dry_run)
        elif target == "claude":
            h = _remove_claude_style_hooks(home / ".claude" / "settings.json", dry_run=dry_run)
            s = _uninstall_dir(home / ".claude" / "skills" / "skill-auto-router", dry_run=dry_run)
            results["removed"]["claude"] = {"hook_removed": h, "skill_removed": s}
        elif target == "workbuddy":
            h = _remove_claude_style_hooks(home / ".codebuddy" / "settings.json", dry_run=dry_run)
            s = _uninstall_dir(home / ".codebuddy" / "skills" / "skill-auto-router", dry_run=dry_run)
            results["removed"]["workbuddy"] = {"hook_removed": h, "skill_removed": s}
        elif target == "qwen":
            h = _remove_claude_style_hooks(home / ".qwen" / "settings.json", dry_run=dry_run)
            s = _uninstall_dir(home / ".qwen" / "skills" / "skill-auto-router", dry_run=dry_run)
            results["removed"]["qwen"] = {"hook_removed": h, "skill_removed": s}
        elif target == "gemini":
            h = _remove_claude_style_hooks(home / ".gemini" / "settings.json", dry_run=dry_run)
            s = _uninstall_dir(home / ".gemini" / "skills" / "skill-auto-router", dry_run=dry_run)
            results["removed"]["gemini"] = {"hook_removed": h, "skill_removed": s}
        elif target == "codex":
            h = _remove_codex_hooks(home / ".codex" / "hooks.json", dry_run=dry_run)
            s = _uninstall_dir(home / ".codex" / "skills" / "skill-auto-router", dry_run=dry_run)
            results["removed"]["codex"] = {"hook_removed": h, "skill_removed": s}
        elif target == "cursor":
            h = _remove_claude_style_hooks(home / ".cursor" / "hooks.json", dry_run=dry_run)
            s = _uninstall_dir(home / ".cursor" / "skills" / "skill-auto-router", dry_run=dry_run)
            rule = home / ".cursor" / "rules" / "skill-auto-router.mdc"
            r = False
            if rule.is_file():
                if not dry_run:
                    rule.unlink()
                r = True
            results["removed"]["cursor"] = {"hook_removed": h, "skill_removed": s, "rule_removed": r}
        elif target == "kimi":
            results["removed"]["kimi"] = _uninstall_dir(home / ".kimi" / "skills" / "skill-auto-router", dry_run=dry_run)
        elif target == "trae":
            s = _uninstall_dir(home / ".trae" / "skills" / "skill-auto-router", dry_run=dry_run)
            rule = home / ".trae" / "rules" / "skill-auto-router-rule.md"
            r = False
            if rule.is_file():
                if not dry_run:
                    rule.unlink()
                r = True
            results["removed"]["trae"] = {"skill_removed": s, "rule_removed": r}
        elif target == "opencode":
            results["removed"]["opencode"] = _uninstall_dir(
                home / ".config" / "opencode" / "skills" / "skill-auto-router", dry_run=dry_run
            )
        elif target == "generic":
            results["removed"]["generic"] = _uninstall_dir(
                home / ".agents" / "skills" / "skill-auto-router", dry_run=dry_run
            )

    return results


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Universal Installer for skill-auto-router v2.0")
    parser.add_argument("--auto", action="store_true", help="Auto-detect installed agents and install for all of them")
    parser.add_argument(
        "--target",
        type=str,
        default="",
        help=f"Comma-separated targets: {', '.join(ALL_TARGETS)}",
    )
    parser.add_argument("--uninstall", action="store_true", help="Remove hooks/skills for selected targets (keeps user aliases/stats)")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without writing files")
    parser.add_argument("--link-repo", action="store_true", help="Point hooks directly to this repository instead of copying runtime")
    parser.add_argument("--doctor", action="store_true", help="Run environment diagnostics")
    parser.add_argument("--no-migrate", action="store_true", help="Skip migrating legacy Antigravity aliases_zh.json")
    ns = parser.parse_args(argv)

    if ns.doctor:
        from skill_router.cli import _cmd_doctor

        return _cmd_doctor()

    if ns.target:
        targets = [t.strip().lower() for t in ns.target.split(",") if t.strip()]
        invalid = [t for t in targets if t not in ALL_TARGETS]
        if invalid:
            print(json.dumps({"status": "error", "invalid_targets": invalid, "allowed": ALL_TARGETS}, indent=2))
            return 1
    elif ns.auto:
        targets = detect_available_targets()
    else:
        parser.print_help()
        return 0

    if ns.uninstall:
        out = uninstall_targets(targets, dry_run=ns.dry_run)
    else:
        out = install_targets(
            targets,
            dry_run=ns.dry_run,
            link_repo=ns.link_repo,
            migrate_legacy=not ns.no_migrate,
        )

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
