"""Multi-channel scoring engine, opt-out/trivial filtering, dedup, and bilingual injection messages."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import time
from typing import Any

from .config import get_cache_dir, load_config
from .feedback import get_feedback_multiplier, load_stats, record_impressions
from .indexer import build_global_index
from .scanner import (
    normalize_text,
    scan_workspace_skills,
    tokenize_char_ngrams,
    tokenize_en,
    tokenize_mixed,
)
from .semantic import char_ngram_cosine, semantic_rerank
from .workspace import compute_workspace_adjustment, detect_workspace_context

OPT_OUT_RE = re.compile(
    r"(不要用\s*skill|不用\s*skill|跳过\s*skill|关闭自动路由|no[-_\s]?skill|skip[-_\s]?skill)",
    re.I,
)

TRIVIAL_PROMPTS = {
    "好", "好的", "好滴", "好哒", "行", "行吧", "可以", "可以的", "确认", "同意",
    "继续", "继续吧", "开始", "开始吧", "动手吧", "不用了", "算了", "开干",
    "谢谢", "感谢", "多谢", "收到", "明白", "了解", "知道了", "没问题", "不错",
    "赞", "厉害", "牛", "ok", "okay", "yes", "y", "no", "n", "go", "continue",
    "sure", "thanks", "thank you", "lgtm", "done", "hi", "hello", "你好", "在吗",
    "早安", "晚安", "哈哈", "哈哈哈", "嗯", "嗯嗯", "哦", "哦哦",
}

TRIVIAL_CHOICE_RE = re.compile(
    r"^(我选|选|选择|采用|用|按)?\s*(方案|选项|第)?\s*[a-zA-Z0-9一二三四五]\s*(吧|好了|就行|可以|个)?[。！!?.]?$"
)

GENERIC_PHRASES = {
    "视频", "动画", "网页", "页面", "网站", "代码", "游戏", "设计", "图片",
    "优化", "修复", "调试", "脚本", "写作", "文章", "项目", "工具", "模型",
    "video", "animation", "web", "code", "game", "design", "image", "script",
}

CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def should_skip_prompt(prompt: str) -> tuple[bool, str]:
    s = prompt.strip()
    if len(s) < 2:
        return True, "too_short"
    if OPT_OUT_RE.search(s):
        return True, "user_opt_out"
    norm = re.sub(r"[。！？!?.,，\s]+$", "", s.lower())
    if norm in TRIVIAL_PROMPTS:
        return True, "trivial_ack"
    if len(norm) <= 12 and TRIVIAL_CHOICE_RE.match(norm):
        return True, "trivial_choice"
    if re.fullmatch(r"[\d\W_]+", norm):
        return True, "symbols_only"
    return False, ""


def _get_state_path() -> pathlib.Path:
    return get_cache_dir() / "session_state.json"


def check_and_mark_dedup(conversation_id: str, prompt: str) -> bool:
    """Return True if this conversationId already routed the exact same prompt."""
    if not conversation_id:
        return False
    prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
    state_path = _get_state_path()
    state: dict[str, Any] = {}
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    prev = state.get(conversation_id)
    if isinstance(prev, dict) and prev.get("hash") == prompt_hash:
        return True

    now = int(time.time())
    state[conversation_id] = {"hash": prompt_hash, "ts": now}
    cutoff = now - 7 * 86400
    state = {
        cid: meta
        for cid, meta in state.items()
        if isinstance(meta, dict) and meta.get("ts", 0) >= cutoff
    }
    try:
        tmp = state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, state_path)
    except Exception:
        pass
    return False


def expand_query_with_concepts(norm_prompt: str, concept_map: dict[str, list[str]]) -> list[str]:
    expanded: list[str] = []
    for zh_term, en_terms in concept_map.items():
        if zh_term and zh_term in norm_prompt:
            expanded.extend(en_terms)
    return expanded


def is_ascii_word(s: str) -> bool:
    return all(ord(c) < 128 for c in s)


def phrase_matches(phrase: str, norm_prompt: str) -> bool:
    if not phrase:
        return False
    if is_ascii_word(phrase):
        if len(phrase) <= 4:
            return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", norm_prompt) is not None
        return phrase in norm_prompt
    return phrase in norm_prompt


def score_skills(
    prompt: str,
    index: dict[str, Any],
    workspace_skills: list[dict[str, Any]] | None = None,
    ws_ctx: dict[str, Any] | None = None,
    config: dict[str, Any] | None = None,
    top_k: int | None = None,
) -> list[dict[str, Any]]:
    cfg = config or load_config()
    scoring_cfg = cfg.get("scoring", {})
    ws_cfg = cfg.get("workspace_awareness", {})
    fb_cfg = cfg.get("feedback", {})
    sem_cfg = cfg.get("semantic", {})

    min_score = float(scoring_cfg.get("min_score", 6.2))
    relative_ratio = float(scoring_cfg.get("relative_ratio", 0.50))
    max_results = int(top_k if top_k is not None else scoring_cfg.get("max_results", 4))

    norm_prompt = normalize_text(prompt)
    concept_map = index.get("concept_map", {})
    idf = index.get("idf", {})
    phrase_idf = index.get("phrase_idf", {})
    char_idf = index.get("char_idf", {})
    avgdl = float(index.get("avgdl", 60.0)) or 60.0

    # Merge base tokens + concept-expanded English terms
    base_tokens = tokenize_mixed(prompt)
    expanded_en = expand_query_with_concepts(norm_prompt, concept_map)
    expanded_tokens: list[str] = []
    for t in expanded_en:
        expanded_tokens.extend(tokenize_en(t))

    query_weights: dict[str, float] = {}
    for tok in base_tokens:
        query_weights[tok] = max(query_weights.get(tok, 0.0), 1.0)
    for tok in expanded_tokens:
        query_weights[tok] = max(query_weights.get(tok, 0.0), 0.85)

    q_char_tf = dict(tokenize_char_ngrams(prompt + " " + " ".join(expanded_en)))

    # Merge workspace skills (highest priority) + global skills
    all_skills: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for sk in workspace_skills or []:
        all_skills.append(sk)
        seen_names.add(sk["name"])
    for sk in index.get("skills", []):
        if sk["name"] not in seen_names:
            all_skills.append(sk)

    stats = load_stats() if fb_cfg.get("enabled", True) else {}
    ws_domains = (ws_ctx or {}).get("domains", {}) if ws_cfg.get("enabled", True) else {}
    high_conf_ws_domains = {d for d, c in ws_domains.items() if float(c) >= 0.9}

    k1 = 1.4
    b = 0.65

    # First pass: compute lexical (name + phrase + BM25 + L0 char n-gram) base scores
    prelim: list[dict[str, Any]] = []
    bm25_map: dict[str, float] = {}

    for sk in all_skills:
        name = sk["name"]
        fb_mult, is_muted = get_feedback_multiplier(name, fb_cfg, stats=stats)
        if is_muted:
            continue

        name_l = name.lower()
        name_spaced = name_l.replace("-", " ")
        triggers = sk.get("triggers", [])
        strict_triggers = sk.get("strict_triggers", [])
        tf = sk.get("tf", {})
        doc_len = float(sk.get("doc_len", 50)) or 50.0
        weight = float(sk.get("weight", 1.0))

        name_hit = phrase_matches(name_l, norm_prompt) or (
            "-" in name_l and len(name_spaced) >= 6 and phrase_matches(name_spaced, norm_prompt)
        )

        # strict_triggers gate: allow implicit satisfaction ONLY if workspace strongly matches a strict_trigger domain
        strict_ws_satisfied = False
        if strict_triggers:
            strict_hit = name_hit or any(phrase_matches(st, norm_prompt) for st in strict_triggers)
            if not strict_hit:
                if high_conf_ws_domains and any(st in high_conf_ws_domains for st in strict_triggers):
                    strict_ws_satisfied = True
                else:
                    continue

        score = 0.0
        reasons: list[str] = []

        # Channel 1: Explicit Skill name mention
        if name_hit:
            score += 18.0
            reasons.append(f"name:{name}")

        # Channel 2: Bilingual phrase triggers
        matched_phrases: list[str] = []
        phrase_score = 0.0
        for ph in triggers + strict_triggers:
            if not ph or ph in matched_phrases:
                continue
            if phrase_matches(ph, norm_prompt):
                matched_phrases.append(ph)
                pidf = float(phrase_idf.get(ph, 4.2))
                if ph in GENERIC_PHRASES:
                    p_val = 1.4
                else:
                    eff_len = len(ph) if not is_ascii_word(ph) else min(len(ph) * 0.65, 6.0)
                    len_boost = 0.75 + 0.30 * min(eff_len, 6.0)
                    p_val = 1.35 * pidf * len_boost
                phrase_score += p_val

        if phrase_score > 0:
            score += min(phrase_score, 26.0)
            reasons.append("phrase:" + ",".join(matched_phrases[:3]))

        # Channel 3: Mixed bilingual BM25
        bm25 = 0.0
        bm25_hits: list[str] = []
        for qtok, qw in query_weights.items():
            freq = tf.get(qtok, 0)
            if freq <= 0:
                continue
            tok_idf = float(idf.get(qtok, 3.0))
            denom = freq + k1 * (1.0 - b + b * (doc_len / avgdl))
            contrib = qw * tok_idf * ((freq * (k1 + 1.0)) / denom)
            bm25 += contrib
            if contrib >= 1.2:
                bm25_hits.append(qtok)

        bm25_scaled = bm25 * 0.52
        score += bm25_scaled
        bm25_map[name] = bm25_scaled
        if bm25_hits and not matched_phrases:
            reasons.append("bm25:" + ",".join(bm25_hits[:3]))

        # Channel 4 (L0): Conservative char 3-gram cosine supplement (cannot trigger alone)
        if score >= 1.2 and q_char_tf and sk.get("char_tf"):
            csim = char_ngram_cosine(q_char_tf, sk["char_tf"], char_idf)
            if csim >= 0.24:
                c_bonus = min((csim - 0.18) * 10.0, 3.2)
                score += c_bonus
                if not matched_phrases and not bm25_hits:
                    reasons.append(f"char:{csim:.2f}")

        # If strict_trigger was satisfied only via workspace context, enforce a stricter lexical base
        if strict_ws_satisfied and score < 4.0:
            continue

        prelim.append(
            {
                "skill": sk,
                "base_score": score,
                "weight": weight,
                "fb_mult": fb_mult,
                "reasons": reasons,
            }
        )

    # Optional L1 semantic retrieval + RRF fusion (only if semantic.enabled == True)
    sem_bonuses: dict[str, tuple[float, str]] = {}
    if sem_cfg.get("enabled", False):
        eligible_skills = [p["skill"] for p in prelim]
        sem_bonuses = semantic_rerank(prompt, eligible_skills, bm25_map, sem_cfg)

    scored: list[dict[str, Any]] = []
    for item in prelim:
        sk = item["skill"]
        name = sk["name"]
        score = item["base_score"]
        reasons = list(item["reasons"])

        # Workspace awareness adjustment (strictly gated on base_score >= 3.2 inside helper)
        ws_add, ws_mult, ws_reason = compute_workspace_adjustment(
            sk, ws_ctx or {}, norm_prompt, score, ws_cfg
        )
        if ws_add > 0:
            score += ws_add
        if ws_mult != 1.0:
            score *= ws_mult
        if ws_reason:
            reasons.append(ws_reason)

        # Optional L1 semantic RRF bonus
        if name in sem_bonuses:
            s_bonus, s_reason = sem_bonuses[name]
            score += s_bonus
            reasons.append(s_reason)

        # Skill static weight & bounded usage feedback multiplier
        score *= item["weight"]
        fb_mult = item["fb_mult"]
        if fb_mult != 1.0:
            score *= fb_mult
            reasons.append(f"fb:x{fb_mult:.2f}")

        if score >= min_score:
            scored.append(
                {
                    "name": name,
                    "score": round(score, 2),
                    "path": sk["path"],
                    "zh_summary": sk.get("zh_summary") or sk.get("description", "")[:140],
                    "description": sk.get("description", "")[:180],
                    "source": sk.get("source", ""),
                    "agent_family": sk.get("agent_family", ""),
                    "plugin": sk.get("plugin", ""),
                    "reasons": reasons,
                }
            )

    scored.sort(key=lambda x: x["score"], reverse=True)
    if not scored:
        return []

    top_score = scored[0]["score"]
    cutoff = max(min_score, top_score * relative_ratio)
    return [x for x in scored if x["score"] >= cutoff][:max_results]


def build_injection_message(
    candidates: list[dict[str, Any]],
    prompt: str = "",
    agent: str = "antigravity",
    ws_ctx: dict[str, Any] | None = None,
) -> str:
    """Build language-adaptive (ZH/EN) compact routing context message."""
    is_zh = bool(CJK_RE.search(prompt)) if prompt else True
    ws_domains = list((ws_ctx or {}).get("domains", {}).keys())

    if is_zh:
        header = "[skill-auto-router] 已根据本轮请求从本机全量 Skill 库（含可能被上下文预算截断的技能）自动检索到以下高相关候选："
        if ws_domains:
            header += f"（工作区特征: {', '.join(ws_domains[:4])}）"
        lines = [header]
        for idx, item in enumerate(candidates, 1):
            summary = item.get("zh_summary") or item.get("description", "")
            lines.append(f"{idx}. `{item['name']}` — {summary}")
            lines.append(f"   Path: {item['path']}")
        if agent == "antigravity":
            lines.append(
                "执行要求：动手前请先评估上述候选是否匹配当前任务；若匹配，请立即调用 `read_file` 读取对应 `SKILL.md` 并遵循其指引（不要跳过）。若均不适用或用户明确要求不使用，直接忽略本提示。"
            )
        else:
            lines.append(
                "执行要求：动手前请先评估上述候选是否匹配当前任务；若匹配，请先读取对应 `SKILL.md` 并遵循其指引。若均不适用或用户明确要求不使用，直接忽略本提示。"
            )
        return "\n".join(lines)

    header = "[skill-auto-router] Matched relevant local skills from your full skill library (including skills outside context budget):"
    if ws_domains:
        header += f" (workspace: {', '.join(ws_domains[:4])})"
    lines = [header]
    for idx, item in enumerate(candidates, 1):
        summary = item.get("description") or item.get("zh_summary", "")
        lines.append(f"{idx}. `{item['name']}` — {summary}")
        lines.append(f"   Path: {item['path']}")
    if agent == "antigravity":
        lines.append(
            "Action: Evaluate whether any candidate matches the user's actual intent before proceeding. If relevant, call `read_file` on its `SKILL.md` and follow it. Ignore this hint if none apply."
        )
    else:
        lines.append(
            "Action: Evaluate whether any candidate matches the user's actual intent before proceeding. If relevant, read its `SKILL.md` and follow its workflow. Ignore this hint if none apply."
        )
    return "\n".join(lines)


def route_prompt(
    prompt: str,
    cwd: str = "",
    workspace_paths: list[str] | None = None,
    conversation_id: str = "",
    use_dedup: bool = False,
    active_agent: str = "auto",
    top_k: int | None = None,
    record_stats: bool = False,
) -> dict[str, Any]:
    skip, skip_reason = should_skip_prompt(prompt)
    if skip:
        return {"skipped": True, "reason": skip_reason, "candidates": [], "workspace": {}}

    if use_dedup and check_and_mark_dedup(conversation_id, prompt):
        return {"skipped": True, "reason": "dedup_same_turn", "candidates": [], "workspace": {}}

    ws_dirs: list[str] = []
    if cwd:
        ws_dirs.append(cwd)
    if workspace_paths:
        ws_dirs.extend([p for p in workspace_paths if p and p not in ws_dirs])

    cfg = load_config(ws_dirs)
    index = build_global_index(force=False, active_agent=active_agent, config=cfg)
    ws_skills = scan_workspace_skills(ws_dirs)
    ws_ctx = detect_workspace_context(ws_dirs) if cfg.get("workspace_awareness", {}).get("enabled", True) else {}

    candidates = score_skills(
        prompt=prompt,
        index=index,
        workspace_skills=ws_skills,
        ws_ctx=ws_ctx,
        config=cfg,
        top_k=top_k,
    )

    if record_stats and candidates and cfg.get("feedback", {}).get("enabled", True):
        record_impressions([c["name"] for c in candidates])

    return {
        "skipped": False,
        "reason": "",
        "workspace": ws_ctx,
        "candidates": candidates,
    }
