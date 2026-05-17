from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from kimi_cli.benchmark.metrics import (
    BenchmarkMetrics,
    get_benchmark_metrics,
    reset_benchmark_metrics,
)
from kimi_cli.benchmark.reporting import collect_git_worktree_diff, summarize_subject_api_efficiency
from kimi_cli.benchmark.status import format_benchmark_bottom_right_context_line


def test_summarize_subject_api_efficiency_basic() -> None:
    m = {
        "subject_llm_steps_recorded": 2,
        "subject_llm_wall_seconds_total": 3.0,
        "subject_input_other_tokens": 100,
        "subject_input_cache_read_tokens": 50,
        "subject_input_cache_creation_tokens": 0,
        "subject_output_tokens": 30,
        "subject_step_latencies_seconds": [1.0, 2.0],
    }
    s = summarize_subject_api_efficiency(m)
    assert s["subject_total_tokens"] == 180
    assert s["tokens_per_wall_second"] == 60.0
    assert s["tokens_per_recorded_step"] == 90.0
    assert s["cache_read_of_input_ratio"] == pytest.approx(50 / 150)
    assert s["step_latency_ms_min"] == 1000.0
    assert s["step_latency_ms_max"] == 2000.0
    assert s["step_latency_ms_avg"] == 1500.0
    assert s["step_latency_ms_p50"] == 1500.0


def test_summarize_empty_latencies() -> None:
    s = summarize_subject_api_efficiency({"subject_llm_steps_recorded": 0})
    assert s["step_latency_ms_p50"] is None
    assert s["tokens_per_recorded_step"] is None


def test_record_subject_llm_step_accumulates() -> None:
    bm = BenchmarkMetrics()

    class _U:
        input_other = 10
        input_cache_read = 2
        input_cache_creation = 0
        output = 5

    bm.record_subject_llm_step(0.5, _U())
    bm.record_subject_llm_step(1.5, None)
    snap = bm.snapshot()
    assert snap["subject_llm_steps_recorded"] == 2
    assert snap["subject_llm_wall_seconds_total"] == pytest.approx(2.0)
    assert snap["subject_input_other_tokens"] == 10
    assert snap["subject_output_tokens"] == 5
    assert len(snap["subject_step_latencies_seconds"]) == 2


def test_collect_git_worktree_diff_skips_without_git(tmp_path: Path) -> None:
    d = tmp_path / "no_git"
    d.mkdir()
    (d / "a.txt").write_text("x", encoding="utf-8")
    r = collect_git_worktree_diff(d)
    assert r["status"] == "skipped"
    assert r.get("per_file_all") == []
    assert r.get("changed_paths_all") == []


@pytest.mark.skipif(
    subprocess.run(["git", "--version"], capture_output=True).returncode != 0,
    reason="git not available",
)
def test_collect_git_worktree_diff_ok(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.st"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True, capture_output=True)
    (repo / "f.py").write_text("a = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "f.py"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    (repo / "f.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    r = collect_git_worktree_diff(repo)
    assert r["status"] == "ok"
    assert r["lines_added_tracked_diff"] >= 1
    assert r.get("worktree_clean") is False
    assert "note" in r
    # Single initial commit: no HEAD~1, so last_commit_vs_parent is None
    assert r.get("last_commit_vs_parent") is None


@pytest.mark.skipif(
    subprocess.run(["git", "--version"], capture_output=True).returncode != 0,
    reason="git not available",
)
def test_collect_git_worktree_diff_includes_untracked_in_per_file_all(tmp_path: Path) -> None:
    repo = tmp_path / "repo_u"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.st"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True, capture_output=True)
    (repo / "tracked.py").write_text("a = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.py"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    (repo / "tracked.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    (repo / "new_u.txt").write_text("L1\nL2\n", encoding="utf-8")
    r = collect_git_worktree_diff(repo)
    assert r["status"] == "ok"
    assert "new_u.txt" in (r.get("changed_paths_all") or [])
    assert "new_u.txt" in (r.get("review_paths_raw") or [])
    per = r.get("per_file") or []
    assert all(not (isinstance(p, dict) and p.get("path") == "new_u.txt") for p in per)
    pfa = r.get("per_file_all") or []
    by_p = {str(p["path"]): p for p in pfa if isinstance(p, dict) and p.get("path")}
    assert "new_u.txt" in by_p
    assert by_p["new_u.txt"].get("change_type") == "untracked"
    assert int(by_p["new_u.txt"].get("added", 0)) >= 2
    assert int(r.get("lines_added_all", 0)) >= int(r.get("lines_added_tracked_diff", 0))


@pytest.mark.skipif(
    subprocess.run(["git", "--version"], capture_output=True).returncode != 0,
    reason="git not available",
)
def test_collect_git_worktree_diff_clean_with_history(tmp_path: Path) -> None:
    repo = tmp_path / "repo2"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.st"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True, capture_output=True)
    (repo / "f.py").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "f.py"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "c1"], cwd=repo, check=True, capture_output=True)
    (repo / "f.py").write_text("v2\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-am", "c2"], cwd=repo, check=True, capture_output=True)
    r = collect_git_worktree_diff(repo)
    assert r["status"] == "ok"
    assert r.get("worktree_clean") is True
    assert r.get("last_commit_vs_parent") is not None
    assert r["last_commit_vs_parent"]["lines_added"] >= 1
    assert r.get("recent_commits")


def test_format_benchmark_bottom_right_context_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KIMI_BENCHMARK_MODE", "1")
    monkeypatch.setenv("KIMI_BENCHMARK_MAX_SUBJECT_STEPS", "50")
    reset_benchmark_metrics()
    try:
        m = get_benchmark_metrics()
        m.record_subject_http()
        m.record_subject_http()
        line = format_benchmark_bottom_right_context_line(
            model_display_name="my-model",
            context_usage=0.171,
            context_tokens=21900,
            max_context_tokens=128000,
        )
        assert line is not None
        assert line.startswith("my-model | 2/50 | context:")
        assert "21.9k/128k" in line
    finally:
        reset_benchmark_metrics()
        monkeypatch.delenv("KIMI_BENCHMARK_MODE", raising=False)
        monkeypatch.delenv("KIMI_BENCHMARK_MAX_SUBJECT_STEPS", raising=False)
