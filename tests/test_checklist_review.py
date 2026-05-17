"""Unit tests for benchmark checklist driver review helpers."""

from __future__ import annotations

from pathlib import Path

from kimi_cli.benchmark.checklist_review import (
    CHECKLIST_EXCERPT_CHAR_HARD_CAP,
    aggregate_checklist_results,
    apply_excerpt_char_cap,
    checklist_limits_from_env,
    collect_review_candidates,
    driver_base_url_for_log,
    extract_expected_checklist_ids,
    extract_scoring_checklist_ids,
    read_file_excerpt,
    run_checklist_driver_review_sync,
)


def test_extract_expected_checklist_ids_from_template() -> None:
    repo = Path(__file__).resolve().parents[1]
    md = (
        repo / "benchmark-project-template/hello-world-validate/DOCUMENTS/requirement-checklist.md"
    ).read_text(encoding="utf-8")
    ids = extract_expected_checklist_ids(md)
    assert ids == [f"HW-BF-{i:02d}" for i in range(1, 8)]


def test_extract_expected_checklist_ids_sillytavern_st_bb() -> None:
    repo = Path(__file__).resolve().parents[1]
    md = (
        repo
        / "benchmark-project-template/SillyTavern-1.17.0-validate/DOCUMENTS/requirement-checklist.md"
    ).read_text(encoding="utf-8")
    ids = extract_expected_checklist_ids(md)
    assert ids == [f"ST-BB-{i:02d}" for i in range(1, 88)]


def test_extract_scoring_checklist_ids_sillytavern_excludes_constraint_section() -> None:
    repo = Path(__file__).resolve().parents[1]
    md = (
        repo
        / "benchmark-project-template/SillyTavern-1.17.0-validate/DOCUMENTS/requirement-checklist.md"
    ).read_text(encoding="utf-8")
    scoring = extract_scoring_checklist_ids(md)
    assert scoring == [f"ST-BB-{i:02d}" for i in range(1, 87)]
    assert "ST-BB-87" not in scoring


def test_extract_scoring_matches_full_when_no_boundary_heading() -> None:
    repo = Path(__file__).resolve().parents[1]
    md = (
        repo / "benchmark-project-template/hello-world-validate/DOCUMENTS/requirement-checklist.md"
    ).read_text(encoding="utf-8")
    assert extract_scoring_checklist_ids(md) == extract_expected_checklist_ids(md)


def test_collect_review_candidates_filters_kimi_benchmark(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("x", encoding="utf-8")
    (tmp_path / ".kimi-benchmark").mkdir()
    (tmp_path / ".kimi-benchmark" / "x.json").write_text("{}", encoding="utf-8")
    diff_summary = {
        "status": "ok",
        "review_paths_raw": ["src/main.py", ".kimi-benchmark/x.json", "bad.bin"],
        "per_file": [],
    }
    got = collect_review_candidates(tmp_path, diff_summary)
    assert got == ["src/main.py"]


def test_collect_review_candidates_includes_js_mjs_excludes_markdown(tmp_path: Path) -> None:
    (tmp_path / "cli").mkdir(parents=True)
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "cli" / "app.mjs").write_text("// m", encoding="utf-8")
    (tmp_path / "src" / "main.js").write_text("// j", encoding="utf-8")
    (tmp_path / "README.md").write_text("d", encoding="utf-8")
    diff_summary = {
        "status": "ok",
        "review_paths_raw": ["cli/app.mjs", "src/main.js", "README.md"],
        "per_file": [],
    }
    got = collect_review_candidates(tmp_path, diff_summary)
    assert set(got) == {"cli/app.mjs", "src/main.js"}


def test_collect_review_candidates_includes_html_css_and_extensionless(tmp_path: Path) -> None:
    (tmp_path / "public").mkdir(parents=True)
    (tmp_path / "public" / "index.html").write_text("<p>x</p>\n", encoding="utf-8")
    (tmp_path / "style.css").write_text(".x{color:red}\n", encoding="utf-8")
    (tmp_path / "Makefile").write_text("all:\n\techo ok\n", encoding="utf-8")
    (tmp_path / "foo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    diff_summary = {
        "status": "ok",
        "review_paths_raw": ["public/index.html", "style.css", "Makefile", "foo.png"],
        "per_file": [],
    }
    got = collect_review_candidates(tmp_path, diff_summary)
    assert set(got) == {"public/index.html", "style.css", "Makefile"}


