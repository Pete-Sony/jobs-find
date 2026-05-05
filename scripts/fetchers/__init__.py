"""Discovery fetchers for static job boards.

Exports the `Posting` dataclass and a `fetch(source: dict) -> list[Posting]`
dispatcher that routes to the per-board module by `source["board"]`.

Each board module (greenhouse, lever, ashby) exposes its own `fetch(source)`
function and can be invoked standalone for debugging via:

    python scripts/fetchers/greenhouse.py <slug>
"""

from __future__ import annotations

# Use absolute imports that work whether this package is imported as
# `scripts.fetchers` (from a parent that has scripts/ on sys.path) or as
# `fetchers` (when scripts/ itself is on sys.path -- e.g. the standalone
# __main__ guard in each board module). Try relative first, fall back to
# bare name lookups.
try:
    from .posting import Posting
    from . import (greenhouse, lever, ashby, amazon, workday,
                   smartrecruiters, oracle_orc, workable)
except ImportError:  # pragma: no cover - exercised only in odd sys.path setups
    from posting import Posting  # type: ignore
    import greenhouse, lever, ashby, amazon, workday  # type: ignore
    import smartrecruiters, oracle_orc, workable  # type: ignore

_BOARDS = {
    "greenhouse": greenhouse.fetch,
    "lever": lever.fetch,
    "ashby": ashby.fetch,
    "amazon": amazon.fetch,
    "workday": workday.fetch,
    "smartrecruiters": smartrecruiters.fetch,
    "oracle_orc": oracle_orc.fetch,
    "workable": workable.fetch,
}


def fetch(source: dict) -> list[Posting]:
    """Dispatch to the correct board fetcher based on ``source['board']``."""
    board = source.get("board")
    if board not in _BOARDS:
        raise ValueError(f"unknown board: {board!r}")
    return _BOARDS[board](source)


__all__ = ["Posting", "fetch"]
