"""Tests for multi-agent skill scanning, frontmatter parsing, layered aliases, and index caching."""

from __future__ import annotations

import json
import time

from skill_router.config import load_merged_aliases
from skill_router.indexer import build_global_index
from skill_router.scanner import compute_environment_signature, scan_workspace_skills
from tests.helpers import IsolatedRouterTestCase, write_skill


class TestScannerAndIndexer(IsolatedRouterTestCase):
    def test_multi_agent_discovery_and_flat_md_filtering(self) -> None:
        # Populate skills across global + Chinese + international agent paths
        write_skill(self.fake_home / ".agents" / "skills", "global-skill", "Generic shared agent workflow.")
        write_skill(self.fake_home / ".claude" / "skills", "claude-tdd", "Test driven development in Claude Code.")
        write_skill(self.fake_home / ".codebuddy" / "skills", "workbuddy-ops", "WorkBuddy deployment automation.")
        write_skill(self.fake_home / ".qwen" / "skills", "qwen-refactor", "Refactor TypeScript services with Qwen Code.")
        write_skill(self.fake_home / ".trae" / "skills", "trae-ui", "Trae visual UI review checklist.")

        # Kimi flat .md with valid frontmatter vs plain README.md (must ignore README.md)
        kimi_dir = self.fake_home / ".kimi" / "skills"
        kimi_dir.mkdir(parents=True, exist_ok=True)
        (kimi_dir / "pr-review.md").write_text(
            "---\nname: kimi-pr-review\ndescription: Review pull requests for security and style.\n---\n# PR\n",
            encoding="utf-8",
        )
        (kimi_dir / "README.md").write_text("# Not a skill\nJust notes.\n", encoding="utf-8")

        # Antigravity disabled plugin must be skipped
        ag_plugins = self.fake_home / ".gemini" / "config" / "plugins"
        write_skill(ag_plugins / "enabled-plug" / "skills", "ag-enabled", "Active Antigravity plugin skill.")
        write_skill(ag_plugins / "disabled-plug" / "skills", "ag-disabled", "Disabled plugin skill.")
        (ag_plugins / "disabled-plug" / "plugin.json").write_text(
            json.dumps({"name": "disabled-plug", "disabled": True}), encoding="utf-8"
        )

        idx = build_global_index(force=True)
        names = {s["name"] for s in idx["skills"]}

        self.assertIn("global-skill", names)
        self.assertIn("claude-tdd", names)
        self.assertIn("workbuddy-ops", names)
        self.assertIn("qwen-refactor", names)
        self.assertIn("trae-ui", names)
        self.assertIn("kimi-pr-review", names)
        self.assertIn("ag-enabled", names)
        self.assertNotIn("ag-disabled", names)
        self.assertNotIn("README", names)

    def test_layered_aliases_and_fingerprint_invalidation(self) -> None:
        write_skill(self.fake_home / ".agents" / "skills", "my-custom-skill", "Custom helper workflow.")

        sig1 = compute_environment_signature()
        idx1 = build_global_index(force=False)
        self.assertEqual(idx1["skill_count"], 1)

        # Add user-level custom alias (must survive upgrades & change fingerprint)
        time.sleep(0.02)
        (self.fake_data / "aliases.json").write_text(
            json.dumps(
                {
                    "skills": {
                        "my-custom-skill": {
                            "zh_summary": "自定义私有工作流",
                            "triggers": ["私人暗号测试"],
                        }
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        sig2 = compute_environment_signature()
        self.assertNotEqual(sig1, sig2)

        idx2 = build_global_index(force=False)
        sk = idx2["skills"][0]
        self.assertEqual(sk["zh_summary"], "自定义私有工作流")
        self.assertIn("私人暗号测试", sk["triggers"])

        # Workspace-level .skill-router.json merges on top
        (self.fake_ws / ".skill-router.json").write_text(
            json.dumps({"concept_map": {"自定义概念": ["custom-concept-en"]}}, ensure_ascii=False),
            encoding="utf-8",
        )
        merged = load_merged_aliases([str(self.fake_ws)])
        self.assertIn("自定义概念", merged["concept_map"])
        # Built-in concept_map must also be present
        self.assertIn("卡顿", merged["concept_map"])

    def test_workspace_skill_discovery(self) -> None:
        write_skill(self.fake_ws / ".trae" / "skills", "local-invoice-audit", "Audit invoices and tax numbers.")
        ws_skills = scan_workspace_skills([str(self.fake_ws)])
        self.assertEqual([s["name"] for s in ws_skills], ["local-invoice-audit"])
        self.assertGreaterEqual(ws_skills[0]["weight"], 1.25)
