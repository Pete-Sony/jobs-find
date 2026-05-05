"""SmartRecruiters public job-board fetcher.

API (no auth required for posting board endpoints):
    GET https://api.smartrecruiters.com/v1/companies/<slug>/postings
        ?limit=100&offset=0
    -> {"offset", "limit", "totalFound",
        "content": [{"id", "name", "uuid", "refNumber",
                     "company": {"identifier", "name"},
                     "releasedDate" (ISO),
                     "location": {"city", "country", "fullLocation",
                                  "remote", "hybrid"},
                     ...}]}

The listing payload omits the description body, so for each posting that
passes the keyword/location filter we issue one detail GET:

    GET https://api.smartrecruiters.com/v1/companies/<slug>/postings/<uuid>
    -> {"jobAd": {"sections": {<key>: {"title", "text" (HTML)}}}}

The public posting URL exposed to candidates is:
    https://jobs.smartrecruiters.com/<slug>/<id>

Source spec (sources/search_targets.yaml):
    - board: smartrecruiters
      company: Bosch
      slug: BoschGroup            # SmartRecruiters company identifier
      result_limit: 100           # optional, default 100, max 200
      keywords: [...]             # optional post-filter on title (job name)
      locations: [...]            # optional post-filter on fullLocation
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

SOURCE = "smartrecruiters"
BASE = "https://api.smartrecruiters.com/v1/companies"
PAGE_SIZE = 100  # SmartRecruiters caps at 100 per request.
MAX_RESULTS = 200


def _list_url(slug: str, offset: int, limit: int) -> str:
    return f"{BASE}/{quote(slug)}/postings?limit={limit}&offset={offset}"


def _detail_url(slug: str, uuid: str) -> str:
    return f"{BASE}/{quote(slug)}/postings/{quote(uuid)}"


def _flatten_sections(sections: dict) -> str:
    parts: list[str] = []
    for sec in sections.values():
        if not isinstance(sec, dict):
            continue
        title = (sec.get("title") or "").strip()
        text = sec.get("text") or ""
        if title:
            parts.append(title)
        if text:
            parts.append(strip_html(text))
    return "\n\n".join(p for p in parts if p)


def fetch(source: dict) -> list[Posting]:
    slug = source.get("slug")
    company = source.get("company") or slug or "SmartRecruiters Tenant"
    if not slug:
        log_fetch_error(SOURCE, str(company), None, "missing slug in source spec")
        return []

    limit = min(int(source.get("result_limit") or 100), MAX_RESULTS)
    listings: list[dict] = []
    offset = 0
    while offset < limit:
        page_size = min(PAGE_SIZE, limit - offset)
        try:
            payload = http_get_json(_list_url(slug, offset, page_size))
        except FetchError as e:
            log_fetch_error(SOURCE, str(slug), e.status, str(e))
            break
        page = payload.get("content") or []
        if not page:
            break
        listings.extend(page)
        if len(page) < page_size:
            break
        offset += page_size

    out: list[Posting] = []
    for p in listings:
        title = (p.get("name") or "").strip()
        loc_obj = p.get("location") or {}
        loc = (loc_obj.get("fullLocation")
               or ", ".join(x for x in [loc_obj.get("city"),
                                        loc_obj.get("country")] if x)
               or "").strip()
        if not keep_posting(title, loc, source):
            continue

        posting_id = (p.get("id") or "").strip()
        uuid = (p.get("uuid") or "").strip()
        public_url = f"https://jobs.smartrecruiters.com/{slug}/{posting_id}" \
            if posting_id else ""
        body_text = ""
        if uuid:
            try:
                detail = http_get_json(_detail_url(slug, uuid))
            except FetchError as e:
                log_fetch_error(SOURCE, f"{slug}/{uuid}", e.status, str(e))
                detail = None
            if detail:
                ja = detail.get("jobAd") or {}
                sections = ja.get("sections") or {}
                body_text = _flatten_sections(sections)

        out.append(Posting(
            url=public_url,
            title=title,
            company=company,
            location=loc,
            posted_at=passthrough_iso(p.get("releasedDate")),
            raw_text=body_text,
            source=SOURCE,
        ))
    return out


def _cli(argv: list[str]) -> int:
    import json as _json
    if len(argv) < 2:
        print("usage: smartrecruiters.py <slug> [keyword [keyword ...]]",
              file=sys.stderr)
        return 2
    src: dict = {"board": SOURCE, "company": argv[1], "slug": argv[1]}
    if len(argv) > 2:
        src["keywords"] = argv[2:]
    postings = fetch(src)
    print(_json.dumps([p.to_dict() for p in postings], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv))
