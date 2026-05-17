"""Subject step counter and tool-call metrics (benchmark)."""

from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

from kimi_cli.utils.logging import logger

# Cap per-run step latency samples to avoid unbounded memory on long runs.
_MAX_SUBJECT_STEP_LATENCIES = 2000


@dataclass
class BenchmarkMetrics:
    """Incremented by the counting chat-provider wrapper and tool runner hooks."""

    subject_http_steps: int = 0
    tool_calls_total: int = 0
    tool_name_counts: Counter[str] = field(default_factory=lambda: Counter[str]())
    subject_llm_steps_recorded: int = 0
    subject_llm_wall_seconds_total: float = 0.0
    subject_step_latencies_seconds: list[float] = field(default_factory=list)
    subject_input_other_tokens: int = 0
    subject_input_cache_read_tokens: int = 0
    subject_input_cache_creation_tokens: int = 0
    subject_output_tokens: int = 0
    _lock: Lock = field(default_factory=Lock)

    def record_subject_http(self) -> int:
        with self._lock:
            self.subject_http_steps += 1
            value = self.subject_http_steps
            snapshot = self._snapshot_unlocked()
        _persist_partial_metrics_snapshot(snapshot)
        return value

    def record_tool_call(self, name: str) -> None:
        with self._lock:
            self.tool_calls_total += 1
            self.tool_name_counts[name] += 1
            snapshot = self._snapshot_unlocked()
        _persist_partial_metrics_snapshot(snapshot)

    def record_subject_llm_step(self, elapsed_sec: float, usage: object | None) -> None:
        """One completed kosong step (after retries); aligns with ``result.usage`` when present."""
        with self._lock:
            self.subject_llm_steps_recorded += 1
            self.subject_llm_wall_seconds_total += max(0.0, float(elapsed_sec))
            if len(self.subject_step_latencies_seconds) < _MAX_SUBJECT_STEP_LATENCIES:
                self.subject_step_latencies_seconds.append(max(0.0, float(elapsed_sec)))
            if usage is not None:
                self.subject_input_other_tokens += int(getattr(usage, "input_other", 0) or 0)
                self.subject_input_cache_read_tokens += int(
                    getattr(usage, "input_cache_read", 0) or 0
                )
                self.subject_input_cache_creation_tokens += int(
                    getattr(usage, "input_cache_creation", 0) or 0
                )
                self.subject_output_tokens += int(getattr(usage, "output", 0) or 0)
            snapshot = self._snapshot_unlocked()
        _persist_partial_metrics_snapshot(snapshot)

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return self._snapshot_unlocked()

    def _snapshot_unlocked(self) -> dict[str, object]:
        return {
            "subject_http_steps": self.subject_http_steps,
            "tool_calls_total": self.tool_calls_total,
            "tool_name_counts": dict(self.tool_name_counts),
            "subject_llm_steps_recorded": self.subject_llm_steps_recorded,
            "subject_llm_wall_seconds_total": self.subject_llm_wall_seconds_total,
            "subject_step_latencies_seconds": list(self.subject_step_latencies_seconds),
            "subject_input_other_tokens": self.subject_input_other_tokens,
            "subject_input_cache_read_tokens": self.subject_input_cache_read_tokens,
            "subject_input_cache_creation_tokens": self.subject_input_cache_creation_tokens,
            "subject_output_tokens": self.subject_output_tokens,
        }


def _persist_partial_metrics_snapshot(metrics: dict[str, object]) -> None:
    raw_path = os.environ.get("KIMI_BENCHMARK_PARTIAL_METRICS_JSON")
    if not raw_path:
        return
    try:
        path = Path(raw_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f"{path.name}.tmp")
        payload = json.dumps({"metrics": metrics}, ensure_ascii=False, indent=2)
        tmp_path.write_text(payload, encoding="utf-8")
        tmp_path.replace(path)
    except OSError as e:
        logger.warning("benchmark: could not persist partial metrics: {e}", e=e)


_metrics_singleton: BenchmarkMetrics | None = None
_metrics_lock = Lock()


def get_benchmark_metrics() -> BenchmarkMetrics:
    global _metrics_singleton
    with _metrics_lock:
        if _metrics_singleton is None:
            _metrics_singleton = BenchmarkMetrics()
        return _metrics_singleton


def reset_benchmark_metrics() -> None:
    global _metrics_singleton
    with _metrics_lock:
        _metrics_singleton = None
    _persist_partial_metrics_snapshot(BenchmarkMetrics().snapshot())
