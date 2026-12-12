"""Two-tier semantic retrieval: L0 zero-dep char n-gram cosine + L1 optional Ollama/OpenAI embeddings with strict Fail-Open."""

from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from typing import Any

from .config import get_embeddings_path, log_error

EMBED_CACHE_VERSION = 1


def char_ngram_cosine(
    q_char_tf: dict[str, int],
    d_char_tf: dict[str, int],
    char_idf: dict[str, float],
) -> float:
    """L0 zero-dependency TF-IDF weighted character 3-gram cosine similarity."""
    if not q_char_tf or not d_char_tf:
        return 0.0
    dot = 0.0
    q_norm_sq = 0.0
    for term, qf in q_char_tf.items():
        w = float(char_idf.get(term, 2.0)) * qf
        q_norm_sq += w * w
        df = d_char_tf.get(term, 0)
        if df > 0:
            dot += w * (float(char_idf.get(term, 2.0)) * df)
    if dot <= 0.0 or q_norm_sq <= 0.0:
        return 0.0
    d_norm_sq = 0.0
    for term, df in d_char_tf.items():
        w = float(char_idf.get(term, 2.0)) * df
        d_norm_sq += w * w
    if d_norm_sq <= 0.0:
        return 0.0
    return dot / math.sqrt(q_norm_sq * d_norm_sq)


def vector_cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / math.sqrt(na * nb)


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_sec: float,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        return json.loads(body)


def fetch_embeddings(
    texts: list[str],
    sem_cfg: dict[str, Any],
    timeout_ms: int | None = None,
) -> list[list[float]] | None:
    """
    Fetch embeddings using stdlib urllib only.
    Supports:
      - provider='ollama': POST {base_url}/api/embed (auto-fallback to /api/embeddings)
      - provider='openai': POST {base_url}/v1/embeddings (Bearer token from env var api_key_env)
    Returns None on any timeout/network/API error (strict Fail-Open).
    """
    if not texts:
        return []
    provider = str(sem_cfg.get("provider", "ollama")).strip().lower()
    base_url = str(sem_cfg.get("base_url", "http://127.0.0.1:11434")).rstrip("/")
    model = str(sem_cfg.get("model", "nomic-embed-text")).strip()
    t_ms = timeout_ms if timeout_ms is not None else int(sem_cfg.get("timeout_ms", 400))
    timeout_sec = max(t_ms / 1000.0, 0.05)

    headers = {"Content-Type": "application/json"}

    try:
        if provider == "ollama":
            try:
                res = _http_post_json(
                    f"{base_url}/api/embed",
                    {"model": model, "input": texts},
                    headers,
                    timeout_sec,
                )
                embs = res.get("embeddings")
                if isinstance(embs, list) and len(embs) == len(texts):
                    return [[float(v) for v in vec] for vec in embs]
            except urllib.error.HTTPError as http_err:
                if http_err.code != 404:
                    raise
                # Fallback for older Ollama versions supporting /api/embeddings (single prompt)
                out_vecs: list[list[float]] = []
                for text in texts:
                    res_old = _http_post_json(
                        f"{base_url}/api/embeddings",
                        {"model": model, "prompt": text},
                        headers,
                        timeout_sec,
                    )
                    vec = res_old.get("embedding")
                    if not isinstance(vec, list):
                        return None
                    out_vecs.append([float(v) for v in vec])
                return out_vecs
            return None

        if provider == "openai":
            api_key_env = str(sem_cfg.get("api_key_env", "OPENAI_API_KEY")).strip()
            api_key = os.environ.get(api_key_env, "").strip() if api_key_env else ""
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            endpoint = base_url if base_url.endswith("/embeddings") else f"{base_url}/v1/embeddings"
            res = _http_post_json(
                endpoint,
                {"model": model, "input": texts},
                headers,
                timeout_sec,
            )
            data_items = res.get("data")
            if isinstance(data_items, list) and len(data_items) == len(texts):
                data_items = sorted(data_items, key=lambda x: int(x.get("index", 0)))
                return [[float(v) for v in item["embedding"]] for item in data_items]
            return None

        log_error(f"Unsupported semantic provider: {provider}")
        return None
    except Exception as exc:
        log_error(f"Semantic embedding request skipped (fail-open): {exc!r}")
        return None


def _skill_embed_text(sk: dict[str, Any]) -> str:
    parts = [
        sk.get("name", ""),
        sk.get("zh_summary", ""),
        sk.get("description", ""),
        " ".join(sk.get("triggers", [])[:12]),
    ]
    return " | ".join(p for p in parts if p).strip()[:512]


