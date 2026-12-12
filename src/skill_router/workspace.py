"""Fast workspace tech-stack fingerprinting and conservative domain-aware reranking."""

from __future__ import annotations

import fnmatch
import json
import pathlib
import re
from typing import Any

from .config import load_workspace_signals_spec

MAX_READ_BYTES = 32 * 1024
SKIP_SCAN_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", "target", "__pycache__"}

# Simple in-process cache keyed by (root_str, mtime_ns)
_WS_CACHE: dict[tuple[str, int], dict[str, Any]] = {}


def _find_project_root(raw_dir: str) -> pathlib.Path | None:
    if not raw_dir:
        return None
    p = pathlib.Path(raw_dir)
    if not p.exists():
        return None
    if p.is_file():
        p = p.parent
    cur = p
    for _ in range(6):
        if (cur / ".git").exists():
            return cur
        if any(
            (cur / marker).exists()
            for marker in ("package.json", "Cargo.toml", "pyproject.toml", "go.mod", "project.godot", "game.project")
        ):
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return p


def _read_head(path: pathlib.Path, max_bytes: int = MAX_READ_BYTES) -> str:
    try:
        with path.open("rb") as f:
            return f.read(max_bytes).decode("utf-8", errors="replace")
    except Exception:
        return ""


def _merge_domains(target: dict[str, float], additions: dict[str, float]) -> None:
    for dom, conf in additions.items():
        target[dom] = max(target.get(dom, 0.0), float(conf))


def detect_workspace_context(workspace_dirs: list[str] | None) -> dict[str, Any]:
    """
    Detect project domains (Godot, Unity, Unreal, Blender, Next.js, Remotion, Bevy, etc.)
    using shallow root+1 scanning (< 5ms) with zero heavy recursion.
    """
    if not workspace_dirs:
        return {"domains": {}, "signals": [], "root": ""}

    root: pathlib.Path | None = None
    for raw in workspace_dirs:
        root = _find_project_root(raw)
        if root is not None:
            break
    if root is None or not root.is_dir():
        return {"domains": {}, "signals": [], "root": ""}

    try:
        mtime_ns = root.stat().st_mtime_ns
    except Exception:
        mtime_ns = 0
    cache_key = (str(root), mtime_ns)
    if cache_key in _WS_CACHE:
        return _WS_CACHE[cache_key]

    spec = load_workspace_signals_spec()
    domains: dict[str, float] = {}
    signals: list[str] = []

    # Collect shallow file names (root and depth-1 children, skipping heavy folders)
    root_names: set[str] = set()
    shallow_rel_paths: list[str] = []
    try:
        for entry in root.iterdir():
            name = entry.name
            if name in SKIP_SCAN_DIRS:
                continue
            root_names.add(name)
            shallow_rel_paths.append(name)
            if entry.is_dir():
                try:
                    for sub in entry.iterdir():
                        shallow_rel_paths.append(f"{name}/{sub.name}")
                except Exception:
                    pass
    except Exception:
        pass

    # 1. File / glob rules
    for rule in spec.get("file_signals", []):
        req_files = rule.get("files", [])
        globs = rule.get("globs", [])
        require_all = bool(rule.get("require_all_files", False))
        matched_sig = ""

        if req_files:
            if require_all:
                if all((root / f).exists() for f in req_files):
                    matched_sig = "+".join(req_files)
            else:
                for f in req_files:
                    if (root / f).exists():
                        matched_sig = f
                        break

        if not matched_sig and globs:
            for pattern in globs:
                for rel in shallow_rel_paths:
                    if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(rel.split("/")[-1], pattern):
                        matched_sig = pattern
                        break
                if matched_sig:
                    break

        if matched_sig:
            _merge_domains(domains, rule.get("domains", {}))
            signals.append(matched_sig)

    # 2. package.json dependency inspection
    pkg_json = root / "package.json"
    if pkg_json.is_file():
        try:
            pkg = json.loads(_read_head(pkg_json))
            deps: set[str] = set()
            for section in ("dependencies", "devDependencies", "peerDependencies"):
                sec = pkg.get(section, {})
                if isinstance(sec, dict):
                    deps.update(k.lower() for k in sec.keys())
            pkg_map = spec.get("package_json_deps", {})
            for dep_name, doms in pkg_map.items():
                if dep_name.lower() in deps:
                    _merge_domains(domains, doms)
                    signals.append(f"pkg:{dep_name}")
        except Exception:
            pass

    # 3. Cargo.toml inspection
    cargo = root / "Cargo.toml"
    if cargo.is_file():
        txt = _read_head(cargo).lower()
        cargo_map = spec.get("cargo_toml_deps", {})
        if "_default" in cargo_map:
            _merge_domains(domains, cargo_map["_default"])
            signals.append("Cargo.toml")
        for dep_name, doms in cargo_map.items():
            if dep_name == "_default":
                continue
            if re.search(rf"(?<![a-z0-9_-]){re.escape(dep_name.lower())}(?![a-z0-9_-])", txt):
                _merge_domains(domains, doms)
                signals.append(f"cargo:{dep_name}")

    # 4. go.mod inspection
    gomod = root / "go.mod"
    if gomod.is_file():
        txt = _read_head(gomod).lower()
        go_map = spec.get("go_mod_deps", {})
        if "_default" in go_map:
            _merge_domains(domains, go_map["_default"])
            signals.append("go.mod")
        for dep_name, doms in go_map.items():
            if dep_name == "_default":
                continue
            if dep_name.lower() in txt:
                _merge_domains(domains, doms)
                signals.append(f"go:{dep_name}")

    # 5. pyproject.toml / requirements.txt inspection
    py_text = ""
    for py_file in ("pyproject.toml", "requirements.txt"):
        pf = root / py_file
        if pf.is_file():
            py_text += "\n" + _read_head(pf).lower()
    if py_text:
        py_map = spec.get("python_deps", {})
        if "_default" in py_map:
            _merge_domains(domains, py_map["_default"])
            signals.append("python")
        for dep_name, doms in py_map.items():
            if dep_name == "_default":
                continue
            if re.search(rf"(?<![a-z0-9_-]){re.escape(dep_name.lower())}(?![a-z0-9_-])", py_text):
                _merge_domains(domains, doms)
                signals.append(f"py:{dep_name}")

    result = {
        "domains": domains,
        "signals": signals[:12],
        "root": str(root),
    }
    _WS_CACHE[cache_key] = result
    return result


