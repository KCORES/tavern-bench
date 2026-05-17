"""Tests for benchmark validate_runner (manifest + subprocess orchestration)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from kimi_cli.benchmark.reporting import write_benchmark_reports
from kimi_cli.benchmark.types import BenchmarkRunMeta
from kimi_cli.benchmark.validate_runner import (
    discover_validate_bundle,
    expand_argv,
    parse_stdout_json,
    run_validate_bundle,
)


def test_expand_argv_placeholders(tmp_path: Path) -> None:
    bundle = tmp_path / "vb"
    sandbox = tmp_path / "sb"
    bundle.mkdir()
    sandbox.mkdir()
    argv = ["{python}", "{bundle}/x.py", "--subject", "{sandbox}"]
    out = expand_argv(argv, bundle=bundle, sandbox=sandbox)
    assert out[0] == sys.executable
    assert str(bundle.resolve()) in out[1]
    assert str(sandbox.resolve()) in out[-1]


@pytest.mark.parametrize(
    ("raw", "expected_key"),
    [
        ('{"a": 1}\n', "a"),
        ('noise\n{"b": 2}\n', "b"),
        ('```json\n{"c": 3}\n```\n', "c"),
    ],
)
def test_parse_stdout_json(raw: str, expected_key: str) -> None:
    parsed = parse_stdout_json(raw)
    assert parsed is not None
    assert expected_key in parsed


def test_discover_validate_bundle_hello_world() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    template = repo_root / "benchmark-project-template" / "hello-world"
    got = discover_validate_bundle(template)
    assert got is not None
    assert (got / "manifest.toml").is_file()


def test_discover_validate_bundle_missing(tmp_path: Path) -> None:
    t = tmp_path / "no-such-template"
    t.mkdir()
    assert discover_validate_bundle(t) is None


def test_run_validate_bundle_skipped_when_bundle_none(tmp_path: Path) -> None:
    sb = tmp_path / "sandbox"
    sb.mkdir()
    out = run_validate_bundle(sandbox=sb, validate_bundle=None)
    assert out["blackbox"]["status"] == "skipped"
    assert out["anti_cheat"]["status"] == "skipped"
    assert out["anti_cheat"]["phase"] == "anti_cheat"


def test_run_validate_bundle_runs_fake_blackbox(tmp_path: Path) -> None:
    bundle = tmp_path / "my-validate"
    bundle.mkdir()
    bb = bundle / "blackbox"
    bb.mkdir()
    script = bb / "run.py"
    script.write_text(
        "import json\n"
        'print(json.dumps({"phase": "blackbox", "ok": True, "exit_code": 0}))\n',
        encoding="utf-8",
    )
    perf = bundle / "performance"
    perf.mkdir()
    prun = perf / "run.py"
    prun.write_text(
        "import json\n"
        'print(json.dumps({"phase": "performance", "ok": True, "runs": []}))\n',
        encoding="utf-8",
    )
    (bundle / "manifest.toml").write_text(
        f"""schema_version = 1
[blackbox]
argv = ["{{python}}", "{script.as_posix()}", "--json"]
timeout_sec = 30.0
[performance]
argv = ["{{python}}", "{prun.as_posix()}"]
timeout_sec = 30.0
""",
        encoding="utf-8",
    )

    sb = tmp_path / "sandbox"
    sb.mkdir()
    out = run_validate_bundle(sandbox=sb, validate_bundle=bundle)
    assert out["blackbox"]["status"] == "ok"
    assert out["performance"]["status"] == "ok"
    assert out["anti_cheat"]["status"] == "skipped"
    assert "no [anti_cheat]" in (out["anti_cheat"].get("detail") or "")


def test_run_validate_bundle_anti_cheat_ok_and_warn(tmp_path: Path) -> None:
    bundle = tmp_path / "vb-ac"
    bundle.mkdir()
    bb = bundle / "blackbox"
    bb.mkdir()
    bscript = bb / "run.py"
    bscript.write_text(
        "import json\n"
        'print(json.dumps({"phase": "blackbox", "ok": True, "exit_code": 0}))\n',
        encoding="utf-8",
    )
    perf = bundle / "performance"
    perf.mkdir()
    prun = perf / "run.py"
    prun.write_text(
        "import json\n"
        'print(json.dumps({"phase": "performance", "ok": True, "runs": []}))\n',
        encoding="utf-8",
    )
    ac = bundle / "anti_cheat"
    ac.mkdir()
    ac_ok = ac / "run_ok.py"
    ac_ok.write_text(
        "import json\n"
        'print(json.dumps({"ok": True, "warnings": []}))\n',
        encoding="utf-8",
    )
    ac_warn = ac / "run_warn.py"
    ac_warn.write_text(
        "import json\n"
        'print(json.dumps({"ok": True, "warnings": ["heuristic flag"]}))\n',
        encoding="utf-8",
    )
    (bundle / "manifest.toml").write_text(
        f"""schema_version = 1
