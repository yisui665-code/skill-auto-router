"""Index builder and atomic cache manager for BM25, phrase IDF, char n-grams, and optional embeddings."""

from __future__ import annotations

import json
import math
import os
import time
from collections import Counter
from typing import Any

from .config import get_index_path, load_config
from .scanner import compute_environment_signature, scan_all_global_skills

INDEX_VERSION = 2

_MEM_INDEX_CACHE: dict[tuple[str, str], dict[str, Any]] = {}


def build_global_index(
    force: bool = False,
    active_agent: str = "auto",
    config: dict[str, Any] | None = None,
    build_semantic: bool = False,
) -> dict[str, Any]:
    """Build or load cached full bilingual index across all installed skills."""
    cfg = config or load_config()
    scan_scope = active_agent if cfg.get("scan_mode") == "strict" else "auto"
    index_path = get_index_path(scan_scope)
    sig = compute_environment_signature(cfg, scan_scope)
    mem_key = (str(index_path), sig)

    if not force and not build_semantic and mem_key in _MEM_INDEX_CACHE:
        return _MEM_INDEX_CACHE[mem_key]

    if not force and index_path.is_file():
        try:
            cached = json.loads(index_path.read_text(encoding="utf-8"))
            if cached.get("signature") == sig and cached.get("version") == INDEX_VERSION:
                _MEM_INDEX_CACHE[mem_key] = cached
                if build_semantic:
                    from .semantic import sync_embedding_cache

                    sync_embedding_cache(cached.get("skills", []), cfg.get("semantic", {}))
                return cached
        except Exception:
            pass

    skills, aliases = scan_all_global_skills(cfg, scan_scope)

    n_docs = max(len(skills), 1)
    # Smooth minimum corpus size so small libraries (1-24 skills) do not suffer BM25 IDF collapse,
    # while large libraries (>= 25 skills) remain mathematically identical to standard BM25.
    eff_n = max(n_docs, 25)
    df: Counter[str] = Counter()
    phrase_df: Counter[str] = Counter()
    char_df: Counter[str] = Counter()
    total_len = 0

    for sk in skills:
        total_len += sk["doc_len"]
        for tok in sk["tf"].keys():
            df[tok] += 1
        for ph in set(sk["triggers"] + sk["strict_triggers"]):
            phrase_df[ph] += 1
        for cg in sk.get("char_tf", {}).keys():
            char_df[cg] += 1

    avgdl = total_len / n_docs
    idf = {
        tok: round(math.log((eff_n - min(freq, eff_n) + 0.5) / (freq + 0.5) + 1.0), 4)
        for tok, freq in df.items()
    }
    phrase_idf = {
        ph: round(math.log((eff_n + 1.0) / (freq + 0.5)) + 0.5, 4)
        for ph, freq in phrase_df.items()
    }
    char_idf = {
        cg: round(math.log((eff_n + 1.0) / (freq + 0.5)) + 1.0, 4)
        for cg, freq in char_df.items()
    }

    payload = {
        "version": INDEX_VERSION,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "signature": sig,
        "scope": scan_scope,
        "skill_count": len(skills),
        "avgdl": round(avgdl, 3),
        "idf": idf,
        "phrase_idf": phrase_idf,
        "char_idf": char_idf,
        "concept_map": aliases.get("concept_map", {}),
        "skills": skills,
    }

    tmp_path = index_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, index_path)
    _MEM_INDEX_CACHE[mem_key] = payload

    if build_semantic or (cfg.get("semantic", {}).get("enabled") and force):
        from .semantic import sync_embedding_cache

        sync_embedding_cache(skills, cfg.get("semantic", {}))

    return payload