def load_embedding_cache(sem_cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    path = get_embeddings_path()
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(raw, dict) or raw.get("version") != EMBED_CACHE_VERSION:
            return {}
        if raw.get("provider") != sem_cfg.get("provider") or raw.get("model") != sem_cfg.get("model"):
            return {}
        vectors = raw.get("vectors", {})
        return vectors if isinstance(vectors, dict) else {}
    except Exception:
        return {}


def sync_embedding_cache(skills: list[dict[str, Any]], sem_cfg: dict[str, Any]) -> dict[str, Any]:
    """Incrementally compute and cache embeddings for new or modified skills."""
    if not sem_cfg.get("enabled", False):
        return {"status": "disabled", "cached": 0, "updated": 0}

    existing = load_embedding_cache(sem_cfg)
    updated_map: dict[str, dict[str, Any]] = {}
    to_compute: list[dict[str, Any]] = []

    for sk in skills:
        name = sk["name"]
        chash = sk.get("content_hash", "")
        prev = existing.get(name)
        if isinstance(prev, dict) and prev.get("hash") == chash and isinstance(prev.get("vec"), list):
            updated_map[name] = prev
        else:
            to_compute.append(sk)

    timeout_ms = int(sem_cfg.get("index_timeout_ms", 15000))
    batch_size = 32
    computed_count = 0

    for i in range(0, len(to_compute), batch_size):
        batch = to_compute[i : i + batch_size]
        texts = [_skill_embed_text(sk) for sk in batch]
        vecs = fetch_embeddings(texts, sem_cfg, timeout_ms=timeout_ms)
        if vecs is None:
            break
        for sk, vec in zip(batch, vecs):
            updated_map[sk["name"]] = {"hash": sk.get("content_hash", ""), "vec": vec}
            computed_count += 1

    payload = {
        "version": EMBED_CACHE_VERSION,
        "provider": sem_cfg.get("provider", "ollama"),
        "model": sem_cfg.get("model", "nomic-embed-text"),
        "vectors": updated_map,
    }
    path = get_embeddings_path()
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except Exception as exc:
        log_error(f"Failed to persist embedding cache: {exc!r}")

    return {"status": "ok", "cached": len(updated_map), "updated": computed_count}


def semantic_rerank(
    prompt: str,
    skills: list[dict[str, Any]],
    bm25_scores: dict[str, float],
    sem_cfg: dict[str, Any],
) -> dict[str, tuple[float, str]]:
    """
    L1 optional vector recall + RRF fusion with BM25.
    Returns {skill_name: (bonus_score, reason_tag)}. Always returns {} on error/timeout.
    """
    if not sem_cfg.get("enabled", False):
        return {}

    vectors = load_embedding_cache(sem_cfg)
    if not vectors:
        return {}

    q_vecs = fetch_embeddings([prompt[:512]], sem_cfg, timeout_ms=int(sem_cfg.get("timeout_ms", 400)))
    if not q_vecs or not q_vecs[0]:
        return {}
    q_vec = q_vecs[0]

    min_cosine = float(sem_cfg.get("min_cosine", 0.45))
    rrf_k = max(int(sem_cfg.get("rrf_k", 40)), 1)
    max_bonus = float(sem_cfg.get("max_bonus", 6.0))

    sem_ranked: list[tuple[str, float]] = []
    for sk in skills:
        name = sk["name"]
        rec = vectors.get(name)
        if not isinstance(rec, dict) or not isinstance(rec.get("vec"), list):
            continue
        cos = vector_cosine(q_vec, rec["vec"])
        if cos >= min_cosine:
            sem_ranked.append((name, cos))

    if not sem_ranked:
        return {}

    sem_ranked.sort(key=lambda x: x[1], reverse=True)
    sem_top = sem_ranked[:20]

    bm25_order = [
        name
        for name, _sc in sorted(bm25_scores.items(), key=lambda x: x[1], reverse=True)
        if _sc > 0
    ]
    bm25_rank = {name: idx + 1 for idx, name in enumerate(bm25_order)}

    bonuses: dict[str, tuple[float, str]] = {}
    for rank_idx, (name, cos) in enumerate(sem_top, 1):
        rrf = 1.0 / (rrf_k + rank_idx)
        if name in bm25_rank:
            rrf += 0.5 / (rrf_k + bm25_rank[name])
        # Scale RRF + cosine excess cleanly into [0, max_bonus]
        cos_strength = max(0.0, min(1.0, (cos - min_cosine) / max(1.0 - min_cosine, 0.1)))
        bonus = min(max_bonus, (rrf * rrf_k * 2.5) + cos_strength * (max_bonus * 0.65))
        bonuses[name] = (round(bonus, 3), f"sem:{cos:.2f}")

    return bonuses
