"""Oracle Recruiting Cloud (ORC) public job-board fetcher.

ORC tenants expose two public REST endpoints (no auth) hosted at
``<host>.fa.<region>.oraclecloud.com``:

  GET  /hcmRestApi/resources/latest/recruitingCEJobRequisitions
       ?onlyData=true
       &expand=requisitionList.secondaryLocations,requisitionList.requisitionFlexFields
       &finder=findReqs;siteNumber=<site>,facetsList=LOCATIONS,
               limit=<n>,offset=<k>,sortBy=POSTING_DATES_DESC
       -> {"items": [{"TotalJobsCount", "requisitionList":
            [{"Id","Title","PostedDate","PrimaryLocation",
              "PrimaryLocationCountry","ShortDescriptionStr"}, ...]}]}

  GET  /hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails
       ?finder=ById;Id=<id>,siteNumber=<site>
       -> {"items":[{"ExternalDescriptionStr","ExternalQualificationsStr",
                     "ExternalContactName","ExternalContactEmail",...}]}

Source spec (sources/search_targets.yaml):
    - board: oracle_orc
      company: Oracle
      host: eeho                      # subdomain — varies per tenant
      region: us2                     # data-center region
      site: CX_45001                  # ORC siteNumber for the public board
      result_limit: 200               # optional, default 100, max 500
      keywords: [...]                 # optional post-filter on title
      locations: [...]                # optional post-filter on PrimaryLocation
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from urllib.parse import quote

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

SOURCE = "oracle_orc"
PAGE_SIZE = 25  # ORC caps a single response at ~25 reqs.
MAX_RESULTS = 500


def _base(host: str, region: str) -> str:
    return f"https://{host}.fa.{region}.oraclecloud.com/hcmRestApi/resources/latest"


def _list_url(host: str, region: str, site: str, offset: int, limit: int) -> str:
    expand = "requisitionList.secondaryLocations,requisitionList.requisitionFlexFields"
    finder = (
        f"findReqs;siteNumber={quote(site, safe='')},"
        "facetsList=LOCATIONS,"
        f"limit={limit},offset={offset},sortBy=POSTING_DATES_DESC"
    )
    return (
        f"{_base(host, region)}/recruitingCEJobRequisitions"
        f"?onlyData=true&expand={expand}&finder={finder}"
    )


def _detail_url(host: str, region: str, site: str, req_id: str) -> str:
    finder = f"ById;Id={quote(req_id, safe='')},siteNumber={quote(site, safe='')}"
    return f"{_base(host, region)}/recruitingCEJobRequisitionDetails?finder={finder}"


def _public_url(host: str, region: str, site: str, req_id: str) -> str:
    # The candidate-facing URL pattern used by ORC's CX site.
    return (
        f"https://{host}.fa.{region}.oraclecloud.com/hcmUI/CandidateExperience"
        f"/en/sites/{site}/job/{req_id}"
    )


def _parse_posted_date(s: str) -> str:
    if not s or len(s) < 10:
        return ""
    try:
        dt = datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return ""


def fetch(source: dict) -> list[Posting]:
    company = source.get("company") or "Oracle ORC Tenant"
    host = source.get("host")
    region = source.get("region")
    site = source.get("site")
    if not (host and region and site):
        log_fetch_error(SOURCE, str(company), None,
                        "missing required host/region/site in source spec")
        return []

    limit = min(int(source.get("result_limit") or 100), MAX_RESULTS)
    reqs: list[dict] = []
    offset = 0
    while offset < limit:
        page_size = min(PAGE_SIZE, limit - offset)
        url = _list_url(host, region, site, offset, page_size)
        try:
            payload = http_get_json(url)
        except FetchError as e:
            log_fetch_error(SOURCE, f"{host}/{site}", e.status, str(e))
            break
        items = payload.get("items") or []
        if not items:
            break
        page = items[0].get("requisitionList") or []
        if not page:
            break
        reqs.extend(page)
        if len(page) < page_size:
            break
        offset += page_size

    out: list[Posting] = []
    for r in reqs:
        title = (r.get("Title") or "").strip()
        loc = (r.get("PrimaryLocation") or "").strip()
        if not keep_posting(title, loc, source):
            continue
        req_id = (r.get("Id") or "").strip()
        if not req_id:
            continue

        body = strip_html(r.get("ShortDescriptionStr") or "")
        # Hit the detail endpoint to recover the full description.
        try:
            detail = http_get_json(_detail_url(host, region, site, req_id))
        except FetchError as e:
            log_fetch_error(SOURCE, f"{host}/{site}/{req_id}",
                            e.status, str(e))
            detail = None
        if detail:
            ditems = detail.get("items") or []
            if ditems:
                d = ditems[0]
                pieces = [
                    d.get("ShortDescriptionStr") or "",
                    d.get("ExternalDescriptionStr") or "",
                    d.get("ExternalQualificationsStr") or "",
                ]
                body = strip_html("\n\n".join(p for p in pieces if p)) or body

        out.append(Posting(
            url=_public_url(host, region, site, req_id),
            title=title,
            company=company,
            location=loc,
            posted_at=_parse_posted_date(r.get("PostedDate") or ""),
            raw_text=body,
            source=SOURCE,
        ))
    return out


def _cli(argv: list[str]) -> int:
    import json as _json
    if len(argv) < 4:
        print("usage: oracle_orc.py <host> <region> <site> [keyword [keyword ...]]",
              file=sys.stderr)
        return 2
    src: dict = {
        "board": SOURCE,
        "company": argv[1],
        "host": argv[1],
        "region": argv[2],
        "site": argv[3],
    }
    if len(argv) > 4:
        src["keywords"] = argv[4:]
    postings = fetch(src)
    print(_json.dumps([p.to_dict() for p in postings], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv))
