"""Multi-agent cross-platform Skill discovery, frontmatter parsing, and tokenization."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
from collections import Counter
from typing import Any, Iterator

from .config import (
    get_alias_source_paths,
    get_config_path,
    load_config,
    load_merged_aliases,
    load_workspace_signals_spec,
)

# Directories skipped during recursive scans to avoid latency spikes
SKIP_DIR_NAMES = {
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    "target",
    ".cache",
    ".pytest_cache",
}

# Workspace-relative skill directories across all supported agents
WORKSPACE_SKILL_SUBDIRS: tuple[tuple[str, str], ...] = (
    (".agents/skills", "generic"),
    (".agent/skills", "generic"),
    ("_agents/skills", "generic"),
    ("_agent/skills", "generic"),
    (".claude/skills", "claude"),
    (".codebuddy/skills", "workbuddy"),
    (".workbuddy/skills", "workbuddy"),
    (".qwen/skills", "qwen"),
    (".gemini/skills", "gemini"),
    (".codex/skills", "codex"),
    (".cursor/skills", "cursor"),
    (".kimi/skills", "kimi"),
    (".trae/skills", "trae"),
    (".opencode/skills", "opencode"),
)

# English stop words (high-frequency non-discriminative words)
EN_STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "if", "then", "else", "for", "of", "to", "in",
    "on", "at", "by", "with", "from", "as", "is", "are", "was", "were", "be", "been",
    "being", "this", "that", "these", "those", "it", "its", "use", "used", "using",
    "when", "user", "asks", "ask", "want", "wants", "should", "skill", "skills", "can",
    "will", "into", "over", "out", "up", "down", "all", "any", "not", "no", "do", "does",
    "did", "make", "makes", "build", "create", "your", "their", "our", "how", "what",
    "why", "who", "where", "which", "more", "most", "some", "such", "also", "only",
    "very", "just", "about", "like", "need", "needs", "work", "works", "file", "files",
    "code", "project", "run", "one", "two", "new", "via", "per", "etc", "e", "g",
}

ZH_STOPWORDS = {
    "帮我", "帮忙", "请帮", "请问", "一下", "一个", "这个", "那个", "怎么", "如何",
    "什么", "可以", "能够", "需要", "想要", "我想", "我要", "给我", "我们", "你们",
    "有没有", "是不是", "能不能", "好不好", "直接", "现在", "这里", "那里", "以及",
    "或者", "然后", "因为", "所以", "但是", "如果", "就是", "进行", "使用", "相关",
    "写得", "得怎", "么样", "看看", "有点", "比较", "感觉", "一段", "这段", "这种",
    "那种", "一种", "一些", "一点", "起来", "出来", "进来", "下去", "过来", "过去",
    "里面", "上面", "下面", "时候", "地方", "问题", "东西", "效果", "方式", "方法",
    "做个", "做一", "帮着", "改改", "太像", "不像", "非常", "特别", "真的",
}


def get_home_dir() -> pathlib.Path:
    """Resolve user home directory (respecting HOME / USERPROFILE overrides in tests)."""
    env_home = os.environ.get("SKILL_ROUTER_HOME", "").strip()
    if env_home:
        return pathlib.Path(env_home).expanduser()
    return pathlib.Path.home()


def normalize_text(text: str) -> str:
    s = text.lower()
    s = s.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def tokenize_en(text: str) -> list[str]:
    split_camel = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    raw = re.findall(r"[a-zA-Z][a-zA-Z0-9_+#.-]{1,30}", split_camel.lower())
    tokens: list[str] = []
    for tok in raw:
        tok_clean = tok.strip(".-_")
        if not tok_clean:
            continue
        if tok_clean not in EN_STOPWORDS:
            tokens.append(tok_clean)
        parts = re.split(r"[-_./]+", tok_clean)
        if len(parts) > 1:
            for p in parts:
                if len(p) >= 2 and p not in EN_STOPWORDS:
                    tokens.append(p)
        if len(tok_clean) > 4 and tok_clean.endswith("ing"):
            base = tok_clean[:-3]
            if base not in EN_STOPWORDS:
                tokens.append(base)
        elif len(tok_clean) > 4 and tok_clean.endswith("ies"):
            tokens.append(tok_clean[:-3] + "y")
        elif len(tok_clean) > 3 and tok_clean.endswith("s") and not tok_clean.endswith("ss"):
            base = tok_clean[:-1]
            if base not in EN_STOPWORDS:
                tokens.append(base)
    return tokens


def tokenize_zh_ngrams(text: str) -> list[str]:
    chunks = re.findall(r"[\u4e00-\u9fff]{2,}", text)
    grams: list[str] = []
    for chunk in chunks:
        if len(chunk) <= 4 and chunk not in ZH_STOPWORDS:
            grams.append(chunk)
        for i in range(len(chunk) - 1):
            g = chunk[i : i + 2]
            if g not in ZH_STOPWORDS:
                grams.append(g)
    return grams


def tokenize_mixed(text: str) -> list[str]:
    return tokenize_en(text) + tokenize_zh_ngrams(text)


def tokenize_char_ngrams(text: str, max_terms: int = 160) -> Counter[str]:
    """Lightweight character 3-gram bag for L0 fuzzy cosine similarity."""
    norm = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", text.lower()).strip()
    counts: Counter[str] = Counter()
    for word in norm.split():
        if len(word) < 3:
            continue
        if all(ord(c) < 128 for c in word):
            if word in EN_STOPWORDS or len(word) < 4:
                continue
            for i in range(len(word) - 2):
                counts[word[i : i + 3]] += 1
        else:
            # Chinese 3-grams and 2-grams for fuzzy CJK overlap
            for i in range(len(word) - 2):
                g = word[i : i + 3]
                if g not in ZH_STOPWORDS:
                    counts[g] += 1
    if len(counts) > max_terms:
        return Counter(dict(counts.most_common(max_terms)))
    return counts


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Zero-dependency YAML frontmatter + body excerpt parser for SKILL.md."""
    m = re.match(r"^\s*---\s*\r?\n(.*?)\r?\n---\s*", text, re.S)
    data: dict[str, str] = {}
    body = text
    if m:
        block = m.group(1)
        body = text[m.end() :]
        lines = block.splitlines()
        i = 0
        while i < len(lines):
            line = lines[i]
            km = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
            if km:
                k, v = km.group(1), km.group(2).strip()
                if v in (">", ">-", "|", "|-", ""):
                    buf = []
                    i += 1
                    while i < len(lines) and (
                        lines[i].startswith("  ")
                        or lines[i].startswith("\t")
                        or lines[i].strip() == ""
                    ):
                        buf.append(lines[i].strip())
                        i += 1
                    data[k] = " ".join([x for x in buf if x]).strip()
                    continue
                if (v.startswith('"') and v.endswith('"')) or (
                    v.startswith("'") and v.endswith("'")
                ):
                    v = v[1:-1]
                data[k] = v
            i += 1

    body_lines = [ln.strip() for ln in body.splitlines()[:10] if ln.strip()]
    body_head = re.sub(r"\s+", " ", " ".join(body_lines))[:260]
    return data, body_head


