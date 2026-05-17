"""Load ``.env`` then ``.env.local`` from *start* upward (first hit wins per file order)."""

from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv


def load_benchmark_dotenv(start: Path) -> list[Path]:
    """Load dotenv files; return list of paths that were found (newest/chdir semantics: cwd chain).

    Order for each directory tried upward from ``start``: ``.env``, ``.env.local``.
    Later calls to ``load_dotenv`` override earlier keys (``override=True`` for ``.env.local``).
    """
    loaded: list[Path] = []
    here = start.resolve()
    roots = [here, *here.parents]
    for root in roots:
        env_path = root / ".env"
        if env_path.is_file():
            load_dotenv(env_path, override=False)
            loaded.append(env_path)
        local_path = root / ".env.local"
        if local_path.is_file():
            load_dotenv(local_path, override=True)
            loaded.append(local_path)
    return loaded
