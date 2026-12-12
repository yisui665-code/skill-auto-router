"""Tests for local usage statistics, decay, bounded multipliers, and manual feedback."""

from __future__ import annotations

import time

from tests.helpers import IsolatedRouterTestCase, write_skill
from skill_router.config import DEFAULT_CONFIG
from skill_router.feedback import (
    apply_manual_feedback,
    get_feedback_multiplier,
    get_stats_summary,
    record_accept,
    record_impressions,
)
from skill_router.indexer import build_global_index
from skill_router.scorer import route_prompt


class TestFeedback(IsolatedRouterTestCase):
    def test_bounded_multiplier_and_time_decay(self) -> None:
        fb_cfg = DEFAULT_CONFIG["feedback"]
        now = time.time()

        # Neutral baseline
        m0, muted0 = get_feedback_multiplier("alpha", fb_cfg, now=now)
        self.assertEqual(m0, 1.0)
        self.assertFalse(muted0)

        # Heavy acceptance boosts within [0.65, 1.35]
        for _ in range(30):
            record_impressions(["alpha"], now=now)
            record_accept("alpha", now=now)
        m_high, _ = get_feedback_multiplier("alpha", fb_cfg, now=now)
        self.assertGreater(m_high, 1.15)
        self.assertLessEqual(m_high, 1.35)

        # Many impressions with 0 accepts lowers within [0.65, 1.35]
        for _ in range(30):
            record_impressions(["noisy"], now=now)
        m_low, _ = get_feedback_multiplier("noisy", fb_cfg, now=now)
        self.assertLess(m_low, 0.85)
        self.assertGreaterEqual(m_low, 0.65)

        # After 120 days (4 half-lives), extreme acceptance decays back closer to 1.0
        m_decayed, _ = get_feedback_multiplier("alpha", fb_cfg, now=now + 120 * 86400)
        self.assertLess(m_decayed, m_high)
        self.assertGreater(m_decayed, 1.0)

    def test_mute_unmute_and_like_effect_on_routing(self) -> None:
        sdir = self.fake_home / ".agents" / "skills"
        write_skill(sdir, "skill-alpha", "Optimize chart rendering and bar chart graphics.")
        write_skill(sdir, "skill-beta", "Optimize chart rendering and bar chart graphics.")
        build_global_index(force=True)

        # Mute skill-alpha -> immediately excluded from candidates
        apply_manual_feedback("skill-alpha", "mute")
        res_muted = route_prompt("Optimize chart rendering and bar chart graphics", use_dedup=False)
        names = [c["name"] for c in res_muted["candidates"]]
        self.assertNotIn("skill-alpha", names)
        self.assertIn("skill-beta", names)

        # Unmute + like skill-alpha -> outranks skill-beta
        apply_manual_feedback("skill-alpha", "unmute")
        apply_manual_feedback("skill-alpha", "like")
        apply_manual_feedback("skill-alpha", "like")
        res_liked = route_prompt("Optimize chart rendering and bar chart graphics", use_dedup=False)
        self.assertEqual(res_liked["candidates"][0]["name"], "skill-alpha")

        summary = get_stats_summary()
        self.assertEqual(summary["muted"], [])
        self.assertGreaterEqual(summary["tracked_skills"], 1)

        # Reset all
        apply_manual_feedback("", "reset", reset_all=True)
        self.assertEqual(get_stats_summary()["tracked_skills"], 0)