def _iter_skill_files(root: pathlib.Path, max_depth: int = 4, allow_flat_md: bool = False) -> Iterator[pathlib.Path]:
    """Bounded, skip-aware walker for SKILL.md (and optional flat *.md with frontmatter)."""
    if not root.is_dir():
        return

    def _walk(cur: pathlib.Path, depth: int) -> Iterator[pathlib.Path]:
        if depth > max_depth:
            return
        try:
            entries = sorted(cur.iterdir(), key=lambda p: p.name.lower())
        except Exception:
            return
        for entry in entries:
            name = entry.name
            if entry.is_file():
                if name == "SKILL.md":
                    yield entry
                elif allow_flat_md and depth == 0 and name.endswith(".md") and name.lower() != "readme.md":
                    yield entry
            elif entry.is_dir():
                if name in SKIP_DIR_NAMES or (name.startswith(".") and depth > 0):
                    continue
                yield from _walk(entry, depth + 1)

    yield from _walk(root, 0)


def load_antigravity_disabled_plugins(home: pathlib.Path) -> set[str]:
    disabled: set[str] = set()
    config_json = home / ".gemini" / "config" / "config.json"
    overrides: dict[str, bool] = {}
    if config_json.is_file():
        try:
            cfg = json.loads(config_json.read_text(encoding="utf-8", errors="replace"))
            plugins_cfg = cfg.get("plugins", {})
            if isinstance(plugins_cfg, dict):
                for name, meta in plugins_cfg.items():
                    if isinstance(meta, dict) and "enabled" in meta:
                        overrides[name] = bool(meta["enabled"])
        except Exception:
            pass

    plugins_dir = home / ".gemini" / "config" / "plugins"
    if plugins_dir.is_dir():
        for child in plugins_dir.iterdir():
            if not child.is_dir():
                continue
            pname = child.name
            if pname in overrides:
                if not overrides[pname]:
                    disabled.add(pname)
                continue
            pjson = child / "plugin.json"
            if pjson.is_file():
                try:
                    pm = json.loads(pjson.read_text(encoding="utf-8", errors="replace"))
                    if pm.get("disabled") is True:
                        disabled.add(pname)
                except Exception:
                    pass
    return disabled


