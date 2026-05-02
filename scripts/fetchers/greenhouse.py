"""Greenhouse public job-board fetcher.

API: https://boards-api.greenhouse.io/v1/boards/<slug>/jobs?content=true
Response shape:
    {"jobs": [
        {"id", "title", "absolute_url",
         "location": {"name"},
         "updated_at",
         "content"  # HTML
        }, ...
    ]}
"""

from __future__ import annotations

import sys
from urllib.parse import quote

# Support both `from scripts.fetchers import greenhouse` (package import) and
# direct `python scripts/fetchers/greenhouse.py <slug>` invocation.
if __package__ in (None, ""):
    # Standalone: add parent dir (scripts/fetchers) so `_common`/`posting` resolve.
    import pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from _common import (FetchError, http_get_json, log_fetch_error,
                         strip_html, keep_posting, passthrough_iso)
    from posting import Posting
else:
    from ._common import (FetchError, http_get_json, log_fetch_error,
                          strip_html, keep_posting, passthrough_iso)
    from .posting import Posting

SOURCE = "greenhouse"


def fetch(source: dict) -> list[Posting]:
    slug = source.get("slug") or source.get("company")
    company = source.get("company") or slug or ""
    if not slug:
        return []

    url = f"https://boards-api.greenhouse.io/v1/boards/{quote(str(slug))}/jobs?content=true"
    try:
        payload = http_get_json(url)
    except FetchError as e:
        log_fetch_error(SOURCE, str(slug), e.status, str(e))
        return []

    jobs = payload.get("jobs") or []
    out: list[Posting] = []
    for j in jobs:
        title = (j.get("title") or "").strip()
        loc = ((j.get("location") or {}).get("name") or "").strip()
        if not keep_posting(title, loc, source):
            continue
        raw_text = strip_html(j.get("content") or "")
        out.append(Posting(
            url=(j.get("absolute_url") or "").strip(),
            title=title,
            company=company,
            location=loc,
            posted_at=passthrough_iso(j.get("updated_at")),
            raw_text=raw_text,
            source=SOURCE,
        ))
    return out


def _cli(argv: list[str]) -> int:
    import json as _json
    if len(argv) < 2:
        print("usage: greenhouse.py <slug> [keyword [keyword ...]]", file=sys.stderr)
        return 2
    src: dict = {"board": SOURCE, "company": argv[1], "slug": argv[1]}
    if len(argv) > 2:
        src["keywords"] = argv[2:]
    postings = fetch(src)
    print(_json.dumps([p.to_dict() for p in postings], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv))
