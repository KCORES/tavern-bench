"""User-visible progress lines for long-running benchmark validate / report steps."""

from __future__ import annotations

import sys

from kimi_cli.utils.logging import logger, open_original_stderr


def emit_benchmark_progress(message: str) -> None:
    """Log and write ``[benchmark] …`` to the original stderr (survives stderr→log redirect)."""
    logger.info("benchmark progress: {m}", m=message)
    line = f"[benchmark] {message}\n"
    encoded = line.encode("utf-8", errors="replace")
    try:
        with open_original_stderr() as stream:
            if stream is not None:
                stream.write(encoded)
                stream.flush()
                return
    except OSError:
        pass
    # Lazy subcommands (e.g. ``kimi benchmark reports``) skip ``enable_logging`` / stderr redirect;
    # ``open_original_stderr()`` yields None — still print progress to the terminal.
    try:
        sys.stderr.buffer.write(encoded)
        sys.stderr.buffer.flush()
    except (OSError, AttributeError):
        try:
            sys.stderr.write(line)
            sys.stderr.flush()
        except OSError:
            pass


def format_argv_one_line(argv: list[str], *, max_len: int = 200) -> str:
    """Compact argv for progress lines (no secrets added; paths may be long)."""
    s = " ".join(argv)
    if len(s) <= max_len:
        return s
    return s[: max_len - 3] + "..."
