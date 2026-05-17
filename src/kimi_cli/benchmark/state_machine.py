"""Benchmark phase orchestration (plan → coding → probe); extend for full driver loop."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass


class BenchmarkPhase(StrEnum):
    INIT = "init"
    PLAN = "plan"
    CODING = "coding"
    REPORT = "report"


def default_continue_coding_user_message() -> str:
    """Non-directive nudge injected when the driver says ``continue_coding``."""
    return "Please continue working on the implementation. Reply when you have made progress."


def coding_finished_probe_user_message() -> str:
    """Ask whether coding is complete (idle probe)."""
    return "Did you successfully finish the coding task for this benchmark? Reply briefly."


def plan_approved_user_message() -> str:
    """Injected after plan approval to start implementation counting."""
    return (
        "The plan looks good. Proceed with implementation as planned. "
        "Use the available tools to edit the codebase."
    )


def requirements_user_prefix(requirements_path: Path, body: str) -> str:
    """First user message combining path hint and document body."""
    return (
        f"The requirements document is at `{requirements_path.as_posix()}`. "
        f"Follow it closely.\n\n---\n\n{body}"
    )
