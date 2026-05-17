"""Tests for benchmark report Rich progress (no real validate subprocess)."""

from __future__ import annotations

import pytest
from rich.console import Console


def test_reports_progress_plain_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from kimi_cli.benchmark import reports_progress as rp

    monkeypatch.setenv("KIMI_BENCHMARK_REPORTS_PLAIN", "1")
    assert rp.reports_progress_plain(cli_plain=False) is True


def test_reports_progress_cli_plain(monkeypatch: pytest.MonkeyPatch) -> None:
    from kimi_cli.benchmark import reports_progress as rp

    monkeypatch.delenv("KIMI_BENCHMARK_REPORTS_PLAIN", raising=False)
    assert rp.reports_progress_plain(cli_plain=True) is True


def test_benchmark_reports_progress_exit_logs_total_plain(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from kimi_cli.benchmark.reports_progress import BenchmarkReportsProgress

    with BenchmarkReportsProgress(plain=True) as p:
        assert not p.active
    err = capsys.readouterr().err
    assert "[benchmark]" in err
    assert "total wall time" in err


def test_rich_progress_recorded_console(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rich path uses Progress; capture via patched Console(record=True)."""
    monkeypatch.setattr("sys.stderr.isatty", lambda: True)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("KIMI_BENCHMARK_REPORTS_PLAIN", raising=False)

    recorded = Console(record=True, width=88)

    def _fake_console(**_kwargs: object) -> Console:
        return recorded

    monkeypatch.setattr("kimi_cli.benchmark.reports_progress.Console", _fake_console)

    from kimi_cli.benchmark.reports_progress import BenchmarkReportsProgress

    with BenchmarkReportsProgress(plain=False) as rp:
        assert rp.active
        rp.validate_subprocess_start("blackbox", "python -c print(1)")
        rp.validate_subprocess_end("blackbox", 0.5)
        rp.validate_overall_step_done()
        rp.mark_api_efficiency_done(0.01)
        rp.mark_git_diff_done(0.02)
        rp.checklist_init(2, slots=3)
        rp.checklist_slot_start(0, 1, 2, "src/a.py")
        rp.checklist_slot_end(0, 1, 2, "src/a.py", ok=True)
        rp.checklist_slot_start(1, 2, 2, "src/b.py")
        rp.checklist_slot_end(1, 2, 2, "src/b.py", ok=False)
        rp.checklist_section_done(0.05)

    out = recorded.export_text()
    lower = out.lower()
    assert "reports" in lower
    assert "checklist" in lower