def load_claude_disabled_plugins(home: pathlib.Path) -> set[str]:
    disabled: set[str] = set()
    settings_path = home / ".claude" / "settings.json"
    if settings_path.is_file():
        try:
            cfg = json.loads(settings_path.read_text(encoding="utf-8", errors="replace"))
            enabled_plugins = cfg.get("enabledPlugins", {})
            if isinstance(enabled_plugins, dict):
                for key, enabled in enabled_plugins.items():
                    if enabled is False:
                        disabled.add(key.split("@")[0])
        except Exception:
            pass
    return disabled


def get_global_skill_sources(
    config: dict[str, Any] | None = None,
    active_agent: str = "auto",
) -> list[dict[str, Any]]:
    """
    Return prioritized scan targets across all supported global agent directories.
    In scan_mode == 'strict', only the active agent + generic (~/.agents/skills) + extra dirs are scanned.
    """
    cfg = config or load_config()
    scan_mode = str(cfg.get("scan_mode", "auto")).lower()
    home = get_home_dir()

    all_sources: list[dict[str, Any]] = [
        # 1. Antigravity & global custom skills (highest priority)
        {"source": "global_config", "agent_family": "antigravity", "kind": "skills_dir", "path": home / ".gemini" / "config" / "skills"},
        {"source": "agents_global", "agent_family": "generic", "kind": "skills_dir", "path": home / ".agents" / "skills"},
        {"source": "config_agents_global", "agent_family": "generic", "kind": "skills_dir", "path": home / ".config" / "agents" / "skills"},
        # 2. Agent-specific user skill directories
        {"source": "claude_skills", "agent_family": "claude", "kind": "skills_dir", "path": home / ".claude" / "skills"},
        {"source": "workbuddy_skills", "agent_family": "workbuddy", "kind": "skills_dir", "path": home / ".codebuddy" / "skills"},
        {"source": "workbuddy_alt_skills", "agent_family": "workbuddy", "kind": "skills_dir", "path": home / ".workbuddy" / "skills"},
        {"source": "qwen_skills", "agent_family": "qwen", "kind": "skills_dir", "path": home / ".qwen" / "skills"},
        {"source": "gemini_cli_skills", "agent_family": "gemini", "kind": "skills_dir", "path": home / ".gemini" / "skills"},
        {"source": "codex_skills", "agent_family": "codex", "kind": "skills_dir", "path": home / ".codex" / "skills"},
        {"source": "cursor_skills", "agent_family": "cursor", "kind": "skills_dir", "path": home / ".cursor" / "skills"},
        {"source": "kimi_skills", "agent_family": "kimi", "kind": "skills_dir", "path": home / ".kimi" / "skills", "allow_flat_md": True},
        {"source": "trae_skills", "agent_family": "trae", "kind": "skills_dir", "path": home / ".trae" / "skills"},
        {"source": "opencode_skills", "agent_family": "opencode", "kind": "skills_dir", "path": home / ".config" / "opencode" / "skills"},
        {"source": "opencode_alt_skills", "agent_family": "opencode", "kind": "skills_dir", "path": home / ".opencode" / "skills"},
        # 3. Plugin containers
        {"source": "antigravity_plugins", "agent_family": "antigravity", "kind": "antigravity_plugins", "path": home / ".gemini" / "config" / "plugins"},
        {"source": "claude_plugins", "agent_family": "claude", "kind": "claude_plugins", "path": home / ".claude" / "plugins"},
        {"source": "workbuddy_plugins", "agent_family": "workbuddy", "kind": "generic_plugins", "path": home / ".codebuddy" / "plugins"},
        # 4. Built-in skills (lowest priority)
        {"source": "builtin", "agent_family": "antigravity", "kind": "skills_dir", "path": home / ".gemini" / "antigravity" / "builtin" / "skills"},
    ]

    # User-configured extra directories
    for raw_dir in cfg.get("extra_skill_dirs", []) or []:
        if raw_dir:
            all_sources.insert(
                0,
                {
                    "source": "extra",
                    "agent_family": "custom",
                    "kind": "skills_dir",
                    "path": pathlib.Path(str(raw_dir)).expanduser(),
                },
            )

    if scan_mode == "strict" and active_agent and active_agent not in ("auto", "generic", "mcp"):
        allowed = {active_agent, "generic", "custom"}
        return [s for s in all_sources if s["agent_family"] in allowed]
    return all_sources


