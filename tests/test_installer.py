"""Tests for universal multi-agent installer: auto-detect, idempotent merge, backups, migration, uninstall."""

from __future__ import annotations

import json
import subprocess
import sys

from tests.helpers import REPO_ROOT, IsolatedRouterTestCase


class TestInstaller(IsolatedRouterTestCase):
    def _run_installer(self, args: list[str]) -> dict:
        cmd = [sys.executable, "-X", "utf8", str(REPO_ROOT / "scripts" / "install.py"), *args]
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            env=self.make_subprocess_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        return json.loads(proc.stdout.decode("utf-8"))

    def test_auto_install_idempotent_backup_and_uninstall(self) -> None:
        # Simulate installed Antigravity (with legacy aliases_zh.json), Claude, WorkBuddy, Qwen, Gemini, Codex, Cursor, Kimi, Trae
        ag_legacy = self.fake_home / ".gemini" / "config" / "plugins" / "skill-auto-router" / "scripts"
        ag_legacy.mkdir(parents=True)
        (ag_legacy / "aliases_zh.json").write_text(
            json.dumps({"skills": {"legacy-demo": {"zh_summary": "旧词典迁移验证", "triggers": ["旧暗号"]}}}, ensure_ascii=False),
            encoding="utf-8",
        )

        # Pre-existing Claude settings with another hook to verify preservation & .bak backup
        claude_dir = self.fake_home / ".claude"
        claude_dir.mkdir(parents=True)
        (claude_dir / "settings.json").write_text(
            json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "echo keep-me"}]}]}}),
            encoding="utf-8",
        )

        for d in (
            self.fake_home / ".codebuddy",
            self.fake_home / ".qwen",
            self.fake_home / ".codex",
            self.fake_home / ".cursor",
            self.fake_home / ".kimi",
            self.fake_home / ".trae",
        ):
            d.mkdir(parents=True, exist_ok=True)

        # Run --auto twice to verify idempotency
        res1 = self._run_installer(["--auto"])
        self.assertEqual(res1["status"], "ok")
        for expected_target in ("antigravity", "claude", "workbuddy", "qwen", "gemini", "codex", "cursor", "kimi", "trae"):
            self.assertIn(expected_target, res1["actions"])

        # Legacy aliases migrated losslessly to user data dir
        migrated_path = self.fake_data / "aliases.json"
        self.assertTrue(migrated_path.is_file())
        self.assertIn("legacy-demo", migrated_path.read_text(encoding="utf-8"))

        # .bak backup created and existing user hook preserved
        self.assertTrue((claude_dir / "settings.json.bak").is_file())
        claude_cfg1 = json.loads((claude_dir / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(len(claude_cfg1["hooks"]["UserPromptSubmit"]), 2)

        # Second install must NOT duplicate hooks
        self._run_installer(["--auto"])
        claude_cfg2 = json.loads((claude_dir / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(len(claude_cfg2["hooks"]["UserPromptSubmit"]), 2)

        # Uninstall must remove our hooks cleanly while keeping other hooks & user aliases
        unres = self._run_installer(["--uninstall", "--target", "claude,workbuddy,qwen,gemini,codex,cursor,kimi,trae,antigravity"])
        self.assertEqual(unres["status"], "ok")
        claude_after = json.loads((claude_dir / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(len(claude_after["hooks"]["UserPromptSubmit"]), 1)
        self.assertEqual(claude_after["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"], "echo keep-me")
        # User migrated aliases remain untouched after uninstall
        self.assertTrue(migrated_path.is_file())

    def test_mcp_and_doctor_outputs(self) -> None:
        mcp_out = self._run_installer(["--target", "mcp"])
        self.assertIn("skill-auto-router", mcp_out["actions"]["mcp"]["mcpServers"])

        doc_out = self._run_installer(["--doctor"])
        self.assertEqual(doc_out["version"], "2.0.0")
        self.assertIn("mcp_snippet", doc_out)
