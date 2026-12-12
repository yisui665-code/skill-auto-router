"""Configuration, paths, and layered bilingual alias loading."""

from __future__ import annotations

import copy
import json
import os
import pathlib
import time
from typing import Any

DEFAULT_IGNORED_SKILLS = [
    "swarm_monitor",
    "swarm_narrator",
    "swarm_pane",
]

SELF_DEFAULT_STRICT_TRIGGERS = [
    "skill-auto-router",
    "skill-router",
    "skill router",
    "自动路由",
    "重建索引",
    "路由测试",
    "aliases_zh",
    "router doctor",
    "skill_router",
]

DEFAULT_CONFIG: dict[str, Any] = {
    "version": 2,
    "scan_mode": "auto",  # "auto" (all detected agents) | "strict" (active agent + generic)
    "extra_skill_dirs": [],
    "ignored_skills": list(DEFAULT_IGNORED_SKILLS),
    "scoring": {
        "min_score": 6.2,
        "relative_ratio": 0.50,
        "max_results": 4,
    },
    "workspace_awareness": {
        "enabled": True,
        "boost_factor": 0.22,
        "max_boost": 3.0,
        "conflict_penalty": 0.80,
    },
    "feedback": {
        "enabled": True,
        "half_life_days": 30.0,
        "min_multiplier": 0.65,
        "max_multiplier": 1.35,
    },
    "semantic": {
        "enabled": False,
        "provider": "ollama",  # "ollama" | "openai"
        "base_url": "http://127.0.0.1:11434",
        "model": "nomic-embed-text",
        "api_key_env": "OPENAI_API_KEY",
        "timeout_ms": 400,
        "index_timeout_ms": 15000,
        "min_cosine": 0.45,
        "rrf_k": 40,
        "max_bonus": 6.0,
    },
}


def get_package_dir() -> pathlib.Path:
    return pathlib.Path(__file__).resolve().parent


def get_repo_root() -> pathlib.Path:
    pkg = get_package_dir()
    # Standard src-layout: <repo>/src/skill_router
    if pkg.parent.name == "src":
        return pkg.parent.parent
    return pkg.parent


def get_builtin_data_dir() -> pathlib.Path:
    candidates = [
        get_package_dir() / "data",
        get_repo_root() / "data",
    ]
    for c in candidates:
        if c.is_dir():
            return c
    return candidates[-1]


def get_data_dir() -> pathlib.Path:
    """Resolve persistent user data directory (config, aliases, stats, cache)."""
    env_dir = os.environ.get("SKILL_ROUTER_DATA_DIR", "").strip()
    if env_dir:
        p = pathlib.Path(env_dir).expanduser()
    else:
        plugin_data = os.environ.get("PLUGIN_DATA", "").strip()
        if plugin_data:
            p = pathlib.Path(plugin_data).expanduser()
        else:
            p = pathlib.Path.home() / ".skill-auto-router"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_cache_dir() -> pathlib.Path:
    cdir = get_data_dir() / "cache"
    cdir.mkdir(parents=True, exist_ok=True)
    return cdir


def get_config_path() -> pathlib.Path:
    return get_data_dir() / "config.json"


def get_index_path(agent_scope: str = "auto") -> pathlib.Path:
    safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in (agent_scope or "auto"))
    return get_cache_dir() / f"skill_index_{safe}.json"


def get_embeddings_path() -> pathlib.Path:
    return get_cache_dir() / "skill_embeddings.json"


def get_stats_path() -> pathlib.Path:
    return get_data_dir() / "usage_stats.json"


def get_log_path() -> pathlib.Path:
    return get_cache_dir() / "router.log"


