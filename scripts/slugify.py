#!/usr/bin/env python3
"""Slugify utility: lowercase, collapse non-alphanumerics to '-', strip edges.

CLI:
    slugify.py "<string>"

Library:
    from slugify import slugify
    slugify("Backend Engineer (US)")  # -> "backend-engineer-us"

Pure stdlib.
"""
from __future__ import annotations

import re
import sys


_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def slugify(s: str) -> str:
    """Return a lowercase, hyphen-collapsed, edge-stripped slug."""
    if s is None:
        return ""
    lowered = str(s).lower()
    collapsed = _NON_ALNUM.sub("-", lowered)
    return collapsed.strip("-")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: slugify.py <string>", file=sys.stderr)
        return 2
    print(slugify(argv[1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
