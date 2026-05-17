"""Merging standalone checklist review into existing report files."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kimi_cli.benchmark.reporting import (
    build_report_run_meta,
    load_prior_benchmark_metrics,
    merge_checklist_review_into_report_files,
    render_benchmark_report_markdown,
)


def test_build_report_run_meta_subject_config_not_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Subject merged-config is separate from BENCHMARK_DRIVER_* summary."""
    monkeypatch.delenv("BENCHMARK_DRIVER_API_KEY", raising=False)
    bench = tmp_path / ".kimi-benchmark"
    bench.mkdir(parents=True)
    (bench / "merged-config.toml").write_text(
        """default_model = "subj"

[models.subj]
provider = "pv"
model = "subject-api-model"
max_context_size = 99999

[providers.pv]
type = "openai_legacy"
base_url = "https://subject.example/v1"
api_key = ""
""",
        encoding="utf-8",
    )
    rm = build_report_run_meta(tmp_path)
    mcs = rm["merged_config_summary"]
    assert isinstance(mcs, dict)
    assert mcs["subject"]["api_model_id"] == "subject-api-model"
    bd = rm["benchmark_driver"]
    assert isinstance(bd, dict)
    assert bd["configured"] is False
    assert bd.get("model") is None


def test_build_report_run_meta_benchmark_driver_when_api_key_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = tmp_path / ".kimi-benchmark"
    bench.mkdir(parents=True)
    monkeypatch.setenv("BENCHMARK_DRIVER_API_KEY", "sk-test-key")
    monkeypatch.setenv("BENCHMARK_DRIVER_MODEL", "driver-judge-model")
    monkeypatch.setenv("BENCHMARK_DRIVER_MAX_CONTEXT_SIZE", "64000")
    rm = build_report_run_meta(tmp_path)
    bd = rm["benchmark_driver"]
    assert bd["configured"] is True
    assert bd["model"] == "driver-judge-model"
    assert bd["max_context_size"] == 64000
    assert "sk-test" not in json.dumps(rm)


def test_merge_checklist_updates_json_and_md(tmp_path: Path) -> None:
    bench = tmp_path / ".kimi-benchmark"
    bench.mkdir(parents=True)
    prior = {
        "metrics": {"subject_llm_steps_recorded": 3},
        "api_efficiency": {"subject_total_tokens": 10},
        "diff_summary": {"status": "ok", "review_paths_raw": ["old.py"]},
        "driver_configured": True,
        "blackbox": {"x": 1},
        "performance": {"y": 2},
        "checklist_driver_review": {"status": "skipped"},
        "checklist_completion_percent": None,
        "notes": "n",
    }
    (bench / "report.json").write_text(json.dumps(prior), encoding="utf-8")
    (bench / "report.md").write_text("# old\n", encoding="utf-8")

    new_block = {"status": "ok", "per_file": [], "aggregate": {"percent": 100.0}}
    new_diff = {"status": "ok", "review_paths_raw": ["src/main.py"]}
    merge_checklist_review_into_report_files(
        sandbox=tmp_path,
        checklist_block=new_block,
        checklist_pct=100.0,
        diff_summary=new_diff,
    )

    data = json.loads((bench / "report.json").read_text(encoding="utf-8"))
    assert data["checklist_driver_review"] == new_block
    assert data["checklist_completion_percent"] == 100.0
    assert data["diff_summary"] == new_diff
    assert data["metrics"]["subject_llm_steps_recorded"] == 3
    assert data.get("anti_cheat") == {}
    assert "run_meta" in data and isinstance(data["run_meta"], dict)
    md = (bench / "report.md").read_text(encoding="utf-8")
    assert "## Run meta" in md
    assert "## Checklist driver review" in md
    assert "100.0" in md or "100" in md
    assert "## Anti-cheat" in md
    html = (bench / "report.html").read_text(encoding="utf-8")
    assert "report.json" in html and "fetch" in html


def test_render_benchmark_report_markdown_includes_anti_cheat_section() -> None:
    body = render_benchmark_report_markdown(
        {"metrics": {}, "anti_cheat": {"status": "skipped", "detail": "x"}}
    )
    assert "## Run meta" in body
    assert "## Anti-cheat" in body
    assert "anti_cheat" in body


def test_load_prior_benchmark_metrics_missing(tmp_path: Path) -> None:
    assert load_prior_benchmark_metrics(tmp_path) == {}


def test_load_prior_benchmark_metrics_roundtrip(tmp_path: Path) -> None:
    bench = tmp_path / ".kimi-benchmark"
    bench.mkdir(parents=True)
    (bench / "report.json").write_text(
        json.dumps({"metrics": {"subject_llm_steps_recorded": 7}}),
        encoding="utf-8",
    )
    assert load_prior_benchmark_metrics(tmp_path) == {"subject_llm_steps_recorded": 7}


def test_load_prior_benchmark_metrics_invalid_metrics(tmp_path: Path) -> None:
    bench = tmp_path / ".kimi-benchmark"
    bench.mkdir(parents=True)
    (bench / "report.json").write_text(json.dumps({"metrics": "not-a-dict"}), encoding="utf-8")
    assert load_prior_benchmark_metrics(tmp_path) == {}


def test_load_prior_benchmark_metrics_partial_file_fallback(tmp_path: Path) -> None:
    bench = tmp_path / ".kimi-benchmark"
    bench.mkdir(parents=True)
    (bench / "partial-metrics.json").write_text(
        json.dumps({"metrics": {"subject_http_steps": 42}}),
        encoding="utf-8",
    )
    assert load_prior_benchmark_metrics(tmp_path) == {"subject_http_steps": 42}


def test_load_prior_benchmark_metrics_report_wins_over_partial(tmp_path: Path) -> None:
    bench = tmp_path / ".kimi-benchmark"
    bench.mkdir(parents=True)
    (bench / "report.json").write_text(
        json.dumps({"metrics": {"subject_llm_steps_recorded": 1}}),
        encoding="utf-8",
    )
    (bench / "partial-metrics.json").write_text(
        json.dumps({"metrics": {"subject_llm_steps_recorded": 99}}),
        encoding="utf-8",
    )
    assert load_prior_benchmark_metrics(tmp_path) == {"subject_llm_steps_recorded": 1}
