"""Raised when the benchmark subject HTTP step budget is exhausted."""

from __future__ import annotations


class BenchmarkStepLimitExceeded(Exception):
    """Subject model must not start another HTTP completion (see counting wrapper)."""

    def __init__(self, max_steps: int) -> None:
        self.max_steps = max_steps
        super().__init__(f"Benchmark subject step limit reached ({max_steps} HTTP calls)")
