"""Tests for optional L1 semantic embedding cache, RRF fusion, and strict timeout/offline Fail-Open."""

from __future__ import annotations

import http.server
import json
import threading
import time

from skill_router.indexer import build_global_index
from skill_router.scorer import route_prompt
from tests.helpers import IsolatedRouterTestCase, write_skill


def _make_mock_embedding(text: str) -> list[float]:
    t = text.lower()
    if any(k in t for k in ("quantum", "qubit", "circuit", "量子", "纠缠")):
        return [1.0, 0.0, 0.0]
    if any(k in t for k in ("cooking", "recipe", "pasta")):
        return [0.0, 1.0, 0.0]
    return [0.0, 0.0, 1.0]


class _MockEmbedHandler(http.server.BaseHTTPRequestHandler):
    delay_sec = 0.0

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_POST(self) -> None:
        if self.delay_sec > 0:
            time.sleep(self.delay_sec)
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))

        if self.path == "/api/embed":
            inputs = body.get("input", [])
            vecs = [_make_mock_embedding(x) for x in inputs]
            out = {"embeddings": vecs}
        elif self.path == "/v1/embeddings":
            inputs = body.get("input", [])
            out = {
                "data": [
                    {"index": i, "embedding": _make_mock_embedding(x)}
                    for i, x in enumerate(inputs)
                ]
            }
        else:
            self.send_response(404)
            self.end_headers()
            return

        raw = json.dumps(out).encode("utf-8")
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass


class TestSemantic(IsolatedRouterTestCase):
    def setUp(self) -> None:
        super().setUp()
        sdir = self.fake_home / ".agents" / "skills"
        write_skill(sdir, "quantum-lab", "Design quantum qubit circuits and gate decomposition.")
        write_skill(sdir, "pasta-chef", "Italian cooking recipes for homemade pasta and sauces.")

    def _start_server(self, delay_sec: float = 0.0) -> tuple[http.server.HTTPServer, str]:
        handler = type("DynamicHandler", (_MockEmbedHandler,), {"delay_sec": delay_sec})
        srv = http.server.HTTPServer(("127.0.0.1", 0), handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        host, port = srv.server_address
        return srv, f"http://{host}:{port}"

    def test_ollama_semantic_boost_and_openai_provider(self) -> None:
        srv, base_url = self._start_server(delay_sec=0.0)
        try:
            # 1. Ollama provider
            (self.fake_data / "config.json").write_text(
                json.dumps(
                    {
                        "semantic": {
                            "enabled": True,
                            "provider": "ollama",
                            "base_url": base_url,
                            "model": "mock-embed",
                            "timeout_ms": 1000,
                            "index_timeout_ms": 3000,
                            "min_cosine": 0.45,
                            "max_bonus": 8.0,
                        }
                    }
                ),
                encoding="utf-8",
            )
            build_global_index(force=True, build_semantic=True)

            # Query uses Chinese semantic terms ('量子纠缠') with zero lexical overlap with English skill description
            res = route_prompt("帮我设计一个量子纠缠实验方案", use_dedup=False)
            names = [c["name"] for c in res["candidates"]]
            self.assertIn("quantum-lab", names)
            self.assertTrue(any(r.startswith("sem:") for r in res["candidates"][0]["reasons"]))

            # 2. OpenAI-compatible provider
            (self.fake_data / "config.json").write_text(
                json.dumps(
                    {
                        "semantic": {
                            "enabled": True,
                            "provider": "openai",
                            "base_url": base_url,
                            "model": "text-embedding-mock",
                            "timeout_ms": 1000,
                            "index_timeout_ms": 3000,
                            "min_cosine": 0.45,
                            "max_bonus": 8.0,
                        }
                    }
                ),
                encoding="utf-8",
            )
            build_global_index(force=True, build_semantic=True)
            res2 = route_prompt("帮我设计一个量子纠缠实验方案", use_dedup=False)
            self.assertIn("quantum-lab", [c["name"] for c in res2["candidates"]])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_semantic_timeout_and_offline_fail_open(self) -> None:
        srv, base_url = self._start_server(delay_sec=0.6)
        try:
            (self.fake_data / "config.json").write_text(
                json.dumps(
                    {
                        "semantic": {
                            "enabled": True,
                            "provider": "ollama",
                            "base_url": base_url,
                            "model": "mock-slow",
                            "timeout_ms": 120,
                            "index_timeout_ms": 3000,
                        }
                    }
                ),
                encoding="utf-8",
            )
            build_global_index(force=True)
            # Slow server -> must fail open cleanly and still return lexical BM25 match
            t0 = time.perf_counter()
            res = route_prompt("Design quantum qubit circuits and gate decomposition", use_dedup=False)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            self.assertIn("quantum-lab", [c["name"] for c in res["candidates"]])
            self.assertLess(elapsed_ms, 1500)
        finally:
            srv.shutdown()
            srv.server_close()

        # Offline dead port -> must fail open cleanly with zero crash
        (self.fake_data / "config.json").write_text(
            json.dumps(
                {
                    "semantic": {
                        "enabled": True,
                        "provider": "ollama",
                        "base_url": "http://127.0.0.1:1",
                        "model": "mock-dead",
                        "timeout_ms": 150,
                    }
                }
            ),
            encoding="utf-8",
        )
        res_offline = route_prompt("Design quantum qubit circuits and gate decomposition", use_dedup=False)
        self.assertIn("quantum-lab", [c["name"] for c in res_offline["candidates"]])
