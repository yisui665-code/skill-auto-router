"""End-to-end subprocess hook protocol tests across all supported agents."""

from __future__ import annotations

import json
import subprocess
import sys
import uuid

from tests.helpers import REPO_ROOT, IsolatedRouterTestCase, write_skill
from skill_router.feedback import load_stats


class TestAdaptersE2E(IsolatedRouterTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.skill_path = write_skill(
            self.fake_home / ".agents" / "skills",
            "scroll-animation-pro",
            "Fix janky CSS scroll animations, ScrollTrigger pin and 60fps performance.",
        )

    def _run_hook(self, payload: dict, extra_args: list[str] | None = None) -> dict:
        cmd = [sys.executable, "-X", "utf8", str(REPO_ROOT / "scripts" / "route_hook.py"), *(extra_args or [])]
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            env=self.make_subprocess_env(),
            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        return json.loads(proc.stdout.decode("utf-8"))

    def test_antigravity_preinvocation_and_dedup(self) -> None:
        conv_id = f"ag-{uuid.uuid4().hex[:8]}"
        payload = {
            "conversationId": conv_id,
            "cwd": str(self.fake_ws),
            "workspacePaths": [str(self.fake_ws)],
            "lastUserInput": "Fix janky CSS scroll animations and ScrollTrigger performance",
            "hookEventName": "PreInvocation",
            "invocationNum": 1,
        }
        out1 = self._run_hook(payload)
        msg = out1["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("scroll-animation-pro", msg)
        self.assertIn("read_file", msg)

        # Same turn dedup -> {}
        payload["invocationNum"] = 2
        out2 = self._run_hook(payload)
        self.assertEqual(out2, {})

    def test_claude_workbuddy_qwen_codex_user_prompt_submit(self) -> None:
        for agent in ("claude", "workbuddy", "qwen", "codex"):
            out = self._run_hook(
                {
                    "session_id": f"{agent}-1",
                    "cwd": str(self.fake_ws),
                    "hook_event_name": "UserPromptSubmit",
                    "prompt": "帮我优化这个滚动动画卡顿掉帧问题",
                },
                extra_args=["--agent", agent],
            )
            hso = out.get("hookSpecificOutput", {})
            self.assertEqual(hso.get("hookEventName"), "UserPromptSubmit", f"Failed for {agent}: {out}")
            self.assertIn("scroll-animation-pro", hso.get("additionalContext", ""))
            # Chinese prompt -> Chinese instructions
            self.assertIn("执行要求", hso.get("additionalContext", ""))

    def test_claude_post_tool_use_records_acceptance(self) -> None:
        out = self._run_hook(
            {
                "session_id": "claude-ptu",
                "cwd": str(self.fake_ws),
                "hook_event_name": "PostToolUse",
                "tool_name": "Read",
                "tool_input": {"file_path": str(self.skill_path)},
            },
            extra_args=["--agent", "claude"],
        )
        self.assertEqual(out, {})
        st = load_stats()
        self.assertGreaterEqual(st["skills"]["scroll-animation-pro"]["accepts"], 1.0)

    def test_gemini_cli_before_agent(self) -> None:
        out = self._run_hook(
            {
                "session_id": "gem-1",
                "cwd": str(self.fake_ws),
                "hook_event_name": "BeforeAgent",
                "prompt": "Fix janky CSS scroll animations and ScrollTrigger",
            },
            extra_args=["--agent", "gemini"],
        )
        hso = out.get("hookSpecificOutput", {})
        self.assertEqual(hso.get("hookEventName"), "BeforeAgent")
        self.assertIn("scroll-animation-pro", hso.get("additionalContext", ""))

    def test_cursor_session_start_and_before_submit(self) -> None:
        out_start = self._run_hook(
            {
                "hook_event_name": "sessionStart",
                "workspace_roots": [str(self.fake_ws)],
            },
            extra_args=["--agent", "cursor"],
        )
        self.assertTrue(out_start.get("continue"))
        self.assertIn("local skills are indexed", out_start.get("additional_context", ""))

        out_before = self._run_hook(
            {
                "hook_event_name": "beforeSubmitPrompt",
                "prompt": "hello",
                "workspace_roots": [str(self.fake_ws)],
            },
            extra_args=["--agent", "cursor"],
        )
        self.assertEqual(out_before, {"continue": True})
