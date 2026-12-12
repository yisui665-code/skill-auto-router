"""skill-auto-router: Universal zero-dependency local Skill auto-router."""

from __future__ import annotations

__version__ = "2.0.0"

from .config import get_cache_dir, get_data_dir, load_config
from .indexer import build_global_index
from .scorer import route_prompt

__all__ = [
    "__version__",
    "get_data_dir",
    "get_cache_dir",
    "load_config",
    "build_global_index",
    "route_prompt",
]
