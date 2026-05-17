from __future__ import annotations

from kimi_cli.benchmark.sandbox import benchmark_dir_time_suffix, sanitize_segment


def test_sanitize_segment() -> None:
    assert sanitize_segment("gpt-5.4-pro") == "gpt-5.4-pro"
    assert ".." not in sanitize_segment("a/b:c")
    assert sanitize_segment("   ") == "unknown"


def test_benchmark_dir_time_suffix_no_colon_or_space() -> None:
    s = benchmark_dir_time_suffix()
    assert ":" not in s
    assert " " not in s
    assert "T" in s
