"""End-to-end tests for zero-dependency stdio MCP Server (both NDJSON and Content-Length framing)."""

from __future__ import annotations

import json
import subprocess
import sys

from skill_router.feedback import load_stats
from tests.helpers import REPO_ROOT, IsolatedRouterTestCase, write_skill


class TestMCPServer(IsolatedRouterTestCase):
    def setUp(self) -> None:
        super().setUp()
        write_skill(
            self.fake_home / ".agents" / "skills",
            "mcp-test-skill",
            "Automate database schema migrations and Postgres indexing.",
            body="# DB Migration\nStep 1: Backup database.\n",
        )

    def _run_mcp_ndjson(self, requests: list[dict]) -> list[dict]:
        raw_in = "\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n"
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(REPO_ROOT / "scripts" / "route_hook.py"), "--mcp"],
            cwd=str(REPO_ROOT),
            env=self.make_subprocess_env(),
            input=raw_in.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        lines = [ln for ln in proc.stdout.decode("utf-8").splitlines() if ln.strip()]
        return [json.loads(ln) for ln in lines]

    def test_ndjson_full_tool_lifecycle(self) -> None:
        responses = self._run_mcp_ndjson(
            [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "route_skills", "arguments": {"query": "Postgres database schema migration"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "read_skill", "arguments": {"name": "mcp-test-skill"}},
                },
                # Path traversal / unindexed skill must be rejected cleanly
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "read_skill", "arguments": {"name": "../../etc/passwd"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {"name": "skill_feedback", "arguments": {"name": "mcp-test-skill", "action": "like"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "router_stats", "arguments": {}},
                },
            ]
        )

        by_id = {r["id"]: r for r in responses}
        self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "skill-auto-router")
        tool_names = {t["name"] for t in by_id[2]["result"]["tools"]}
        self.assertEqual(tool_names, {"route_skills", "read_skill", "skill_feedback", "router_stats"})

        route_data = json.loads(by_id[3]["result"]["content"][0]["text"])
        self.assertEqual(route_data["candidates"][0]["name"], "mcp-test-skill")

        read_data = json.loads(by_id[4]["result"]["content"][0]["text"])
        self.assertIn("Step 1: Backup database.", read_data["content"])
        self.assertFalse(by_id[4]["result"]["isError"])

        # Traversal blocked
        self.assertTrue(by_id[5]["result"]["isError"])

        # Feedback applied & read_skill recorded acceptance
        st = load_stats()
        self.assertGreaterEqual(st["skills"]["mcp-test-skill"]["accepts"], 1.0)
        self.assertGreater(st["skills"]["mcp-test-skill"]["manual_boost"], 0.0)

        stats_data = json.loads(by_id[7]["result"]["content"][0]["text"])
        self.assertGreaterEqual(stats_data["skill_count"], 1)

    def test_content_length_framing(self) -> None:
        req = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}).encode("utf-8")
        framed = f"Content-Length: {len(req)}\r\n\r\n".encode("ascii") + req
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(REPO_ROOT / "scripts" / "route_hook.py"), "--mcp"],
            cwd=str(REPO_ROOT),
            env=self.make_subprocess_env(),
            input=framed,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        raw_out = proc.stdout
        self.assertTrue(raw_out.startswith(b"Content-Length:"))
        _, body = raw_out.split(b"\r\n\r\n", 1)
        parsed = json.loads(body.decode("utf-8"))
        self.assertEqual(parsed["id"], 99)
        self.assertEqual(parsed["result"], {})