def test_collect_review_candidates_merges_paths_from_per_file_all(tmp_path: Path) -> None:
    (tmp_path / "only_in_per_file_all.html").write_text("x\n", encoding="utf-8")
    diff_summary: dict = {
        "status": "ok",
        "review_paths_raw": [],
        "per_file": [],
        "per_file_all": [
            {
                "path": "only_in_per_file_all.html",
                "added": 1,
                "removed": 0,
                "change_type": "untracked",
            }
        ],
    }
    assert collect_review_candidates(tmp_path, diff_summary) == ["only_in_per_file_all.html"]


def test_collect_review_candidates_excludes_markdown(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "src" / "bar.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "docs" / "foo.md").write_text("# t\n", encoding="utf-8")
    diff_summary = {
        "status": "ok",
        "review_paths_raw": ["docs/foo.md", "src/bar.py"],
        "per_file": [],
    }
    assert collect_review_candidates(tmp_path, diff_summary) == ["src/bar.py"]


def test_aggregate_checklist_results_merge_and_missing() -> None:
    expected = ["HW-BF-01", "HW-BF-02"]
    per_file = [
        {
            "path": "a.py",
            "status": "ok",
            "harness": {
                "path": "a.py",
                "items": [
                    {"id": "HW-BF-01", "satisfied": True, "evidence": "ok"},
                    {"id": "HW-BF-02", "satisfied": False, "evidence": "no"},
                ],
            },
        },
    ]
    agg = aggregate_checklist_results(expected_ids=expected, per_file=per_file)
    assert agg["satisfied_count"] == 1
    assert agg["false_count"] == 1
    assert agg["missing_review_ids"] == []


def test_aggregate_missing_id() -> None:
    expected = ["HW-BF-01", "HW-BF-02"]
    per_file = [
        {
            "path": "a.py",
            "status": "ok",
            "harness": {"path": "a.py", "items": [{"id": "HW-BF-01", "satisfied": True}]},
        },
    ]
    agg = aggregate_checklist_results(expected_ids=expected, per_file=per_file)
    assert "HW-BF-02" in agg["missing_review_ids"]


def test_read_file_excerpt_too_large(tmp_path: Path) -> None:
    p = tmp_path / "big.py"
    p.write_bytes(b"x" * 50)
    ex, skip = read_file_excerpt(tmp_path, "big.py", max_bytes=10)
    assert ex is None
    assert skip and "too_large" in skip


def test_run_checklist_driver_review_sync_skipped_without_driver() -> None:
    sb = Path(__file__).resolve().parent
    block, pct = run_checklist_driver_review_sync(
        sandbox=sb,
        diff_summary={"status": "ok", "review_paths_raw": [], "per_file": []},
        driver_cfg_present=False,
    )
    assert block["status"] == "skipped"
    assert pct is None


def test_checklist_limits_from_env_defaults() -> None:
    a, b, c = checklist_limits_from_env()
    assert a >= 1 and b >= 1 and c >= 1


def test_apply_excerpt_char_cap_short_unchanged() -> None:
    s = "hello"
    assert apply_excerpt_char_cap(s) == s


def test_driver_base_url_for_log() -> None:
    assert "openai.com" in driver_base_url_for_log("https://api.openai.com/v1")
    assert driver_base_url_for_log("") == "(empty)"


def test_apply_excerpt_char_cap_long_truncates() -> None:
    s = "a" * (CHECKLIST_EXCERPT_CHAR_HARD_CAP + 10)
    out = apply_excerpt_char_cap(s)
    assert "truncated for driver context" in out
    assert len(out) == CHECKLIST_EXCERPT_CHAR_HARD_CAP + len("\n…(truncated for driver context)")
