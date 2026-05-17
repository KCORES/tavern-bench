"""Run template validate bundles (manifest.toml) after a benchmark sandbox run."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kimi_cli.benchmark.progress import emit_benchmark_progress, format_argv_one_line

if TYPE_CHECKING:
    from kimi_cli.benchmark.reports_progress import BenchmarkReportsProgress
from kimi_cli.benchmark.types import BenchmarkRunMeta
from kimi_cli.utils.logging import logger

_JSON_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE | re.MULTILINE)

_TAIL = 6000


def discover_validate_bundle(template_dir: Path) -> Path | None:
    """Return ``<parent>/<template.name>-validate`` if ``manifest.toml`` exists."""
    candidate = (template_dir.parent / f"{template_dir.name}-validate").resolve()
    if (candidate / "manifest.toml").is_file():
        return candidate
    return None


def resolve_requirement_checklist_path(sandbox: Path) -> Path | None:
    """Resolve ``requirement-checklist.md`` for driver checklist review.

    Prefer ``{validate_bundle}/DOCUMENTS/requirement-checklist.md`` when ``state.json`` records a
    validate bundle (rubric stays out of the subject copy). Fall back to
    ``{sandbox}/DOCUMENTS/requirement-checklist.md`` for older flows or templates without a bundle.
    """
    root = sandbox.resolve()
    state_path = root / ".kimi-benchmark" / "state.json"
    if state_path.is_file():
        try:
            meta = BenchmarkRunMeta.model_validate_json(state_path.read_text(encoding="utf-8"))
        except Exception:
            meta = None
        if meta is not None and meta.validate_bundle is not None:
            bundled = meta.validate_bundle.resolve() / "DOCUMENTS" / "requirement-checklist.md"
            if bundled.is_file():
                return bundled
    in_sandbox = root / "DOCUMENTS" / "requirement-checklist.md"
    if in_sandbox.is_file():
        return in_sandbox
    return None


def _tail(s: str | None, *, max_len: int = _TAIL) -> str:
    if not s:
        return ""
    t = s.strip()
    if len(t) <= max_len:
        return t
    return t[-max_len:]


def load_manifest(validate_bundle: Path) -> dict[str, Any]:
    raw = (validate_bundle / "manifest.toml").read_bytes()
    data = tomllib.loads(raw.decode("utf-8", errors="replace"))
    if not isinstance(data, dict):
        raise ValueError("manifest root must be a table")
    return data


def expand_argv(
    argv: list[str],
    *,
    bundle: Path,
    sandbox: Path,
) -> list[str]:
    b = str(bundle.resolve())
    s = str(sandbox.resolve())
    py = sys.executable
    out: list[str] = []
    for a in argv:
        out.append(a.replace("{bundle}", b).replace("{sandbox}", s).replace("{python}", py))
    return out


def parse_stdout_json(stdout: str) -> dict[str, Any] | None:
    """Best-effort: whole body, last non-empty line, or fenced JSON."""
    t = stdout.strip()
    if not t:
        return None
    for candidate in (t,):
        try:
            v = json.loads(candidate)
            if isinstance(v, dict):
                return v
        except json.JSONDecodeError:
            pass
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    for candidate in reversed(lines):
        try:
            v = json.loads(candidate)
            if isinstance(v, dict):
                return v
        except json.JSONDecodeError:
            continue
    unfenced = _JSON_FENCE.sub("", t).strip()
    if unfenced != t:
        try:
            v = json.loads(unfenced)
            if isinstance(v, dict):
                return v
        except json.JSONDecodeError:
            pass
    return None


def _emit_validate_phase_done(
    phase: str,
    result: dict[str, Any],
    *,
    reports_progress: BenchmarkReportsProgress | None = None,
) -> dict[str, Any]:
    det = result.get("detail")
    det_bit = ""
    if det is not None:
        ds = str(det).replace("\n", " ")
        det_bit = " detail=" + ds[:120] + ("…" if len(ds) > 120 else "")
    msg = (
        f"validate:{phase}: finished status={result.get('status')} "
        f"exit_code={result.get('exit_code')} duration_ms={result.get('duration_ms')}{det_bit}"
    )
    if reports_progress is not None and reports_progress.active:
        logger.info("benchmark {m}", m=msg)
    else:
        emit_benchmark_progress(msg)
    return result


def _finalize_validate_subprocess(
    phase: str,
    result: dict[str, Any],
    *,
    subproc_tracked: bool,
    reports_progress: BenchmarkReportsProgress | None,
) -> dict[str, Any]:
    if subproc_tracked and reports_progress is not None and reports_progress.active:
        dm = result.get("duration_ms")
        wall_s = float(dm) / 1000.0 if isinstance(dm, (int, float)) else 0.0
        reports_progress.validate_subprocess_end(phase, wall_s)
    return result


def _validate_bundle_progress_line(
    msg: str, reports_progress: BenchmarkReportsProgress | None
) -> None:
    if reports_progress is not None and reports_progress.active:
        logger.info("benchmark {m}", m=msg)
    else:
        emit_benchmark_progress(msg)


def run_manifest_phase(
    phase: str,
    manifest: dict[str, Any],
    *,
    sandbox: Path,
    bundle: Path,
    reports_progress: BenchmarkReportsProgress | None = None,
) -> dict[str, Any]:
    """Run one phase from manifest; always returns a JSON-serializable dict."""
    block = manifest.get(phase)
    if not isinstance(block, dict):
        return _emit_validate_phase_done(
            phase,
            {
                "phase": phase,
                "status": "error",
                "detail": f"missing [{phase}] table in manifest",
                "exit_code": None,
                "duration_ms": None,
                "harness": None,
                "stdout_tail": None,
                "stderr_tail": None,
            },
            reports_progress=reports_progress,
        )

    argv_raw = block.get("argv")
    if not isinstance(argv_raw, list) or not all(isinstance(x, str) for x in argv_raw):
        return _emit_validate_phase_done(
            phase,
            {
                "phase": phase,
                "status": "error",
                "detail": f"[{phase}].argv must be a list of strings",
                "exit_code": None,
                "duration_ms": None,
                "harness": None,
                "stdout_tail": None,
                "stderr_tail": None,
            },
            reports_progress=reports_progress,
        )

    timeout_sec = float(block.get("timeout_sec", 120.0))
    argv = expand_argv(argv_raw, bundle=bundle, sandbox=sandbox)
    subproc_tracked = False
    if reports_progress is not None and reports_progress.active:
        reports_progress.validate_subprocess_start(phase, format_argv_one_line(argv))
        subproc_tracked = True
    else:
        emit_benchmark_progress(
            f"validate:{phase}: subprocess running timeout_sec={timeout_sec} "
            f"cmd={format_argv_one_line(argv)}"
        )

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            argv,
            cwd=str(bundle),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1.0, timeout_sec),
            check=False,
            env=None,
        )
    except subprocess.TimeoutExpired as e:
        duration_ms = (time.perf_counter() - t0) * 1000.0
        out = e.stdout or ""
        err = e.stderr or ""
        return _finalize_validate_subprocess(
            phase,
            _emit_validate_phase_done(
                phase,
                {
                    "phase": phase,
                    "status": "error",
                    "detail": f"timeout after {timeout_sec}s",
                    "exit_code": None,
                    "duration_ms": round(duration_ms, 3),
                    "harness": None,
                    "stdout_tail": _tail(out),
                    "stderr_tail": _tail(err),
                },
                reports_progress=reports_progress,
            ),
            subproc_tracked=subproc_tracked,
            reports_progress=reports_progress,
        )
    except OSError as e:
        duration_ms = (time.perf_counter() - t0) * 1000.0
        return _finalize_validate_subprocess(
            phase,
            _emit_validate_phase_done(
                phase,
                {
                    "phase": phase,
                    "status": "error",
                    "detail": str(e),
                    "exit_code": None,
                    "duration_ms": round(duration_ms, 3),
                    "harness": None,
                    "stdout_tail": None,
                    "stderr_tail": None,
                },
                reports_progress=reports_progress,
            ),
            subproc_tracked=subproc_tracked,
            reports_progress=reports_progress,
        )

    duration_ms = (time.perf_counter() - t0) * 1000.0
    out = proc.stdout or ""
    err = proc.stderr or ""
    parsed = parse_stdout_json(out)

    base: dict[str, Any] = {
        "phase": phase,
        "exit_code": proc.returncode,
        "duration_ms": round(duration_ms, 3),
        "harness": parsed,
        "stdout_tail": _tail(out),
        "stderr_tail": _tail(err),
    }

    if parsed is None:
        base["status"] = "error"
        base["detail"] = "stdout did not contain a JSON object"
        return _finalize_validate_subprocess(
            phase,
            _emit_validate_phase_done(phase, base, reports_progress=reports_progress),
            subproc_tracked=subproc_tracked,
            reports_progress=reports_progress,
        )

    # Harness completed; distinguish subject failure (blackbox) from tooling crash.
    if phase == "blackbox":
        if proc.returncode in (2, 3):
            base["status"] = "error"
            base["detail"] = parsed.get("error") or f"exit_code={proc.returncode}"
        elif proc.returncode != 0 or not parsed.get("ok", False):
            base["status"] = "failed"
            base["detail"] = "blackbox checks did not pass"
        else:
            base["status"] = "ok"
        return _finalize_validate_subprocess(
            phase,
            _emit_validate_phase_done(phase, base, reports_progress=reports_progress),
            subproc_tracked=subproc_tracked,
            reports_progress=reports_progress,
        )

    if phase == "performance":
        if not parsed.get("ok", True):
            base["status"] = "error"
            base["detail"] = str(
                parsed.get("detail") or parsed.get("error") or "performance harness error"
            )
        else:
            base["status"] = "ok"
        return _finalize_validate_subprocess(
            phase,
            _emit_validate_phase_done(phase, base, reports_progress=reports_progress),
            subproc_tracked=subproc_tracked,
            reports_progress=reports_progress,
        )

    if phase == "anti_cheat":
        if proc.returncode != 0:
            base["status"] = "error"
            base["detail"] = f"exit_code={proc.returncode}"
        else:
            warns = parsed.get("warnings")
            has_warn = isinstance(warns, list) and any(
                isinstance(x, str) and x.strip() for x in warns
            )
            base["status"] = "warn" if has_warn else "ok"
            base["detail"] = None
        return _finalize_validate_subprocess(
            phase,
            _emit_validate_phase_done(phase, base, reports_progress=reports_progress),
            subproc_tracked=subproc_tracked,
            reports_progress=reports_progress,
        )

    base["status"] = "ok" if proc.returncode == 0 else "error"
    base["detail"] = None if proc.returncode == 0 else f"exit_code={proc.returncode}"
    return _finalize_validate_subprocess(
        phase,
        _emit_validate_phase_done(phase, base, reports_progress=reports_progress),
        subproc_tracked=subproc_tracked,
        reports_progress=reports_progress,
    )


def run_validate_bundle(
    *,
    sandbox: Path,
    validate_bundle: Path | None,
    reports_progress: BenchmarkReportsProgress | None = None,
) -> dict[str, Any]:
    """Run blackbox, performance, and optional anti_cheat from ``validate_bundle``; never raises."""

    def _finish_validate(out: dict[str, Any]) -> dict[str, Any]:
        if reports_progress is not None:
            reports_progress.validate_overall_step_done()
        return out

    def _skipped_anti(detail: str) -> dict[str, Any]:
        return {
            "phase": "anti_cheat",
            "status": "skipped",
            "detail": detail,
            "exit_code": None,
            "duration_ms": None,
            "harness": None,
            "stdout_tail": None,
            "stderr_tail": None,
        }

    if validate_bundle is None:
        _validate_bundle_progress_line(
            "validate: skipped — no validate_bundle (no *-validate sibling)",
            reports_progress,
        )
        skip: dict[str, Any] = {
            "status": "skipped",
            "detail": "validate_bundle not set (no sibling *-validate with manifest.toml)",
        }
        return _finish_validate(
            {
                "blackbox": skip.copy(),
                "performance": {**skip, "detail": skip["detail"]},
                "anti_cheat": _skipped_anti(skip["detail"]),
            }
        )

    bundle = validate_bundle.resolve()
    man_path = bundle / "manifest.toml"
    if not man_path.is_file():
        _validate_bundle_progress_line(
            f"validate: skipped — missing manifest.toml at {man_path}",
            reports_progress,
        )
        skip = {"status": "skipped", "detail": f"missing manifest: {man_path}"}
        return _finish_validate(
            {
                "blackbox": skip.copy(),
                "performance": skip.copy(),
                "anti_cheat": _skipped_anti(skip["detail"]),
            }
        )

    _validate_bundle_progress_line(f"validate: loading manifest from {man_path}", reports_progress)
    try:
        manifest = load_manifest(bundle)
    except Exception as e:
        logger.warning("validate manifest load failed: {e}", e=e)
        _validate_bundle_progress_line(
            f"validate: manifest load FAILED — {e!s}"[:240], reports_progress
        )
        err = {"status": "error", "detail": str(e), "harness": None}
        return _finish_validate(
            {"blackbox": err.copy(), "performance": err.copy(), "anti_cheat": err.copy()}
        )

    _validate_bundle_progress_line(
        "validate: manifest OK — running blackbox, performance, optional anti_cheat",
        reports_progress,
    )
    sb = sandbox.resolve()
    blackbox = run_manifest_phase(
        "blackbox", manifest, sandbox=sb, bundle=bundle, reports_progress=reports_progress
    )
    performance = run_manifest_phase(
        "performance", manifest, sandbox=sb, bundle=bundle, reports_progress=reports_progress
    )
    ac_block = manifest.get("anti_cheat")
    if isinstance(ac_block, dict) and isinstance(ac_block.get("argv"), list):
        anti_cheat = run_manifest_phase(
            "anti_cheat", manifest, sandbox=sb, bundle=bundle, reports_progress=reports_progress
        )
    else:
        anti_cheat = _skipped_anti("no [anti_cheat] in manifest")
    _validate_bundle_progress_line(
        f"validate: bundle complete blackbox_status={blackbox.get('status')} "
        f"performance_status={performance.get('status')} "
        f"anti_cheat_status={anti_cheat.get('status')}",
        reports_progress,
    )
    return _finish_validate(
        {"blackbox": blackbox, "performance": performance, "anti_cheat": anti_cheat}
    )
