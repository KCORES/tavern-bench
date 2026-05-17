"""Driver verdict payload accepts plan + coding enums."""

from __future__ import annotations

from kimi_cli.benchmark.types import DriverVerdict, DriverVerdictPayload


def test_driver_verdict_plan_payload() -> None:
    p = DriverVerdictPayload.model_validate(
        {"verdict": "plan_ready", "confidence": 0.9, "reason": "outline covers tasks"}
    )
    assert p.verdict == DriverVerdict.PLAN_READY


def test_driver_verdict_continue_planning() -> None:
    p = DriverVerdictPayload.model_validate({"verdict": "continue_planning"})
    assert p.verdict == DriverVerdict.CONTINUE_PLANNING
