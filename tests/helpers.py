"""Shared isolated test harness using SKILL_ROUTER_HOME and SKILL_ROUTER_DATA_DIR."""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def write_skill(base_dir: pathlib.Path, name: str, description: str, body: str = "# Instructions\nFollow steps.\n") -> pathlib.Path:
    sdir = base_dir / name
    sdir.mkdir(parents=True, exist_ok=True)
    p = sdir / "SKILL.md"
    p.write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{body}",
        encoding="utf-8",
    )
    return p


class IsolatedRouterTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_root = pathlib.Path(self._tmp.name)
        self.fake_home = self.tmp_root / "home"
        self.fake_data = self.tmp_root / "data"
        self.fake_ws = self.tmp_root / "workspace"
        self.fake_home.mkdir(parents=True, exist_ok=True)
        self.fake_data.mkdir(parents=True, exist_ok=True)
        self.fake_ws.mkdir(parents=True, exist_ok=True)

        self._orig_env = {
            "SKILL_ROUTER_HOME": os.environ.get("SKILL_ROUTER_HOME"),
            "SKILL_ROUTER_DATA_DIR": os.environ.get("SKILL_ROUTER_DATA_DIR"),
        }
        os.environ["SKILL_ROUTER_HOME"] = str(self.fake_home)
        os.environ["SKILL_ROUTER_DATA_DIR"] = str(self.fake_data)

    def tearDown(self) -> None:
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def make_subprocess_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["SKILL_ROUTER_HOME"] = str(self.fake_home)
        env["SKILL_ROUTER_DATA_DIR"] = str(self.fake_data)
        return env