def log_error(msg: str) -> None:
    try:
        log_path = get_log_path()
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with log_path.open("a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except Exception:
        pass


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _read_json_file(path: pathlib.Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_config(workspace_dirs: list[str] | None = None) -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    user_cfg = _read_json_file(get_config_path())
    if user_cfg:
        cfg = deep_merge(cfg, user_cfg)

    # Optional workspace-level config overrides (.skill-router.json)
    for raw in workspace_dirs or []:
        if not raw:
            continue
        p = pathlib.Path(raw)
        if p.is_file():
            p = p.parent
        ws_cfg_path = p / ".skill-router.json"
        if ws_cfg_path.is_file():
            ws_data = _read_json_file(ws_cfg_path)
            ws_override = {
                k: v for k, v in ws_data.items() if k not in ("aliases", "skills", "concept_map")
            }
            if ws_override:
                cfg = deep_merge(cfg, ws_override)
            break
    return cfg


_WS_SIGNALS_CACHE: tuple[int, dict[str, Any]] | None = None


def load_workspace_signals_spec() -> dict[str, Any]:
    global _WS_SIGNALS_CACHE
    path = get_builtin_data_dir() / "workspace_signals.json"
    try:
        mtime = path.stat().st_mtime_ns
    except Exception:
        return {}
    if _WS_SIGNALS_CACHE is not None and _WS_SIGNALS_CACHE[0] == mtime:
        return _WS_SIGNALS_CACHE[1]
    data = _read_json_file(path)
    _WS_SIGNALS_CACHE = (mtime, data)
    return data


def _merge_alias_payload(target: dict[str, Any], incoming: dict[str, Any]) -> None:
    if not isinstance(incoming, dict):
        return
    # concept_map
    inc_cmap = incoming.get("concept_map", {})
    if isinstance(inc_cmap, dict):
        for zh_term, en_terms in inc_cmap.items():
            if not zh_term or not isinstance(en_terms, list):
                continue
            existing = target["concept_map"].get(zh_term, [])
            merged = list(existing)
            for item in en_terms:
                s = str(item).strip()
                if s and s not in merged:
                    merged.append(s)
            target["concept_map"][zh_term] = merged

    # ignored_skills
    inc_ign = incoming.get("ignored_skills", [])
    if isinstance(inc_ign, list):
        for s in inc_ign:
            name = str(s).strip()
            if name and name not in target["ignored_skills"]:
                target["ignored_skills"].append(name)

    # skills / aliases
    inc_skills = incoming.get("skills")
    if not isinstance(inc_skills, dict):
        inc_skills = incoming.get("aliases", {})
    if isinstance(inc_skills, dict):
        for sname, meta in inc_skills.items():
            if not isinstance(meta, dict):
                continue
            cur = target["skills"].get(sname, {})
            merged_meta = copy.deepcopy(cur)
            if meta.get("zh_summary"):
                merged_meta["zh_summary"] = str(meta["zh_summary"]).strip()
            for list_key in ("triggers", "strict_triggers"):
                if list_key in meta and isinstance(meta[list_key], list):
                    prev_list = list(merged_meta.get(list_key, []))
                    for item in meta[list_key]:
                        val = str(item).strip()
                        if val and val not in prev_list:
                            prev_list.append(val)
                    merged_meta[list_key] = prev_list
            if "weight" in meta:
                try:
                    merged_meta["weight"] = float(meta["weight"])
                except (TypeError, ValueError):
                    pass
            target["skills"][sname] = merged_meta


def get_alias_source_paths(workspace_dirs: list[str] | None = None) -> list[pathlib.Path]:
    """Ordered lowest-to-highest priority alias/concept file paths."""
    paths: list[pathlib.Path] = []
    builtin_cmap = get_builtin_data_dir() / "concept_map.json"
    if builtin_cmap.is_file():
        paths.append(builtin_cmap)

    # Backward compatibility: legacy scripts/aliases_zh.json next to repo/plugin
    legacy_aliases = get_repo_root() / "scripts" / "aliases_zh.json"
    if legacy_aliases.is_file():
        paths.append(legacy_aliases)

    # User-level custom aliases (preserved across upgrades)
    data_dir = get_data_dir()
    for fname in ("aliases_zh.json", "aliases.json"):
        p = data_dir / fname
        if p.is_file():
            paths.append(p)

    # Workspace-level .skill-router.json
    for raw in workspace_dirs or []:
        if not raw:
            continue
        p = pathlib.Path(raw)
        if p.is_file():
            p = p.parent
        ws_file = p / ".skill-router.json"
        if ws_file.is_file():
            paths.append(ws_file)
            break

    return paths


def load_merged_aliases(workspace_dirs: list[str] | None = None) -> dict[str, Any]:
    """Load layered concept_map + per-skill triggers without losing user customizations."""
    merged: dict[str, Any] = {
        "concept_map": {},
        "skills": {},
        "ignored_skills": list(DEFAULT_IGNORED_SKILLS),
    }

    # 1. Built-in generic concept_map.json (raw map of zh -> [en...])
    builtin_cmap_path = get_builtin_data_dir() / "concept_map.json"
    if builtin_cmap_path.is_file():
        raw_cmap = _read_json_file(builtin_cmap_path)
        if "concept_map" in raw_cmap and isinstance(raw_cmap["concept_map"], dict):
            _merge_alias_payload(merged, raw_cmap)
        else:
            _merge_alias_payload(merged, {"concept_map": raw_cmap})

    # 2. Legacy plugin-local aliases_zh.json (if present)
    legacy_path = get_repo_root() / "scripts" / "aliases_zh.json"
    if legacy_path.is_file():
        _merge_alias_payload(merged, _read_json_file(legacy_path))

    # 3. User-level aliases (~/.skill-auto-router/aliases_zh.json & aliases.json)
    data_dir = get_data_dir()
    for fname in ("aliases_zh.json", "aliases.json"):
        p = data_dir / fname
        if p.is_file():
            _merge_alias_payload(merged, _read_json_file(p))

    # 4. Workspace-level .skill-router.json
    for raw in workspace_dirs or []:
        if not raw:
            continue
        p = pathlib.Path(raw)
        if p.is_file():
            p = p.parent
        ws_file = p / ".skill-router.json"
        if ws_file.is_file():
            _merge_alias_payload(merged, _read_json_file(ws_file))
            break

    # 5. Ensure skill-auto-router itself has strict_triggers so it never hijacks unrelated tasks
    self_entry = merged["skills"].get("skill-auto-router", {})
    if not self_entry.get("strict_triggers"):
        self_entry = copy.deepcopy(self_entry)
        self_entry["strict_triggers"] = list(SELF_DEFAULT_STRICT_TRIGGERS)
        if not self_entry.get("zh_summary"):
            self_entry["zh_summary"] = "管理、测试、诊断与调优本地 Skill Auto Router 自动路由插件"
        merged["skills"]["skill-auto-router"] = self_entry

    return merged