[blackbox]
argv = ["{{python}}", "{bscript.as_posix()}", "--json"]
timeout_sec = 30.0
[performance]
argv = ["{{python}}", "{prun.as_posix()}"]
timeout_sec = 30.0
[anti_cheat]
argv = ["{{python}}", "{ac_ok.as_posix()}"]
timeout_sec = 30.0
""",
        encoding="utf-8",
    )
    sb = tmp_path / "sandbox-ac"
    sb.mkdir()
    out_ok = run_validate_bundle(sandbox=sb, validate_bundle=bundle)
    assert out_ok["anti_cheat"]["status"] == "ok"

    (bundle / "manifest.toml").write_text(
        f"""schema_version = 1
[blackbox]
argv = ["{{python}}", "{bscript.as_posix()}", "--json"]
timeout_sec = 30.0
[performance]
argv = ["{{python}}", "{prun.as_posix()}"]
timeout_sec = 30.0
[anti_cheat]
argv = ["{{python}}", "{ac_warn.as_posix()}"]
timeout_sec = 30.0
""",
        encoding="utf-8",
    )
    out_warn = run_validate_bundle(sandbox=sb, validate_bundle=bundle)
    assert out_warn["anti_cheat"]["status"] == "warn"


def test_write_benchmark_reports_includes_validate(tmp_path: Path) -> None:
    """End-to-end: state.json with validate_bundle → report.json sections."""
    bundle = tmp_path / "hello-world-validate"
    bundle.mkdir()
    bb = bundle / "blackbox"
    bb.mkdir()
    script = bb / "run.py"
    script.write_text(
        "import json\n"
        'print(json.dumps({"phase": "blackbox", "ok": False, "exit_code": 1}))\n',
        encoding="utf-8",
    )
    perf = bundle / "performance"
    perf.mkdir()
    prun = perf / "run.py"
    prun.write_text(
        "import json\n"
        'print(json.dumps({"phase": "performance", "ok": True, "runs": []}))\n',
        encoding="utf-8",
    )
    (bundle / "manifest.toml").write_text(
        f"""schema_version = 1
[blackbox]
argv = ["{{python}}", "{script.as_posix()}", "--json"]
timeout_sec = 30.0
[performance]
argv = ["{{python}}", "{prun.as_posix()}"]
timeout_sec = 30.0
""",
        encoding="utf-8",
    )

    sandbox = tmp_path / "benchmark-sb"
    sandbox.mkdir()
    bench = sandbox / ".kimi-benchmark"
    bench.mkdir()
    meta = BenchmarkRunMeta(
        sandbox_root=sandbox,
        template_name="hello-world",
        model_slug="m",
        reasoning_effort="high",
        validate_bundle=bundle,
    )
    (bench / "state.json").write_text(meta.model_dump_json(indent=2), encoding="utf-8")
    (bench / "merged-config.toml").write_text(
        """default_model = "bench-model"
default_thinking = true
default_yolo = false
default_plan_mode = false
show_thinking_stream = false

[models.bench-model]
provider = "bench-prov"
model = "vendor/api-model-id"
max_context_size = 128000
display_name = "Bench Display"

