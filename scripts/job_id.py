#!/usr/bin/env python3
"""Stable job_id generator.

Format: ``{slug}-{6char-sha1}``

- ``slug`` = ``slugify(f"{company}-{role}")``
- 6-char hash = first 6 hex chars of sha1 over the canonical URL when
  provided, else over ``f"{company}|{role}"``.

CLI:
    job_id.py "<company>" "<role>" [--url <url>]

Library:
    from job_id import make_job_id
    make_job_id("Acme", "Backend Eng", url="https://example.com/x")

Pure stdlib.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys

# Allow ``import slugify`` whether invoked as a script or imported.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from slugify import slugify  # noqa: E402


def _canonicalize_url(url: str) -> str:
    """Best-effort canonicalization for hashing.

    Strips whitespace, removes a trailing slash, lowercases scheme+host.
    Intentionally light-touch so equivalent URLs hash identically without
    requiring a network call.
    """
    u = url.strip()
    # split scheme://host/rest
    if "://" in u:
        scheme, rest = u.split("://", 1)
        if "/" in rest:
            host, path = rest.split("/", 1)
            u = f"{scheme.lower()}://{host.lower()}/{path}"
        else:
            u = f"{scheme.lower()}://{rest.lower()}"
    if u.endswith("/"):
        u = u[:-1]
    return u


def make_job_id(company: str, role: str, url: str | None = None) -> str:
    """Return ``{slug}-{6char-sha1}`` for a posting."""
    slug = slugify(f"{company}-{role}")
    payload = _canonicalize_url(url) if url else f"{company}|{role}"
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:6]
    return f"{slug}-{digest}"


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="job_id.py")
    p.add_argument("company")
    p.add_argument("role")
    p.add_argument("--url", default=None)
    args = p.parse_args(argv[1:])
    print(make_job_id(args.company, args.role, args.url))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