def extract_domain_tags(name: str, plugin: str, description: str, domain_keywords: dict[str, list[str]]) -> list[str]:
    """Infer lightweight domain tags for workspace-context boosting and disambiguation."""
    haystack = normalize_text(f"{name} {name.replace('-', ' ')} {plugin} {description}")
    tags: list[str] = []
    for domain, keywords in domain_keywords.items():
        for kw in keywords:
            kw_l = kw.lower()
            if all(ord(c) < 128 for c in kw_l) and len(kw_l) <= 4:
                matched = re.search(rf"(?<![a-z0-9]){re.escape(kw_l)}(?![a-z0-9])", haystack) is not None
            else:
                matched = kw_l in haystack
            if matched:
                tags.append(domain)
                break
    return tags


def scan_skill_file(
    skill_md: pathlib.Path,
    source: str,
    agent_family: str,
    plugin: str,
    aliases_skills: dict[str, Any],
    domain_keywords: dict[str, list[str]],
    require_frontmatter: bool = False,
) -> dict[str, Any] | None:
    txt = skill_md.read_text(encoding="utf-8", errors="replace")
    fm, body_head = parse_frontmatter(txt)
    if require_frontmatter and not (fm.get("name") and fm.get("description")):
        return None

    fallback_name = skill_md.stem if skill_md.name != "SKILL.md" else skill_md.parent.name
    name = (fm.get("name") or fallback_name).strip()
    desc = (fm.get("description") or "").strip() or body_head

    alias_entry = aliases_skills.get(name, {})
    zh_summary = str(alias_entry.get("zh_summary", "")).strip()
    triggers = [normalize_text(str(t)) for t in alias_entry.get("triggers", []) if str(t).strip()]
    strict_triggers = [
        normalize_text(str(t)) for t in alias_entry.get("strict_triggers", []) if str(t).strip()
    ]
    weight = float(alias_entry.get("weight", 1.0))

    doc_text = " ".join(
        [
            name,
            name.replace("-", " "),
            desc,
            zh_summary,
            " ".join(triggers),
            " ".join(strict_triggers),
        ]
    )
    tokens = tokenize_mixed(doc_text)
    tf = dict(Counter(tokens))
    char_tf = dict(tokenize_char_ngrams(doc_text))
    content_hash = hashlib.sha256(f"{name}|{desc}|{zh_summary}|{'|'.join(triggers)}".encode("utf-8")).hexdigest()[:16]
    domain_tags = extract_domain_tags(name, plugin, desc, domain_keywords)

    return {
        "name": name,
        "source": source,
        "agent_family": agent_family,
        "plugin": plugin,
        "path": str(skill_md.resolve()),
        "description": desc[:320],
        "zh_summary": zh_summary,
        "triggers": triggers,
        "strict_triggers": strict_triggers,
        "weight": weight,
        "doc_len": len(tokens),
        "tf": tf,
        "char_tf": char_tf,
        "content_hash": content_hash,
        "domain_tags": domain_tags,
    }


