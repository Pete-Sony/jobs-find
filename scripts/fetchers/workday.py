"""Workday CXS public job board fetcher.

Workday tenants expose two public JSON endpoints (no auth):

  POST  /wday/cxs/<host>/<tenant>/jobs
        body: {"limit": int, "offset": int, "searchText": str, "appliedFacets": {}}
        -> {"total": int, "jobPostings": [{"title", "externalPath",
                                           "locationsText", "postedOn",
                                           "bulletFields": [reqId]}, ...]}

  GET   /wday/cxs/<host>/<tenant><externalPath>
        -> {"jobPostingInfo": {"title", "location", "startDate",
                                "postedOn", "jobDescription" (HTML), ...}}

The list endpoint is paginated; we fetch up to ``result_limit`` (default 100,
hard-cap 200 to bound runtime) postings per source. For each posting kept
after keyword/location filtering we issue one detail GET to recover the
description body and a real ``startDate`` (the listing only has a fuzzy
"Posted N Days Ago" string).

Source spec (sources/search_targets.yaml):
    - board: workday
      company: Adobe
      host: adobe                        # subdomain, e.g. <host>.<pod>.myworkdayjobs.com
      pod: wd5                           # workday pod
      tenant: external_experienced       # site path
      query: ""                          # optional searchText
      result_limit: 100                  # optional, default 100
      keywords: [...]                    # optional post-filter on title
      locations: [...]                   # optional post-filter on locationsText
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

if __package__ in (None, ""):
    import pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from _common import (FetchError, USER_AGENT, TIMEOUT_S, http_get_json,
                         log_fetch_error, strip_html, keep_posting,
                         passthrough_iso)
    from posting import Posting
else:
    from ._common import (FetchError, USER_AGENT, TIMEOUT_S, http_get_json,
                          log_fetch_error, strip_html, keep_posting,
                          passthrough_iso)
    from .posting import Posting

SOURCE = "workday"
PAGE_SIZE = 20  # Workday default; larger values are silently capped.
MAX_RESULTS = 200


def _post_json(url: str, body: dict) -> dict:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise FetchError(f"HTTP {e.code} for {url}", status=e.code) from e
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise FetchError(f"network error for {url}: {e!r}") from e
    except json.JSONDecodeError as e:
        raise FetchError(f"invalid JSON from {url}: {e}") from e


def _base(host: str, pod: str, tenant: str) -> str:
    return f"https://{host}.{pod}.myworkdayjobs.com/wday/cxs/{host}/{tenant}"


def _public_url(host: str, pod: str, tenant: str, external_path: str) -> str:
    # Workday public posting URL format (without /wday/cxs prefix).
    return f"https://{host}.{pod}.myworkdayjobs.com/{tenant}{external_path}"


def fetch(source: dict) -> list[Posting]:
    company = source.get("company") or "Workday Tenant"
    host = source.get("host")
    pod = source.get("pod")
    tenant = source.get("tenant")
    if not (host and pod and tenant):
        log_fetch_error(SOURCE, str(company), None,
                        "missing required host/pod/tenant in source spec")
        return []

    query = source.get("query") or ""
    limit = min(int(source.get("result_limit") or 100), MAX_RESULTS)
    base = _base(host, pod, tenant)
    list_url = f"{base}/jobs"

    listings: list[dict] = []
    offset = 0
    while offset < limit:
        page_size = min(PAGE_SIZE, limit - offset)
        body = {
            "limit": page_size,
            "offset": offset,
            "searchText": str(query),
            "appliedFacets": {},
        }
        try:
            payload = _post_json(list_url, body)
        except FetchError as e:
            log_fetch_error(SOURCE, f"{host}/{tenant}", e.status, str(e))
            break
        page = payload.get("jobPostings") or []
        if not page:
            break
        listings.extend(page)
        if len(page) < page_size:
            break
        offset += page_size

    out: list[Posting] = []
    for j in listings:
        title = (j.get("title") or "").strip()
        loc = (j.get("locationsText") or "").strip()
        if not keep_posting(title, loc, source):
            continue
        ext_path = (j.get("externalPath") or "").strip()
        if not ext_path:
            continue

        full_url = _public_url(host, pod, tenant, ext_path)
        posted_at = ""
        body_text = ""
        try:
            detail = http_get_json(f"{base}{ext_path}")
        except FetchError as e:
            # Don't fail the whole batch if one detail call hiccups.
            log_fetch_error(SOURCE, f"{host}/{tenant}{ext_path}",
                            e.status, str(e))
            detail = None
        if detail:
            info = detail.get("jobPostingInfo") or {}
            body_text = strip_html(info.get("jobDescription") or "")
            start = info.get("startDate") or ""
            if isinstance(start, str) and len(start) >= 10:
                # startDate is e.g. "2026-03-17" (date-only); pin to UTC midnight.
                try:
                    dt = datetime.strptime(start[:10], "%Y-%m-%d").replace(
                        tzinfo=timezone.utc)
                    posted_at = dt.strftime("%Y-%m-%dT%H:%M:%SZ")
                except ValueError:
                    posted_at = passthrough_iso(start)
            if not loc:
                loc = (info.get("location") or "").strip()
            if not title:
                title = (info.get("title") or "").strip()

        out.append(Posting(
            url=full_url,
            title=title,
            company=company,
            location=loc,
            posted_at=posted_at,
            raw_text=body_text,
            source=SOURCE,
        ))
    return out


def _cli(argv: list[str]) -> int:
    import json as _json
    if len(argv) < 4:
        print("usage: workday.py <host> <pod> <tenant> [query]", file=sys.stderr)
        return 2
    src: dict = {
        "board": SOURCE,
        "company": argv[1],
        "host": argv[1],
        "pod": argv[2],
        "tenant": argv[3],
    }
    if len(argv) > 4:
        src["query"] = argv[4]
    postings = fetch(src)
    print(_json.dumps([p.to_dict() for p in postings], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv))
