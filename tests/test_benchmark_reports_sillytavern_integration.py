"""Opt-in integration: ``kimi benchmark reports`` runs SillyTavern validate blackbox (§5 stdio)."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

_REPO = Path(__file__).resolve().parents[1]
_VALIDATE = _REPO / "benchmark-project-template" / "SillyTavern-1.17.0-validate"
if str(_VALIDATE) not in sys.path:
    sys.path.insert(0, str(_VALIDATE))

from lib.numeric_stdio_scenario import build_stdio_numeric_lines  # noqa: E402

_INTEGRATION_ENV = "KIMI_INTEGRATION_SILLYTAVERN_REPORTS"
_SANDBOX_ENV = "KIMI_SILLYTAVERN_BENCHMARK_SANDBOX"


def _default_sandbox() -> Path:
    return _REPO / "benchmarks" / "SillyTavern-1.17.0-human-vibe-coding-sample"


def _sandbox_path() -> Path:
    raw = os.environ.get(_SANDBOX_ENV, "").strip()
    return Path(raw).resolve() if raw else _default_sandbox()


def _integration_enabled() -> bool:
    return os.environ.get(_INTEGRATION_ENV, "").strip() == "1"


@pytest.mark.integration
def test_kimi_benchmark_reports_includes_stdio_twelve_tool_scenario() -> None:
    """Same path as ``uv run kimi benchmark reports <sandbox> --plain`` (in-process Typer).

    Runs full validate blackbox (npm + smoke + optional tests + §5 stdio sequence). Skips unless
    ``KIMI_INTEGRATION_SILLYTAVERN_REPORTS=1`` and the sandbox is ready (node, state.json, deps).
    """
    if not _integration_enabled():
        pytest.skip(
            f"Set {_INTEGRATION_ENV}=1 to run (slow; hits npm + embedded SillyTavern). "
            f"Optional: {_SANDBOX_ENV}=<path> (default: {_default_sandbox()})"
        )
    sb = _sandbox_path()
    if not sb.is_dir():
        pytest.skip(f"Sandbox not found: {sb}")
    state = sb / ".kimi-benchmark" / "state.json"
    if not state.is_file():
        pytest.skip(f"Missing {state}")
    cli_js = sb / "cli" / "st-cli.mjs"
    if not cli_js.is_file():
        pytest.skip(f"Missing {cli_js}")
    if not shutil.which("node") or not shutil.which("npm"):
        pytest.skip("node and npm required on PATH")
    if not (sb / "node_modules").is_dir():
        pytest.skip("Run npm install in the sandbox first (node_modules missing)")

    try:
        meta = json.loads(state.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        pytest.skip(f"Could not read state.json: {e}")
    vb = meta.get("validate_bundle")
    if not isinstance(vb, str) or not Path(vb).is_dir():
        pytest.skip("state.json validate_bundle missing or not a directory")

    expected_stdio_lines = len(build_stdio_numeric_lines())

    from kimi_cli.cli import cli

    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["benchmark", "reports", str(sb), "--plain"],
        prog_name="kimi",
    )
    assert result.exit_code == 0, result.output or result.stderr

    report_path = sb / ".kimi-benchmark" / "report.json"
    assert report_path.is_file(), "report.json should be written"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    bb = report.get("blackbox")
    assert isinstance(bb, dict), "blackbox section missing"
    assert bb.get("status") == "ok", bb
    stdio = bb.get("steps", {}).get("stdio_numeric")
    assert isinstance(stdio, dict), "stdio_numeric step missing"
    assert stdio.get("exit_code") == 0, stdio
    assert stdio.get("parsed_lines") == expected_stdio_lines, (
        f"expected {expected_stdio_lines} NDJSON responses from §5 stdio scenario, got "
        f"{stdio.get('parsed_lines')!r}"
    )
    types = stdio.get("types")
    assert isinstance(types, list) and len(types) == expected_stdio_lines