def compute_environment_signature(
    config: dict[str, Any] | None = None,
    active_agent: str = "auto",
) -> str:
    """Fast (< 5ms) mtime-based environment fingerprint for incremental index rebuild."""
    cfg = config or load_config()
    home = get_home_dir()
    parts: list[str] = [f"mode:{cfg.get('scan_mode', 'auto')}", f"agent:{active_agent}"]

    for fpath in [
        get_config_path(),
        home / ".gemini" / "config" / "config.json",
        home / ".claude" / "settings.json",
        *get_alias_source_paths(),
    ]:
        if fpath.is_file():
            try:
                st = fpath.stat()
                parts.append(f"f:{fpath.name}:{st.st_mtime_ns}:{st.st_size}")
            except Exception:
                pass

    for src in get_global_skill_sources(cfg, active_agent):
        d: pathlib.Path = src["path"]
        if not d.is_dir():
            continue
        try:
            parts.append(f"d:{src['source']}:{d.stat().st_mtime_ns}")
            for sub in sorted(d.iterdir()):
                if sub.is_dir():
                    parts.append(f"s:{sub.name}:{sub.stat().st_mtime_ns}")
                    sdir = sub / "skills"
                    if sdir.is_dir():
                        parts.append(f"ps:{sub.name}:{sdir.stat().st_mtime_ns}")
                elif src.get("allow_flat_md") and sub.is_file() and sub.suffix == ".md":
                    parts.append(f"m:{sub.name}:{sub.stat().st_mtime_ns}")
        except Exception:
            pass

    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]


