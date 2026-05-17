"""``kimi benchmark`` — sandbox template runs with merged config and benchmark hooks."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from kimi_cli.benchmark.checklist_review import (
    measure_checklist_driver_prompt_sizes,
    run_checklist_driver_review_sync,
)
from kimi_cli.benchmark.config_merge import (
    align_loop_control_with_benchmark_subject_steps,
    apply_benchmark_subject_from_env,
    benchmark_run_model_slug,
    benchmark_run_project_name,
    benchmark_run_reasoning_effort,
    benchmark_run_thinking_mode,
    load_driver_config_from_env,
    max_subject_steps_from_env,
)
from kimi_cli.benchmark.dotenv_loader import load_benchmark_dotenv
from kimi_cli.benchmark.progress import emit_benchmark_progress
from kimi_cli.benchmark.reporting import (
    collect_git_worktree_diff,
    load_prior_benchmark_metrics,
    merge_checklist_review_into_report_files,
    write_benchmark_reports,
)
from kimi_cli.benchmark.runtime import init_benchmark_runtime, reset_benchmark_runtime
from kimi_cli.benchmark.sandbox import prepare_sandbox
from kimi_cli.benchmark.types import BenchmarkRunMeta
from kimi_cli.benchmark.validate_runner import discover_validate_bundle
from kimi_cli.config import load_config, save_config
from kimi_cli.utils.logging import logger

cli = typer.Typer(help="Run Kimi CLI in a benchmark sandbox.", no_args_is_help=True)


@cli.callback(invoke_without_command=False)
def _benchmark_root() -> None:  # pyright: ignore[reportUnusedFunction]
    """Benchmark harness (use ``run`` subcommand)."""


@cli.command("run")
def benchmark_run(
    template: Annotated[
        Path,
        typer.Option(
            "--template",
            "-t",
            exists=True,
            file_okay=False,
            dir_okay=True,
            help="Template directory to copy (e.g. benchmark-project-template/SillyTavern-1.17.0).",
        ),
    ],
    requirements: Annotated[
        Path,
        typer.Option(
            "--requirements",
            "-r",
            exists=True,
            dir_okay=False,
            file_okay=True,
            help="Requirements document to inject as the first user message.",
        ),
    ],
    project_name: Annotated[
        str | None,
        typer.Option(
            "--project-name",
            "-p",
            help="Sandbox ``-p``. Default: env BENCHMARK_RUN_PROJECT_NAME, else bench.",
        ),
    ] = None,
    model_slug: Annotated[
        str | None,
        typer.Option(
            "--model-slug",
            "-m",
            help=(
                "Sandbox ``-m``. Default: env BENCHMARK_SUBJECT_MODEL, "
                "else BENCHMARK_RUN_MODEL_SLUG, else gpt-4.1."
            ),
        ),
    ] = None,
    reasoning_effort: Annotated[
        str | None,
        typer.Option(
            "--reasoning-effort",
            "-e",
            help="Sandbox ``-e``. Default: env BENCHMARK_RUN_REASONING_EFFORT, else high.",
        ),
    ] = None,
    thinking_mode: Annotated[
        str | None,
        typer.Option(
            "--thinking-mode",
            help=(
                "Subject thinking wire-up: ``openai`` (default), ``deepseek``, or ``glm``. "
                "Matches env BENCHMARK_THINKING_MODE; ``deepseek`` adds "
                "``extra_body.thinking`` with reasoning_effort, ``glm`` sends only "
                "``extra_body.thinking``."
            ),
        ),
    ] = None,
    dest_parent: Annotated[
        Path | None,
        typer.Option(
            "--dest-parent",
            "-d",
            file_okay=False,
            dir_okay=True,
            help="Directory in which to create the sandbox copy. Default: cwd.",
        ),
    ] = None,
    max_steps: Annotated[
        int | None,
        typer.Option(
            "--max-steps",
            help="Max subject HTTP steps (overrides env). Highest-priority override.",
        ),
    ] = None,
    config_file: Annotated[
        Path | None,
        typer.Option(
            "--config-file",
            exists=True,
            dir_okay=False,
            file_okay=True,
            help="Optional base Kimi config TOML before .env merge.",
        ),
    ] = None,
) -> None:
    """Copy template, merge config (CLI > .env > TOML), then exec Kimi in the sandbox."""
    dest_parent = (dest_parent or Path.cwd()).resolve()
    template = template.resolve()
    req_path = requirements.resolve()
    body = req_path.read_text(encoding="utf-8", errors="replace")

    # Load .env before ``prepare_sandbox`` so ``-p/-m/-e`` defaults match BENCHMARK_*.
    # ``.env.example`` is never auto-loaded by dotenv.
    load_benchmark_dotenv(Path.cwd().resolve())
    load_benchmark_dotenv(dest_parent)
    project_name = benchmark_run_project_name(project_name)
    model_slug = benchmark_run_model_slug(model_slug)
    reasoning_effort = benchmark_run_reasoning_effort(reasoning_effort)
    thinking_mode_resolved = benchmark_run_thinking_mode(thinking_mode)

    sandbox = prepare_sandbox(
        template_dir=template,
        dest_parent=dest_parent,
        project_name=project_name,
        model_slug=model_slug,
        reasoning_effort=reasoning_effort,
    )
    os.chdir(sandbox)
    load_benchmark_dotenv(Path.cwd())

    # First prompt should point at the sandbox copy when ``-r`` lives under the template tree.
    req_prompt_path = req_path
    try:
        req_resolved = req_path.resolve()
        template_resolved = template.resolve()
        sandbox_resolved = sandbox.resolve()
        rel = req_resolved.relative_to(template_resolved)
        cand = (sandbox_resolved / rel).resolve()
        if cand.is_file():
            req_prompt_path = cand
    except (ValueError, OSError):
        pass

    cfg = load_config(config_file)
    apply_benchmark_subject_from_env(cfg)
    steps = max_subject_steps_from_env(max_steps)
    align_loop_control_with_benchmark_subject_steps(cfg, steps)

    bench_dir = sandbox / ".kimi-benchmark"
    bench_dir.mkdir(parents=True, exist_ok=True)
    merged_path = bench_dir / "merged-config.toml"
    save_config(cfg, merged_path)

    # Inhibit default ~/.kimi/mcp.json: root ``kimi`` loads it whenever no --mcp-config-file is
    # passed, which breaks benchmark sandboxes if a global server (e.g. windows-camera) fails.
    mcp_empty_path = bench_dir / "mcp-empty.json"
    use_global_mcp = os.environ.get("KIMI_BENCHMARK_USE_GLOBAL_MCP", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    if not use_global_mcp:
        mcp_empty_path.write_text('{"mcpServers": {}}\n', encoding="utf-8")
    ctx_jsonl = bench_dir / "subject-context.jsonl"
    raw_request_jsonl = bench_dir / "subject-raw-requests.jsonl"
    raw_response_jsonl = bench_dir / "subject-raw-responses.jsonl"
    partial_metrics_json = bench_dir / "partial-metrics.json"
    os.environ["KIMI_BENCHMARK_MODE"] = "1"
    os.environ["KIMI_BENCHMARK_MAX_SUBJECT_STEPS"] = str(steps)
    os.environ["KIMI_BENCHMARK_CONTEXT_JSONL"] = str(ctx_jsonl)
    os.environ["KIMI_BENCHMARK_PARTIAL_METRICS_JSON"] = str(partial_metrics_json)
    os.environ["KIMI_BENCHMARK_RAW_REQUEST_JSONL"] = str(raw_request_jsonl)
    os.environ["KIMI_BENCHMARK_RAW_RESPONSE_JSONL"] = str(raw_response_jsonl)
    os.environ["BENCHMARK_RUN_REASONING_EFFORT"] = reasoning_effort
    os.environ["BENCHMARK_THINKING_MODE"] = thinking_mode_resolved

    driver_cfg = load_driver_config_from_env()
    validate_bundle = discover_validate_bundle(template)
    meta = BenchmarkRunMeta(
        sandbox_root=sandbox,
        template_name=template.name,
        model_slug=model_slug,
        reasoning_effort=reasoning_effort,
        thinking_mode=thinking_mode_resolved,
        requirements_path=req_prompt_path,
        max_subject_steps=steps,
        context_jsonl_path=ctx_jsonl,
        merged_config_path=merged_path,
        validate_bundle=validate_bundle,
        phase="plan",
    )
    (bench_dir / "state.json").write_text(meta.model_dump_json(indent=2), encoding="utf-8")

    from kimi_cli.benchmark.metrics import get_benchmark_metrics, reset_benchmark_metrics
    from kimi_cli.benchmark.state_machine import requirements_user_prefix

    reset_benchmark_metrics()
    init_benchmark_runtime()

    prompt_text = requirements_user_prefix(req_prompt_path, body)

    new_argv = [
        sys.argv[0],
        "--work-dir",
        str(sandbox),
        "--config-file",
        str(merged_path),
        "--yolo",
        "--plan",
        "--prompt",
        prompt_text,
    ]
    if not use_global_mcp:
        new_argv.extend(["--mcp-config-file", str(mcp_empty_path)])
    logger.info("Re-exec kimi in benchmark sandbox with argv: {a}", a=new_argv)
    sys.argv = new_argv
    from kimi_cli.__main__ import main as kimi_main

    raw_exit: int | str | None = None
    bench_phase_exc: BaseException | None = None
    try:
        raw_exit = kimi_main()
    except BaseException as exc:
        bench_phase_exc = exc
        logger.exception(
            "benchmark: subject phase raised {t}; still running reports so metrics are not lost",
            t=type(exc).__name__,
        )
    finally:
        if bench_phase_exc is None:
            exit_code = 0 if raw_exit is None else (raw_exit if isinstance(raw_exit, int) else 1)
        elif isinstance(bench_phase_exc, SystemExit):
            c = bench_phase_exc.code
            exit_code = 0 if c in (None, 0) else (c if isinstance(c, int) else 1)
        else:
            exit_code = 1

        metrics = get_benchmark_metrics().snapshot()
        state_path = bench_dir / "state.json"
        skip_validate_phases = False
        if state_path.is_file():
            try:
                end_meta = BenchmarkRunMeta.model_validate_json(
                    state_path.read_text(encoding="utf-8")
                )
                skip_validate_phases = end_meta.step_limit_validate_done
            except (OSError, ValidationError) as e:
                logger.warning("benchmark: could not read state.json for skip_validate: {e}", e=e)
        logger.info(
            "benchmark: subject phase finished code={code} skip_validate_phases={skip} "
            "subject_http_steps={http} llm_recorded_steps={lr} had_exception={hx}",
            code=exit_code,
            skip=skip_validate_phases,
            http=metrics.get("subject_http_steps"),
            lr=metrics.get("subject_llm_steps_recorded"),
            hx=bench_phase_exc is not None,
        )
        try:
            write_benchmark_reports(
                sandbox=sandbox,
                metrics=metrics,
                driver_cfg_present=driver_cfg is not None,
                skip_validate_phases=skip_validate_phases,
            )
        except BaseException:
            logger.exception(
                "benchmark: write_benchmark_reports failed after subject phase "
                "(sandbox={s})",
                s=sandbox,
            )
        reset_benchmark_runtime()

    if bench_phase_exc is not None:
        raise bench_phase_exc
    raise typer.Exit(exit_code)


@cli.command("reports")
def benchmark_reports(
    sandbox: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            dir_okay=True,
            help="Benchmark sandbox root (contains .kimi-benchmark/).",
        ),
    ],
    plain: Annotated[
        bool,
        typer.Option(
            "--plain",
            help="Disable Rich progress UI; keep [benchmark] lines only (same as "
            "KIMI_BENCHMARK_REPORTS_PLAIN=1).",
        ),
    ] = False,
    max_concurrency: Annotated[
        int | None,
        typer.Option(
            "--max-concurrency",
            help="Max concurrent checklist driver HTTP calls (1–32, clamped; default: env "
            "KIMI_BENCHMARK_REPORTS_MAX_CONCURRENCY or 1). Validate stays serial.",
        ),
    ] = None,
) -> None:
    """Re-run evaluation only: validate bundle, diff, checklist, and ``api_efficiency``.

    Does **not** start the subject Kimi agent. Re-runs blackbox/performance subprocesses from
    ``state.json``'s validate bundle (SillyTavern blackbox includes **§5** numeric ``stdio`` tool
    coverage via the validate bundle), refreshes ``diff_summary``, runs checklist driver review when
    ``BENCHMARK_DRIVER_API_KEY`` is set, and rewrites ``.kimi-benchmark/report.json`` and
    ``report.md``. Prior ``metrics`` are taken from the existing ``report.json`` when present so
    token/step stats match the original run.
    """
    root = sandbox.resolve()
    load_benchmark_dotenv(Path.cwd().resolve())
    load_benchmark_dotenv(root)
    emit_benchmark_progress(
        "reports: starting — validate (blackbox/performance) can take several minutes; "
        "then diff, checklist, write report"
    )
    driver_cfg = load_driver_config_from_env()
    metrics = load_prior_benchmark_metrics(root)
    write_benchmark_reports(
        sandbox=root,
        metrics=metrics,
        driver_cfg_present=driver_cfg is not None,
        skip_validate_phases=False,
        reports_plain=plain,
        reports_max_concurrency=max_concurrency,
    )
    typer.echo(f"Wrote {root / '.kimi-benchmark' / 'report.json'} and report.md")
    raise typer.Exit(0)


@cli.command("checklist-review")
def benchmark_checklist_review(
    sandbox: Annotated[
        Path,
        typer.Argument(
            exists=True,
            file_okay=False,
            dir_okay=True,
            help="Benchmark sandbox root (contains DOCUMENTS/ and .git).",
        ),
    ],
    measure_only: Annotated[
        bool,
        typer.Option(
            "--measure-only",
            help="Only print prompt-size stats (no driver HTTP).",
        ),
    ] = False,
    json_stdout: Annotated[
        bool,
        typer.Option("--json", help="Print JSON (measure block or driver review block) to stdout."),
    ] = False,
    json_out: Annotated[
        Path | None,
        typer.Option("--json-out", help="Write the same JSON payload to this file."),
    ] = None,
    no_write: Annotated[
        bool,
        typer.Option(
            "--no-write",
            help="Do not update .kimi-benchmark/report.json or report.md (stdout/--json only).",
        ),
    ] = False,
) -> None:
    """Re-run checklist driver review for an existing sandbox (uses git diff + DOCUMENTS/).

    On success, updates ``.kimi-benchmark/report.json`` and ``report.md`` (checklist section +
    ``diff_summary``) unless ``--no-write``.
    """
    root = sandbox.resolve()
    load_benchmark_dotenv(Path.cwd().resolve())
    load_benchmark_dotenv(root)

    if measure_only:
        payload = measure_checklist_driver_prompt_sizes(sandbox=root)
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        if json_out is not None:
            json_out.write_text(text, encoding="utf-8")
        if json_stdout or json_out is None:
            sys.stdout.write(text)
        raise typer.Exit(0)

    emit_benchmark_progress(
        "checklist-review: starting (driver HTTP per changed file when API key is set)"
    )

    driver_cfg = load_driver_config_from_env()
    if driver_cfg is None:
        logger.error("BENCHMARK_DRIVER_API_KEY not set; cannot run checklist driver review.")
        raise typer.Exit(2)

    diff_summary = collect_git_worktree_diff(root)
    logger.info(
        "benchmark checklist-review CLI: sandbox={s} diff_status={ds}",
        s=root,
        ds=diff_summary.get("status"),
    )

    block, pct = run_checklist_driver_review_sync(
        sandbox=root,
        diff_summary=diff_summary,
        driver_cfg_present=True,
    )
    out_obj: dict[str, object] = {
        "checklist_driver_review": block,
        "checklist_completion_percent": pct,
    }
    text = json.dumps(out_obj, ensure_ascii=False, indent=2) + "\n"
    if json_out is not None:
        json_out.write_text(text, encoding="utf-8")

    if json_stdout:
        sys.stdout.write(text)
    else:
        st = block.get("status")
        typer.echo(f"checklist_driver_review.status: {st}")
        if pct is not None:
            typer.echo(f"checklist_completion_percent: {pct}")
        detail = block.get("detail")
        if isinstance(detail, str) and detail.strip():
            typer.echo(f"detail: {detail.strip()[:500]}")
        for row in block.get("per_file") or []:
            if not isinstance(row, dict):
                continue
            p = row.get("path", "?")
            rs = row.get("status", "?")
            err = row.get("error")
            if rs == "ok":
                typer.echo(f"  ok   {p}")
            elif err:
                typer.echo(f"  {rs:4} {p} - {str(err)[:2000]}")
            else:
                typer.echo(f"  {rs:4} {p}")

    file_errors = [
        row
        for row in (block.get("per_file") or [])
        if isinstance(row, dict) and row.get("status") == "error"
    ]
    if block.get("status") != "ok" or file_errors:
        raise typer.Exit(1)
    if not no_write:
        merge_checklist_review_into_report_files(
            sandbox=root,
            checklist_block=block,
            checklist_pct=pct,
            diff_summary=diff_summary,
        )
        if not json_stdout:
            typer.echo(f"Updated {root / '.kimi-benchmark' / 'report.json'} and report.md")
    raise typer.Exit(0)
