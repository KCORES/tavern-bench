from __future__ import annotations

import json

from kimi_cli.benchmark.metrics import get_benchmark_metrics, reset_benchmark_metrics


def test_partial_metrics_written_on_each_subject_update(tmp_path, monkeypatch) -> None:
    partial_path = tmp_path / "partial-metrics.json"
    monkeypatch.setenv("KIMI_BENCHMARK_PARTIAL_METRICS_JSON", str(partial_path))

    reset_benchmark_metrics()
    initial = json.loads(partial_path.read_text(encoding="utf-8"))
    assert initial["metrics"]["subject_http_steps"] == 0

    metrics = get_benchmark_metrics()
    metrics.record_subject_http()
    after_http = json.loads(partial_path.read_text(encoding="utf-8"))
    assert after_http["metrics"]["subject_http_steps"] == 1
    assert after_http["metrics"]["subject_llm_steps_recorded"] == 0

    metrics.record_tool_call("Shell")
    after_tool = json.loads(partial_path.read_text(encoding="utf-8"))
    assert after_tool["metrics"]["tool_calls_total"] == 1
    assert after_tool["metrics"]["tool_name_counts"] == {"Shell": 1}

    metrics.record_subject_llm_step(1.5, usage=None)
    after_llm = json.loads(partial_path.read_text(encoding="utf-8"))
    assert after_llm["metrics"]["subject_llm_steps_recorded"] == 1
    assert after_llm["metrics"]["subject_llm_wall_seconds_total"] == 1.5
    assert after_llm["metrics"]["subject_step_latencies_seconds"] == [1.5]
