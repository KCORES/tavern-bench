"""Tests for checklist driver HTTP parallelism (mocked driver, no real API)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from pydantic import SecretStr

from kimi_cli.benchmark.checklist_review import (
    collect_review_candidates,
    resolve_reports_max_concurrency,
    run_checklist_driver_review_sync,
)
from kimi_cli.benchmark.types import (
    ChecklistFileReviewPayload,
    ChecklistItemResult,
    DriverLLMConfig,
)


def test_resolve_reports_max_concurrency_explicit_clamps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KIMI_BENCHMARK_REPORTS_MAX_CONCURRENCY", raising=False)
    assert resolve_reports_max_concurrency(0) == 1
    assert resolve_reports_max_concurrency(99) == 32


def test_resolve_reports_max_concurrency_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KIMI_BENCHMARK_REPORTS_MAX_CONCURRENCY", "5")
    assert resolve_reports_max_concurrency(None) == 5
    assert resolve_reports_max_concurrency(2) == 2


def test_checklist_parallel_faster_than_serial_wall_clock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("KIMI_BENCHMARK_REPORTS_MAX_CONCURRENCY", raising=False)

    sb = tmp_path / "sb"
    (sb / "DOCUMENTS").mkdir(parents=True)
    (sb / "DOCUMENTS" / "requirement-checklist.md").write_text(
        "# Req\n- **HW-BF-01** item\n",
        encoding="utf-8",
    )
    for i in range(6):
        (sb / f"a{i}.py").write_text(f"# file {i}\n", encoding="utf-8")

    diff_summary: dict = {
        "status": "ok",
        "review_paths_raw": [f"a{i}.py" for i in range(6)],
        "per_file": [],
    }
    expected_paths = collect_review_candidates(sb, diff_summary)
    assert len(expected_paths) == 6

    fake_cfg = DriverLLMConfig(
        provider_type="openai_legacy",
        base_url="https://example.invalid",
        api_key=SecretStr("test"),
        model="m",
    )
    monkeypatch.setattr(
        "kimi_cli.benchmark.checklist_review.load_driver_config_from_env",
        lambda: fake_cfg,
    )

    async def fake_driver(
        *,
        system: str,
        user: str,
        cfg: DriverLLMConfig,
    ) -> ChecklistFileReviewPayload:
        _ = (system, user, cfg)
        await asyncio.sleep(0.1)
        return ChecklistFileReviewPayload(
            path="x",
            items=[
                ChecklistItemResult(id="HW-BF-01", satisfied=True, evidence="ok"),
            ],
        )

    monkeypatch.setattr(
        "kimi_cli.benchmark.checklist_review.call_driver_checklist_file_review",
        fake_driver,
    )

    t0 = time.perf_counter()
    block, pct = run_checklist_driver_review_sync(
        sandbox=sb,
        diff_summary=diff_summary,
        driver_cfg_present=True,
        reports_max_concurrency=3,
    )
    elapsed = time.perf_counter() - t0

    assert block["status"] == "ok"
    assert pct is not None
    paths = [row["path"] for row in block["per_file"]]
    assert paths == expected_paths
    # Serial would be ~0.6s; 3-wide should finish well under that on normal CI.
    assert elapsed < 0.55
