"""Shared `Posting` dataclass consumed by `job-scout`."""

from __future__ import annotations

from dataclasses import dataclass, asdict


@dataclass
class Posting:
    url: str
    title: str
    company: str
    location: str
    posted_at: str  # ISO 8601 UTC, or '' if not exposed
    raw_text: str   # full JD body, plain text
    source: str     # 'greenhouse' | 'lever' | 'ashby'

    def to_dict(self) -> dict:
        return asdict(self)