def scan_all_global_skills(
    config: dict[str, Any] | None = None,
    active_agent: str = "auto",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Scan all configured global skill directories and return (skills, merged_aliases)."""
    cfg = config or load_config()
    home = get_home_dir()
    aliases = load_merged_aliases()
    aliases_skills = aliases.get("skills", {})
    ignored_skills = set(cfg.get("ignored_skills", [])) | set(aliases.get("ignored_skills", []))
    signals_spec = load_workspace_signals_spec()
    domain_keywords = signals_spec.get("domain_keywords", {})

    ag_disabled = load_antigravity_disabled_plugins(home)
    claude_disabled = load_claude_disabled_plugins(home)

    skills: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    def add_skill(
        skill_md: pathlib.Path,
        source: str,
        agent_family: str,
        plugin: str,
        require_fm: bool = False,
    ) -> None:
        try:
            entry = scan_skill_file(
                skill_md,
                source=source,
                agent_family=agent_family,
                plugin=plugin,
                aliases_skills=aliases_skills,
                domain_keywords=domain_keywords,
                require_frontmatter=require_fm,
            )
        except Exception:
            return
        if not entry:
            return
        name = entry["name"]
        if name in ignored_skills or name in seen_names:
            return
        seen_names.add(name)
        skills.append(entry)

    for src in get_global_skill_sources(cfg, active_agent):
        d: pathlib.Path = src["path"]
        if not d.is_dir():
            continue
        kind = src["kind"]
        src_name = src["source"]
        family = src["agent_family"]

        if kind == "skills_dir":
            allow_flat = bool(src.get("allow_flat_md", False))
            for p in _iter_skill_files(d, max_depth=3, allow_flat_md=allow_flat):
                add_skill(p, src_name, family, "", require_fm=(p.name != "SKILL.md"))

        elif kind == "antigravity_plugins":
            for plug in sorted(d.iterdir()):
                if not plug.is_dir() or plug.name in ag_disabled:
                    continue
                sdir = plug / "skills"
                if sdir.is_dir():
                    for p in _iter_skill_files(sdir, max_depth=3):
                        add_skill(p, "plugin", family, plug.name)

        elif kind == "claude_plugins":
            for plug in sorted(d.iterdir()):
                if not plug.is_dir() or plug.name in claude_disabled:
                    continue
                if plug.name in ("cache", "marketplaces"):
                    for p in _iter_skill_files(plug, max_depth=4):
                        add_skill(p, "claude_plugin", family, p.parent.parent.name)
                else:
                    sdir = plug / "skills"
                    if sdir.is_dir():
                        for p in _iter_skill_files(sdir, max_depth=3):
                            add_skill(p, "claude_plugin", family, plug.name)

        elif kind == "generic_plugins":
            for plug in sorted(d.iterdir()):
                if not plug.is_dir():
                    continue
                sdir = plug / "skills"
                if sdir.is_dir():
                    for p in _iter_skill_files(sdir, max_depth=3):
                        add_skill(p, src_name, family, plug.name)

    return skills, aliases


def scan_workspace_skills(workspace_dirs: list[str]) -> list[dict[str, Any]]:
    """Real-time scan of project-local skill folders up to git root (max 8 levels)."""
    aliases = load_merged_aliases(workspace_dirs)
    aliases_skills = aliases.get("skills", {})
    signals_spec = load_workspace_signals_spec()
    domain_keywords = signals_spec.get("domain_keywords", {})

    found: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    for raw_dir in workspace_dirs:
        if not raw_dir:
            continue
        cur = pathlib.Path(raw_dir)
        if not cur.exists():
            continue
        if cur.is_file():
            cur = cur.parent

        # Stop before entering user home directory (global dirs belong to global scan, not workspace scan)
        real_home = pathlib.Path.home().resolve()
        eff_home = get_home_dir().resolve()
        stop_homes = {real_home, eff_home}

        ancestors: list[pathlib.Path] = []
        for _ in range(8):
            try:
                cur_resolved = cur.resolve()
            except Exception:
                cur_resolved = cur
            if cur_resolved in stop_homes:
                break
            ancestors.append(cur)
            if (cur / ".git").exists() or cur.parent == cur:
                break
            cur = cur.parent

        for anc in ancestors:
            for rel_sub, family in WORKSPACE_SKILL_SUBDIRS:
                sdir = anc / rel_sub
                if not sdir.is_dir():
                    continue
                allow_flat = family == "kimi"
                for skill_md in _iter_skill_files(sdir, max_depth=3, allow_flat_md=allow_flat):
                    rpath = str(skill_md.resolve())
                    if rpath in seen_paths:
                        continue
                    seen_paths.add(rpath)
                    try:
                        entry = scan_skill_file(
                            skill_md,
                            source="workspace",
                            agent_family=family,
                            plugin="",
                            aliases_skills=aliases_skills,
                            domain_keywords=domain_keywords,
                            require_frontmatter=(skill_md.name != "SKILL.md"),
                        )
                        if entry:
                            entry["weight"] = max(entry["weight"], 1.25)
                            found.append(entry)
                    except Exception:
                        pass
    return found
