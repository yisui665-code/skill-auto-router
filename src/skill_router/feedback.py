"""Local usage statistics, acceptance tracking, and bounded preference weighting."""

from __future__ import annotations

import json
import os
import time
from typing import Any

from .config import get_stats_path, log_error

STATS_VERSION = 1


def _default_stats() -> dict[str, Any]:
    return {
        "version": STATS_VERSION,
        "muted": [],
        "skills": {},
    }


def load_stats() -> dict[str, Any]:
    path = get_stats_path()
    if not path.is_file():
        return _default_stats()
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(data, dict):
            return _default_stats()
        data.setdefault("version", STATS_VERSION)
        data.setdefault("muted", [])
        data.setdefault("skills", {})
        return data
    except Exception:
        return _default_stats()


def save_stats(stats: dict[str, Any]) -> None:
    path = get_stats_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except Exception as exc:
        log_error(f"Failed to save usage stats: {exc!r}")


def _ensure_entry(stats: dict[str, Any], skill_name: str, now: float) -> dict[str, Any]:
    skills = stats.setdefault("skills", {})
    entry = skills.get(skill_name)
    if not isinstance(entry, dict):
        entry = {
            "impressions": 0.0,
            "accepts": 0.0,
            "manual_boost": 0.0,
            "last_seen": now,
        }
        skills[skill_name] = entry
    return entry


def record_impressions(skill_names: list[str], now: float | None = None) -> None:
    if not skill_names:
        return
    ts = now if now is not None else time.time()
    stats = load_stats()
    for name in skill_names:
        if not name:
            continue
        entry = _ensure_entry(stats, name, ts)
        entry["impressions"] = round(float(entry.get("impressions", 0.0)) + 1.0, 3)
        entry["last_seen"] = ts
    save_stats(stats)


def record_accept(skill_name: str, now: float | None = None) -> None:
    if not skill_name:
        return
    ts = now if now is not None else time.time()
    stats = load_stats()
    entry = _ensure_entry(stats, skill_name, ts)
    entry["accepts"] = round(float(entry.get("accepts", 0.0)) + 1.0, 3)
    # Keep impressions >= accepts so rate never exceeds 1.0
    entry["impressions"] = round(max(float(entry.get("impressions", 0.0)), entry["accepts"]), 3)
    entry["last_seen"] = ts
    save_stats(stats)


def apply_manual_feedback(
    skill_name: str,
    action: str,
    reset_all: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Apply explicit user feedback: like | dislike | mute | unmute | reset."""
    ts = now if now is not None else time.time()
    stats = load_stats()
    act = action.strip().lower()

    if act == "reset" and reset_all:
        fresh = _default_stats()
        save_stats(fresh)
        return {"status": "ok", "action": "reset_all"}

    if not skill_name:
        return {"status": "error", "message": "skill_name is required"}

    muted: list[str] = list(stats.get("muted", []))
    entry = _ensure_entry(stats, skill_name, ts)

    if act == "like":
        if skill_name in muted:
            muted.remove(skill_name)
        entry["manual_boost"] = round(min(float(entry.get("manual_boost", 0.0)) + 0.15, 0.35), 3)
        entry["last_seen"] = ts
    elif act == "dislike":
        entry["manual_boost"] = round(max(float(entry.get("manual_boost", 0.0)) - 0.15, -0.35), 3)
        entry["last_seen"] = ts
    elif act == "mute":
        if skill_name not in muted:
            muted.append(skill_name)
    elif act == "unmute":
        if skill_name in muted:
            muted.remove(skill_name)
    elif act == "reset":
        if skill_name in muted:
            muted.remove(skill_name)
        stats["skills"].pop(skill_name, None)
    else:
        return {"status": "error", "message": f"Unknown feedback action: {action}"}

    stats["muted"] = sorted(set(muted))
    save_stats(stats)
    return {
        "status": "ok",
        "skill": skill_name,
        "action": act,
        "muted": skill_name in stats["muted"],
        "entry": stats["skills"].get(skill_name),
    }


def get_feedback_multiplier(
    skill_name: str,
    fb_cfg: dict[str, Any],
    stats: dict[str, Any] | None = None,
    now: float | None = None,
) -> tuple[float, bool]:
    """
    Compute (multiplier, is_muted) with exponential time decay and Bayesian smoothing.
    Multiplier is strictly clamped to [min_multiplier, max_multiplier] (default [0.65, 1.35]).
    """
    if not fb_cfg.get("enabled", True):
        return 1.0, False

    st = stats if stats is not None else load_stats()
    if skill_name in set(st.get("muted", [])):
        return 0.0, True

    entry = st.get("skills", {}).get(skill_name)
    if not isinstance(entry, dict):
        return 1.0, False

    ts = now if now is not None else time.time()
    half_life = max(float(fb_cfg.get("half_life_days", 30.0)), 1.0)
    min_mult = float(fb_cfg.get("min_multiplier", 0.65))
    max_mult = float(fb_cfg.get("max_multiplier", 1.35))

    last_seen = float(entry.get("last_seen", ts))
    age_days = max((ts - last_seen) / 86400.0, 0.0)
    decay = 0.5 ** (age_days / half_life)

    imp = float(entry.get("impressions", 0.0)) * decay
    acc = float(entry.get("accepts", 0.0)) * decay
    manual_boost = float(entry.get("manual_boost", 0.0))

    # Bayesian smoothing with prior alpha=2.0, beta=2.0 -> neutral 0.5 when no history
    rate = (acc + 2.0) / (imp + 4.0)
    auto_mult = 1.0 + (rate - 0.5) * 0.5  # [0.75, 1.25]
    final_mult = auto_mult + manual_boost
    clamped = max(min_mult, min(max_mult, final_mult))
    return round(clamped, 4), False


def get_stats_summary(top_n: int = 10) -> dict[str, Any]:
    st = load_stats()
    rows: list[dict[str, Any]] = []
    for name, meta in st.get("skills", {}).items():
        if not isinstance(meta, dict):
            continue
        imp = float(meta.get("impressions", 0.0))
        acc = float(meta.get("accepts", 0.0))
        rate = round(acc / imp, 3) if imp > 0 else 0.0
        rows.append(
            {
                "name": name,
                "impressions": round(imp, 1),
                "accepts": round(acc, 1),
                "accept_rate": rate,
                "manual_boost": round(float(meta.get("manual_boost", 0.0)), 3),
            }
        )
    rows.sort(key=lambda r: (r["accepts"], r["manual_boost"], r["impressions"]), reverse=True)
    return {
        "tracked_skills": len(rows),
        "muted": list(st.get("muted", [])),
        "top_skills": rows[:top_n],
    }
