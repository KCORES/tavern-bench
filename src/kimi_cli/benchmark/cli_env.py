"""Apply benchmark-related CLI overrides to ``os.environ`` (same keys as harness / resume)."""

from __future__ import annotations

import os
from pathlib import Path

from kimi_cli.benchmark.runtime import init_benchmark_runtime, is_benchmark_mode


def apply_benchmark_cli_flags_to_environ(
    *,
    enable_benchmark: bool,
    max_subject_steps: int | None,
    context_jsonl: Path | None,
) -> None:
    """Set ``KIMI_BENCHMARK_*`` when flags are passed (CLI wins over prior env for these keys)."""
    if enable_benchmark:
        os.environ["KIMI_BENCHMARK_MODE"] = "1"
    if max_subject_steps is not None:
        os.environ["KIMI_BENCHMARK_MAX_SUBJECT_STEPS"] = str(max_subject_steps)
    if context_jsonl is not None:
        os.environ["KIMI_BENCHMARK_CONTEXT_JSONL"] = str(context_jsonl.expanduser().resolve())


def init_benchmark_queue_if_enabled() -> None:
    """Create the inject queue when benchmark mode is on (matches ``kimi benchmark run`` setup)."""
    if is_benchmark_mode():
        init_benchmark_runtime()
