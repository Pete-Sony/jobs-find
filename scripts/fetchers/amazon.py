"""Amazon Jobs public search fetcher.

API: https://www.amazon.jobs/en/search.json?base_query=<q>&result_limit=<n>&sort=recent
Response shape:
    {"hits": int, "jobs": [
        {"id", "title", "job_path",
         "location", "normalized_location",
         "posted_date",        # e.g. "May  1, 2026" (human, US locale)
         "updated_time",       # e.g. "1 day"
         "description", "description_short",
         "basic_qualifications", "preferred_qualifications",
         ...}, ...]}

Source spec (sources/search_targets.yaml):
    - board: amazon
      company: Amazon
      query: software           # base_query (substring of title/description)
      result_limit: 100         # optional, default 100, max 100
      keywords: [...]           # optional post-filter on title
      locations: [...]          # optional post-filter on location
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from urllib.parse import quote_plus

if __package__ in (None, ""):
    import pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from _common import (FetchError, http_get_json, log_fetch_error,
                         strip_html, keep_posting)
    from posting import Posting
else:
    from ._common import (FetchError, http_get_json, log_fetch_error,
                          strip_html, keep_posting)
    from .posting import Posting

SOURCE = "amazon"
BASE = "https://www.amazon.jobs/en/search.json"


def _parse_posted_date(s: str) -> str:
    """Parse Amazon's 'May  1, 2026' style date into ISO 8601 UTC midnight.

    Returns '' on unparseable input. Amazon collapses double spaces for
    single-digit days, so we normalise whitespace before strptime.
    """
    if not s or not isinstance(s, str):
        return ""
    cleaned = " ".join(s.split())
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            dt = datetime.strptime(cleaned, fmt).replace(tzinfo=timezone.utc)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            continue
    return ""


def fetch(source: dict) -> list[Posting]:
    query = source.get("query") or source.get("slug") or "software"
    company = source.get("company") or "Amazon"
    limit = int(source.get("result_limit") or 100)

    url = (
        f"{BASE}?base_query={quote_plus(str(query))}"
        f"&result_limit={limit}&sort=recent"
    )
    try:
        payload = http_get_json(url)
    except FetchError as e:
        log_fetch_error(SOURCE, str(query), e.status, str(e))
        return []

    jobs = payload.get("jobs") or []
    out: list[Posting] = []
    for j in jobs:
        title = (j.get("title") or "").strip()
        loc = (j.get("normalized_location") or j.get("location") or "").strip()
        if not keep_posting(title, loc, source):
            continue
        path = (j.get("job_path") or "").strip()
        full_url = f"https://www.amazon.jobs{path}" if path.startswith("/") else path
        body_parts = [
            j.get("description") or "",
            j.get("basic_qualifications") or "",
            j.get("preferred_qualifications") or "",
        ]
        raw_text = strip_html("\n\n".join(p for p in body_parts if p))
        out.append(Posting(
            url=full_url,
            title=title,
            company=company,
            location=loc,
            posted_at=_parse_posted_date(j.get("posted_date") or ""),
            raw_text=raw_text,
            source=SOURCE,
        ))
    return out


def _cli(argv: list[str]) -> int:
    import json as _json
    if len(argv) < 2:
        print("usage: amazon.py <query> [keyword [keyword ...]]", file=sys.stderr)
        return 2
    src: dict = {"board": SOURCE, "company": "Amazon", "query": argv[1]}
    if len(argv) > 2:
        src["keywords"] = argv[2:]
    postings = fetch(src)
    print(_json.dumps([p.to_dict() for p in postings], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv))
