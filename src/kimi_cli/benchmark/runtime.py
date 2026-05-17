"""Process-wide benchmark queue (same asyncio loop as Shell / Soul)."""

from __future__ import annotations

import asyncio
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass

_benchmark_user_queue: asyncio.Queue[str] | None = None


def is_benchmark_mode() -> bool:
    return os.environ.get("KIMI_BENCHMARK_MODE", "").strip().lower() in {"1", "true", "yes"}


def is_benchmark_debug_env() -> bool:
    """Extra benchmark trace logs (orchestrator, hooks). Set ``KIMI_BENCHMARK_DEBUG=1``."""
    return os.environ.get("KIMI_BENCHMARK_DEBUG", "").strip().lower() in {"1", "true", "yes"}


def init_benchmark_runtime() -> asyncio.Queue[str]:
    """Create the user-text inject queue (call once per process when benchmark mode starts)."""
    global _benchmark_user_queue
    if _benchmark_user_queue is None:
        _benchmark_user_queue = asyncio.Queue()
    return _benchmark_user_queue


def get_benchmark_user_queue() -> asyncio.Queue[str] | None:
    return _benchmark_user_queue


def enqueue_user_text(text: str) -> None:
    """Schedule a line of user input (same shape as stdin submission)."""
    q = _benchmark_user_queue
    if q is None:
        raise RuntimeError("Benchmark queue not initialized")
    q.put_nowait(text)


def try_dequeue_user_text() -> str | None:
    """Non-blocking: return one queued line if present."""
    q = _benchmark_user_queue
    if q is None:
        return None
    try:
        return q.get_nowait()
    except asyncio.QueueEmpty:
        return None


def reset_benchmark_runtime() -> None:
    global _benchmark_user_queue
    _benchmark_user_queue = None
