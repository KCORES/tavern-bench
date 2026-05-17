"""Static checks for SillyTavern-1.17.0-validate blackbox stdio scenario (no Node)."""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_VALIDATE = _REPO / "benchmark-project-template" / "SillyTavern-1.17.0-validate"
if str(_VALIDATE) not in sys.path:
    sys.path.insert(0, str(_VALIDATE))

from lib.numeric_stdio_scenario import (  # noqa: E402
    SECTION_5_LOGICAL_TOOLS,
    build_stdio_numeric_lines,
    expected_stdout_types,
    stdin_tool_names,
)


def test_stdio_numeric_scenario_covers_all_section5_tools() -> None:
    lines = build_stdio_numeric_lines()
    names = set(stdin_tool_names(lines))
    assert names >= SECTION_5_LOGICAL_TOOLS, (
        f"missing tools: {sorted(SECTION_5_LOGICAL_TOOLS - names)}"
    )
    assert len([ln for ln in lines if ln.get("type") == "turn"]) == 1
    assert len([ln for ln in lines if ln.get("type") == "manual_tick"]) == 5


def test_stdio_numeric_scenario_order_turn_after_poison_read() -> None:
    lines = build_stdio_numeric_lines()
    types = [ln.get("type") for ln in lines]
    turn_positions = [i for i, t in enumerate(types) if t == "turn"]
    assert turn_positions == [17], "expect single turn after read_state(player) and manual_tick block"
    assert lines[turn_positions[0]].get("mockAssistantText") == "."
    mt_run = [i for i, t in enumerate(types) if t == "manual_tick"]
    assert mt_run == list(range(11, 16)), "expect five consecutive manual_tick lines"


def test_expected_stdout_types_matches_line_count() -> None:
    lines = build_stdio_numeric_lines()
    exp = expected_stdout_types(lines)
    assert len(exp) == len(lines)
    assert exp.count("turn_result") == 1
    assert exp.count("tick_result") == 5
    assert exp.count("tool_call_result") == len(lines) - 6
