"""Ashby public job-board fetcher.

API: https://api.ashbyhq.com/posting-api/job-board/<slug>?includeCompensation=true
Response shape:
    {"jobs": [
        {"id", "title", "locationName", "employmentType",
         "publishedDate", "jobUrl",
         "descriptionPlain"   # may be absent; fall back to descriptionHtml
        }, ...
    ]}
"""

from __future__ import annotations

import sys
from urllib.parse import quote

if __package__ in (None, ""):
    import pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from _common import (FetchError, http_get_json, log_fetch_error,
                         strip_html, keep_posting, passthrough_iso)
    from posting import Posting
else:
    from ._common import (FetchError, http_get_json, log_fetch_error,
                          strip_html, keep_posting, passthrough_iso)
    from .posting import Posting

SOURCE = "ashby"


def fetch(source: dict) -> list[Posting]:
    slug = source.get("slug") or source.get("company")
    company = source.get("company") or slug or ""
    if not slug:
        return []

    url = (
        f"https://api.ashbyhq.com/posting-api/job-board/{quote(str(slug))}"
        f"?includeCompensation=true"
    )
    try:
        payload = http_get_json(url)
    except FetchError as e:
        log_fetch_error(SOURCE, str(slug), e.status, str(e))
        return []

    jobs = payload.get("jobs") or []
    out: list[Posting] = []
    for j in jobs:
        title = (j.get("title") or "").strip()
        loc = (j.get("locationName") or "").strip()
        if not keep_posting(title, loc, source):
            continue

        body = j.get("descriptionPlain")
        if body:
            raw_text = body.strip()
        else:
            raw_text = strip_html(j.get("descriptionHtml") or "")

        out.append(Posting(
            url=(j.get("jobUrl") or j.get("applyUrl") or "").strip(),
            title=title,
            company=company,
            location=loc,
            posted_at=passthrough_iso(j.get("publishedDate")),
            raw_text=raw_text,
            source=SOURCE,
        ))
    return out


def _cli(argv: list[str]) -> int:
    import json as _json
    if len(argv) < 2:
        print("usage: ashby.py <slug> [keyword [keyword ...]]", file=sys.stderr)
        return 2
    src: dict = {"board": SOURCE, "company": argv[1], "slug": argv[1]}
    if len(argv) > 2:
        src["keywords"] = argv[2:]
    postings = fetch(src)
    print(_json.dumps([p.to_dict() for p in postings], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv))
