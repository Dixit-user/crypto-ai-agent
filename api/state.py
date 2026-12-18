"""Bridge between the background orchestrator and the API routes."""
from __future__ import annotations

from typing import Any

runtime: Any = None
cache: Any = None


def set_runtime(value: Any) -> None:
    global runtime
    runtime = value


def get_runtime() -> Any:
    return runtime


def set_cache(value: Any) -> None:
    global cache
    cache = value


def get_cache() -> Any:
    return cache
