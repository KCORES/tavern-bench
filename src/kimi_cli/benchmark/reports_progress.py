"""Rich progress + wall timers for ``write_benchmark_reports`` (TTY stderr only)."""

from __future__ import annotations

import contextlib
import os
import sys
import time
from typing import Any

from rich.console import Console
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
)

from kimi_cli.utils.logging import logger


def reports_progress_plain(*, cli_plain: bool = False) -> bool:
    """True when Rich UI must be disabled (plain ``[benchmark]`` lines only)."""
    if cli_plain:
        return True
    env = os.environ.get("KIMI_BENCHMARK_REPORTS_PLAIN", "").strip().lower()
    if env in ("1", "true", "yes"):
        return True
    if os.environ.get("NO_COLOR", "").strip():
        return True
    try:
        if not sys.stderr.isatty():
            return True
    except (AttributeError, OSError):
        return True
    return False


class BenchmarkReportsProgress:
    """Multi-task Rich progress for benchmark report generation."""

    def __init__(self, *, plain: bool = False) -> None:
        self._plain = reports_progress_plain(cli_plain=plain)
        self._progress: Progress | None = None
        self._cm: Any = None
        self._overall_id: Any = None
        self._subproc_id: Any = None
        self._checklist_summary_id: Any = None
        self._checklist_slot_ids: list[Any] = []
        self._checklist_total: int = 0
        self._checklist_done: int = 0
        self._t0 = time.perf_counter()
        self._phase_times: dict[str, float] = {}

    @property
    def active(self) -> bool:
        return self._progress is not None

    def __enter__(self) -> BenchmarkReportsProgress:
        if self._plain:
            return self
        console = Console(stderr=True)
        self._progress = Progress(
            SpinnerColumn(),
            TextColumn("{task.description}", justify="left"),
            BarColumn(bar_width=32),
            TaskProgressColumn(),
            TimeElapsedColumn(),
            console=console,
            expand=False,
        )
        self._cm = self._progress.__enter__()
        self._overall_id = self._progress.add_task(
            "[bold]reports[/bold] overall",
            total=4,
        )
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if self._progress is not None and self._cm is not None:
            try:
                self._progress.__exit__(exc_type, exc, tb)
            finally:
                self._progress = None
                self._cm = None
        total_s = time.perf_counter() - self._t0
        msg = f"[benchmark] reports: total wall time {total_s:.2f}s"
        if self._phase_times:
            parts = [f"{k}={v:.2f}s" for k, v in sorted(self._phase_times.items())]
            msg += " (" + ", ".join(parts) + ")"
        try:
            sys.stderr.write(msg + "\n")
            sys.stderr.flush()
        except OSError:
            pass
        logger.info(
            "benchmark reports timing: total_s={t} phases={p}",
            t=round(total_s, 3),
            p=self._phase_times,
        )
        return False

    def _record_phase(self, name: str, dt: float) -> None:
        self._phase_times[name] = self._phase_times.get(name, 0.0) + dt

    def advance_overall(self) -> None:
        if self._progress is None or self._overall_id is None:
            return
        self._progress.advance(self._overall_id)

    def validate_overall_step_done(self) -> None:
        """One overall step: validate bundle finished, reused, or skipped (aggregate)."""
        if self._progress is None:
            return
        self._progress.update(self._overall_id, description="[bold]reports[/bold] validate")
        self.advance_overall()

    def validate_subprocess_start(self, phase: str, argv_summary: str) -> None:
        if self._progress is None:
            return
        if self._subproc_id is not None:
            with contextlib.suppress(KeyError, ValueError):
                self._progress.remove_task(self._subproc_id)
            self._subproc_id = None
        desc = f"[cyan]validate:{phase}[/cyan] {argv_summary[:76]}"
        self._subproc_id = self._progress.add_task(desc, total=None)

    def validate_subprocess_end(self, phase: str, wall_s: float) -> None:
        self._record_phase(f"validate_{phase}", wall_s)
        if self._progress is None:
            return
        if self._subproc_id is not None:
            with contextlib.suppress(KeyError, ValueError):
                self._progress.remove_task(self._subproc_id)
            self._subproc_id = None

    def mark_api_efficiency_done(self, wall_s: float) -> None:
        self._record_phase("api_efficiency", wall_s)
        if self._progress is None:
            return
        self._progress.update(self._overall_id, description="[bold]reports[/bold] api_efficiency")
        self.advance_overall()

    def mark_git_diff_done(self, wall_s: float) -> None:
        self._record_phase("git_diff", wall_s)
        if self._progress is None:
            return
        self._progress.update(self._overall_id, description="[bold]reports[/bold] git diff")
        self.advance_overall()

    @staticmethod
    def _checklist_path_tail(path: str, *, max_len: int = 50) -> str:
        tail = path.replace("\\", "/")
        if len(tail) > max_len:
            return "…" + tail[-(max_len - 1) :]
        return tail

    def _checklist_remove_all_tasks(self) -> None:
        if self._progress is None:
            return
        for tid in self._checklist_slot_ids:
            with contextlib.suppress(KeyError, ValueError):
                self._progress.remove_task(tid)
        self._checklist_slot_ids = []
        if self._checklist_summary_id is not None:
            with contextlib.suppress(KeyError, ValueError):
                self._progress.remove_task(self._checklist_summary_id)
            self._checklist_summary_id = None

    def checklist_init(self, total_files: int, *, slots: int = 1) -> None:
        """One summary row (file fraction) plus ``slots`` lane rows (spinner while HTTP)."""
        if self._progress is None:
            return
        self._checklist_remove_all_tasks()
        n = max(1, total_files)
        k = max(1, min(int(slots), 32))
        self._checklist_total = n
        self._checklist_done = 0
        self._checklist_summary_id = self._progress.add_task(
            f"[magenta]checklist[/magenta] [0/{n}] files",
            total=n,
            completed=0,
        )
        self._checklist_slot_ids = []
        for i in range(k):
            tid = self._progress.add_task(
                f"[magenta]checklist[/magenta] #{i + 1} · idle",
                total=None,
            )
            self._checklist_slot_ids.append(tid)

    def _checklist_bump_summary(self) -> None:
        if self._progress is None or self._checklist_summary_id is None:
            return
        self._checklist_done = min(self._checklist_done + 1, self._checklist_total)
        self._progress.update(
            self._checklist_summary_id,
            completed=self._checklist_done,
            description=(
                f"[magenta]checklist[/magenta] "
                f"[{self._checklist_done}/{self._checklist_total}] files"
            ),
        )

    def checklist_slot_start(self, slot: int, idx: int, total: int, path: str) -> None:
        if self._progress is None or not self._checklist_slot_ids:
            return
        if slot < 0 or slot >= len(self._checklist_slot_ids):
            return
        tail = self._checklist_path_tail(path)
        self._progress.update(
            self._checklist_slot_ids[slot],
            description=f"[magenta]checklist[/magenta] #{slot + 1} [{idx}/{total}] ▶ {tail}",
        )

    def checklist_slot_end(
        self, slot: int, idx: int, total: int, path: str, *, ok: bool | None
    ) -> None:
        if self._progress is None or not self._checklist_slot_ids:
            return
        if slot < 0 or slot >= len(self._checklist_slot_ids):
            return
        mark = "ok" if ok is True else ("err" if ok is False else "skip")
        tail = self._checklist_path_tail(path)
        self._progress.update(
            self._checklist_slot_ids[slot],
            description=f"[magenta]checklist[/magenta] #{slot + 1} [{idx}/{total}] {mark} {tail}",
        )
        self._checklist_bump_summary()

    def checklist_file_skipped_no_http(self, idx: int, total: int, path: str) -> None:
        """Count file without HTTP lane (e.g. excerpt too large)."""
        if self._progress is None:
            return
        _ = (idx, total, path)
        self._checklist_bump_summary()

    def checklist_skip(self, reason: str) -> None:
        if self._progress is None:
            return
        self._checklist_remove_all_tasks()
        self._progress.update(
            self._overall_id,
            description=f"[bold]reports[/bold] checklist ({reason[:56]})",
        )

    def checklist_section_done(self, wall_s: float) -> None:
        self._record_phase("checklist", wall_s)
        if self._progress is not None:
            self._checklist_remove_all_tasks()
            self._progress.update(self._overall_id, description="[bold]reports[/bold] checklist")
        self.advance_overall()

    def write_artifacts_notice(self) -> None:
        if self._progress is None:
            return
        self._progress.update(
            self._overall_id,
            description="[bold]reports[/bold] write report.json/md",
        )


def maybe_benchmark_reports_progress(*, plain: bool = False) -> BenchmarkReportsProgress:
    """Return a context manager; plain path is no-op for Rich."""
    return BenchmarkReportsProgress(plain=plain)