def _prompt_mentions_domain(norm_prompt: str, domain: str, domain_keywords: dict[str, list[str]]) -> bool:
    for kw in domain_keywords.get(domain, [domain]):
        kw_l = kw.lower()
        if all(ord(c) < 128 for c in kw_l) and len(kw_l) <= 4:
            if re.search(rf"(?<![a-z0-9]){re.escape(kw_l)}(?![a-z0-9])", norm_prompt):
                return True
        elif kw_l in norm_prompt:
            return True
    return False


def compute_workspace_adjustment(
    skill: dict[str, Any],
    ws_ctx: dict[str, Any],
    norm_prompt: str,
    base_score: float,
    ws_cfg: dict[str, Any],
) -> tuple[float, float, str]:
    """
    Compute (additive_boost, multiplier, reason) from workspace context.
    CRITICAL anti-false-positive rule: never trigger a skill with base_score < 3.2.
    """
    if not ws_cfg.get("enabled", True):
        return 0.0, 1.0, ""
    if base_score < 3.2:
        return 0.0, 1.0, ""

    ws_domains: dict[str, float] = ws_ctx.get("domains", {})
    if not ws_domains:
        return 0.0, 1.0, ""

    skill_tags = set(skill.get("domain_tags", []))
    if not skill_tags:
        return 0.0, 1.0, ""

    spec = load_workspace_signals_spec()
    domain_keywords = spec.get("domain_keywords", {})
    mutex_groups: dict[str, list[str]] = spec.get("mutually_exclusive_groups", {})

    # 1. Direct match boost
    matched = [(d, ws_domains[d]) for d in skill_tags if d in ws_domains]
    if matched:
        best_dom, best_conf = max(matched, key=lambda x: x[1])
        boost_factor = float(ws_cfg.get("boost_factor", 0.22))
        max_boost = float(ws_cfg.get("max_boost", 3.0))
        add_boost = min(base_score * boost_factor * best_conf, max_boost)
        return round(add_boost, 3), 1.0, f"ws:{best_dom}"

    # 2. Mutually exclusive engine disambiguation (only when user didn't explicitly name the other engine)
    conflict_penalty = float(ws_cfg.get("conflict_penalty", 0.80))
    for _group_name, members in mutex_groups.items():
        member_set = set(members)
        ws_engines = [m for m in members if ws_domains.get(m, 0.0) >= 0.8]
        skill_engines = [m for m in members if m in skill_tags]
        if ws_engines and skill_engines and not (set(ws_engines) & set(skill_engines)):
            # Respect explicit user intent if they explicitly mentioned that engine in prompt
            if any(_prompt_mentions_domain(norm_prompt, se, domain_keywords) for se in skill_engines):
                return 0.0, 1.0, ""
            return 0.0, conflict_penalty, f"ws-pen:{ws_engines[0]}"

    return 0.0, 1.0, ""
