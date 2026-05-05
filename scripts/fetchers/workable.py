"""Workable public job-board fetcher.

Workable's apply-portal exposes a quirky public POST endpoint:

  POST https://apply.workable.com/api/v3/accounts/<slug>/jobs
       body: {"query": ""}        # body MUST be exactly {"query": <str>}.
                                  # Adding "limit"/"offset" makes Workable
                                  # respond with {"limit": "Not allowed"}.
       -> {"total": int,
           "results": [{"id","shortcode","title","published",
                        "location": {"city","country","region","countryCode"},
                        "department","remote","workplace",...}]}

The listing returns up to 10 results at a time (paginated by an opaque
``next`` token in the response). For now we accept the first page only —
small/mid Workable tenants typically have <100 open roles total.

Workable's apply-portal does NOT expose a public job-detail endpoint, so
no description body is fetched; raw_text comes back empty. fit-scorer
already operates primarily on title/location, so this is acceptable.

Source spec (sources/search_targets.yaml):
    - board: workable
      company: Exponent Energy
      slug: exponent-energy        # apply.workable.com/<slug>
      keywords: [...]              # optional title filter
      locations: [...]             # optional city/country filter
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from urllib.parse import quote

if __package__ in (None, ""):
    import pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from _common import (FetchError, USER_AGENT, TIMEOUT_S, log_fetch_error,
                         keep_posting, passthrough_iso)
    from posting import Posting
else:
    from ._common import (FetchError, USER_AGENT, TIMEOUT_S, log_fetch_error,
                          keep_posting, passthrough_iso)
    from .posting import Posting

SOURCE = "workable"


def _post_query(slug: str, token: str | None = None) -> dict:
    url = f"https://apply.workable.com/api/v3/accounts/{quote(slug)}/jobs"
    if token:
        url += f"?token={quote(token)}"
    body = json.dumps({"query": ""}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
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


def fetch(source: dict) -> list[Posting]:
    slug = source.get("slug")
    company = source.get("company") or slug or "Workable Tenant"
    if not slug:
        log_fetch_error(SOURCE, str(company), None, "missing slug in source spec")
        return []

    listings: list[dict] = []
    token: str | None = None
    # Cap pagination at 30 pages (~300 jobs) to avoid runaway loops.
    for _ in range(30):
        try:
            payload = _post_query(slug, token)
        except FetchError as e:
            log_fetch_error(SOURCE, str(slug), e.status, str(e))
            break
        page = payload.get("results") or []
        if not page:
            break
        listings.extend(page)
        token = payload.get("nextPageToken") or payload.get("token")
        if not token:
            break

    out: list[Posting] = []
    for j in listings:
        title = (j.get("title") or "").strip()
        loc_obj = j.get("location") or {}
        loc_parts = [loc_obj.get("city"), loc_obj.get("region"),
                     loc_obj.get("country")]
        loc = ", ".join(p for p in loc_parts if p).strip()
        if not keep_posting(title, loc, source):
            continue
        shortcode = (j.get("shortcode") or "").strip()
        public_url = (
            f"https://apply.workable.com/{slug}/j/{shortcode}/"
            if shortcode else f"https://apply.workable.com/{slug}/"
        )
        out.append(Posting(
            url=public_url,
            title=title,
            company=company,
            location=loc,
            posted_at=passthrough_iso(j.get("published")),
            raw_text="",  # No public detail endpoint.
            source=SOURCE,
        ))
    return out


def _cli(argv: list[str]) -> int:
    import json as _json
    if len(argv) < 2:
        print("usage: workable.py <slug> [keyword [keyword ...]]", file=sys.stderr)
        return 2
    src: dict = {"board": SOURCE, "company": argv[1], "slug": argv[1]}
    if len(argv) > 2:
        src["keywords"] = argv[2:]
    postings = fetch(src)
    print(_json.dumps([p.to_dict() for p in postings], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv))
