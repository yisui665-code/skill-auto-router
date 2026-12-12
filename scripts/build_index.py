#!/usr/bin/env python3
"""Backward-compatible thin entry point for building/refreshing the global skill index."""

from __future__ import annotations

import pathlib
import sys

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
SRC_DIR = REPO_ROOT / "src"
if SRC_DIR.is_dir() and str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from skill_router.cli import main as cli_main  # noqa: E402
from skill_router.indexer import build_global_index  # noqa: E402, F401

if __name__ == "__main__":
    raise SystemExit(cli_main(["index", *sys.argv[1:]]))