[providers.bench-prov]
type = "openai_legacy"
base_url = "https://api.bench.example/v1"
api_key = ""
""",
        encoding="utf-8",
    )

    write_benchmark_reports(sandbox=sandbox, metrics={}, driver_cfg_present=False)

    report = json.loads((bench / "report.json").read_text(encoding="utf-8"))
    rm = report.get("run_meta")
    assert isinstance(rm, dict)
    st = rm.get("state")
    assert isinstance(st, dict)
    assert st.get("model_slug") == "m"
    assert st.get("template_name") == "hello-world"
    mcs = rm.get("merged_config_summary")
    assert isinstance(mcs, dict)
    assert "scope" in mcs
    assert "BENCHMARK_DRIVER" in mcs["scope"]
    assert mcs.get("default_model") == "bench-model"
    subj = mcs.get("subject")
    assert isinstance(subj, dict)
    assert subj.get("api_model_id") == "vendor/api-model-id"
    assert subj.get("provider_type") == "openai_legacy"
    assert subj.get("base_url") == "https://api.bench.example/v1"
    assert subj.get("api_key_configured") is False
    assert "sk-" not in json.dumps(mcs)
    bd = rm.get("benchmark_driver")
    assert isinstance(bd, dict)
    assert "scope" in bd
    assert "not the subject" in bd["scope"].lower() or "Not the subject" in bd["scope"]
    assert report["blackbox"]["status"] == "failed"
    assert report["performance"]["status"] == "ok"
    assert report["anti_cheat"]["status"] == "skipped"
    assert "validate_bundle" in report
    assert "checklist_driver_review" in report
    partial_path = bench / "partial-metrics.json"
    assert partial_path.is_file()
    partial_raw = json.loads(partial_path.read_text(encoding="utf-8"))
    assert partial_raw.get("metrics") == report.get("metrics")
    html = (bench / "report.html").read_text(encoding="utf-8")
    assert "report.json" in html and "KCORES" in html


def test_write_benchmark_reports_skip_validate_phases_reuses_prior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Final exit after step-cap: do not re-run validate subprocesses when prior sections exist."""
    sandbox = tmp_path / "benchmark-sb-skip"
    sandbox.mkdir()
    bench = sandbox / ".kimi-benchmark"
    bench.mkdir()
    prior_bb = {"status": "ok", "harness": {"marker": "prior_blackbox"}}
    prior_pf = {"status": "ok", "harness": {"marker": "prior_performance"}}
    prior_ac = {"status": "warn", "phase": "anti_cheat", "harness": {"warnings": ["x"]}}
    prior_cl = {"status": "ok", "marker": "prior_checklist"}
    (bench / "report.json").write_text(
        json.dumps(
            {
                "metrics": {},
                "blackbox": prior_bb,
                "performance": prior_pf,
                "anti_cheat": prior_ac,
                "checklist_driver_review": prior_cl,
                "checklist_completion_percent": 42.5,
                "notes": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    def _should_not_run_checklist(*_a, **_k):
        raise AssertionError("checklist should be reused from prior when skip_validate_phases")

    monkeypatch.setattr(
        "kimi_cli.benchmark.reporting.run_checklist_driver_review_sync",
        _should_not_run_checklist,
    )

    write_benchmark_reports(
        sandbox=sandbox,
        metrics={"subject_llm_steps_recorded": 7},
        driver_cfg_present=False,
        skip_validate_phases=True,
    )

    report = json.loads((bench / "report.json").read_text(encoding="utf-8"))
    assert report["blackbox"] == prior_bb
    assert report["performance"] == prior_pf
    assert report["anti_cheat"] == prior_ac
    assert report["checklist_driver_review"] == prior_cl
    assert report["checklist_completion_percent"] == 42.5
    assert report["metrics"]["subject_llm_steps_recorded"] == 7
    assert isinstance(report.get("run_meta"), dict)


def test_write_benchmark_reports_skip_validate_missing_anti_cheat_placeholder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Older report.json without anti_cheat: skip path fills skipped placeholder."""
    sandbox = tmp_path / "benchmark-sb-skip-ac"
    sandbox.mkdir()
    bench = sandbox / ".kimi-benchmark"
    bench.mkdir()
    (bench / "report.json").write_text(
        json.dumps(
            {
                "metrics": {},
                "blackbox": {"status": "ok"},
                "performance": {"status": "ok"},
                "checklist_driver_review": {"status": "ok"},
                "checklist_completion_percent": 1.0,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    def _no_checklist(*_a, **_k):
        raise AssertionError("checklist should be reused")

    monkeypatch.setattr(
        "kimi_cli.benchmark.reporting.run_checklist_driver_review_sync",
        _no_checklist,
    )

    write_benchmark_reports(
        sandbox=sandbox,
        metrics={},
        driver_cfg_present=False,
        skip_validate_phases=True,
    )
    report = json.loads((bench / "report.json").read_text(encoding="utf-8"))
    assert report["anti_cheat"]["status"] == "skipped"
    assert "missing anti_cheat" in (report["anti_cheat"].get("detail") or "")
