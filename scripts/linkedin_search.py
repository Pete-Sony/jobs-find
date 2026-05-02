#!/usr/bin/env python3
"""LinkedIn referral URL builder (Workstream L).

Generates LinkedIn people-search URLs for referral discovery. Pure URL
construction. The only network call is a single unauthenticated GET to the
public ``/company/<slug>/`` page to resolve a company's numeric id; this is
cached in ``data/linkedin_company_ids.json``.

This module DOES NOT log in, DOES NOT scrape search results, and DOES NOT
hit any authenticated endpoint. See PLAN.md section 8 for the contract.

CLI
---
    python scripts/linkedin_search.py <company> --role-keyword "<kw>" \
        --location "<loc>" [--user-region <r>] [--user-country <c>] \
        [--out path/to/referrals.json] [--job-id <id>]

Library
-------
    from linkedin_search import build_referral_urls, resolve_company_id

geoUrn map
----------
The map at the top of this file is a static, public set of LinkedIn geoUrn
ids covering common metros + countries. These ids are stable but a couple of
them may drift over time; they are not authoritative. Edit the map below if
you find a wrong one in the wild — every value is a documented LinkedIn
``geoUrn`` numeric id, not a secret.

Pure stdlib (urllib, json, re).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

USER_AGENT = "Mozilla/5.0 (jobs-bot URL builder; no scraping)"
HTTP_TIMEOUT_S = 10.0
LINKEDIN_PEOPLE_SEARCH = "https://www.linkedin.com/search/results/people/"
LINKEDIN_COMPANY_URL = "https://www.linkedin.com/company/{slug}/"
DEFAULT_CACHE_PATH = Path("data/linkedin_company_ids.json")
MAX_TOTAL_ENTRIES = 10

# Static geoUrn map. Substring-match (case-insensitive) on the input
# location; if multiple keys match, prefer the longest one. These are public
# LinkedIn geoUrn numeric ids; a couple may be slightly off and can be
# updated here without code changes.
GEO_URN_MAP: dict[str, str] = {
    # Countries
    "united states": "103644278",
    "usa": "103644278",
    "canada": "101174742",
    "united kingdom": "101165590",
    "uk": "101165590",
    "germany": "101282230",
    "france": "105015875",
    "netherlands": "102890719",
    "india": "102713980",
    "australia": "101452733",
    "singapore": "102454443",
    "ireland": "104738515",
    "spain": "105646813",
    "brazil": "106057199",
    "japan": "101355337",
    "mexico": "103323778",
    # Metros
    "san francisco bay area": "90000084",
    "bay area": "90000084",
    "san francisco": "90000084",
    "new york city metro": "90000070",
    "new york": "90000070",
    "nyc": "90000070",
    "greater los angeles": "90000049",
    "los angeles": "90000049",
    "seattle": "90000838",
    "greater boston": "90000007",
    "boston": "90000007",
    "greater chicago": "90000067",
    "chicago": "90000067",
    "austin": "90000749",
    "greater toronto": "90009551",
    "toronto": "90009551",
    "greater london": "90009496",
    "london": "90009496",
    "greater paris": "104246759",
    "paris": "104246759",
    "berlin": "106967730",
    "amsterdam": "90009675",
    "bangalore urban": "105214831",
    "bangalore": "105214831",
    "bengaluru": "105214831",
    "greater hyderabad": "105556991",
    "hyderabad": "105556991",
    "mumbai metropolitan": "106164952",
    "mumbai": "106164952",
    "national capital region in": "90009732",
    "delhi": "90009732",
    "ncr": "90009732",
    "sydney": "90009524",
}

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
# The public ``/company/<slug>/`` page exposes the canonical numeric id as
# either ``urn:li:company:<digits>``, ``urn:li:organization:<digits>``, or
# ``urn:li:fsd_company:<digits>``. (The "organization" form is what guest
# pages render in 2025+; on people-search ``currentCompany``, LinkedIn
# accepts the same numeric id.)
_RE_URN_COMPANY = re.compile(r"urn:li:company:(\d+)")
_RE_URN_ORG = re.compile(r"urn:li:organization:(\d+)")
_RE_URN_FSD = re.compile(r"urn:li:fsd_company:(\d+)")
_RE_COMPANY_ID = re.compile(r'"companyId"\s*:\s*(\d+)')


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _slugify(s: str) -> str:
    """Local slugify: lowercase, non-alnum -> '-', strip edges."""
    if not s:
        return ""
    return _NON_ALNUM.sub("-", str(s).lower()).strip("-")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_json(path: Path, payload: object) -> None:
    """Write JSON atomically: tmp file + os.rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_cache(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _resolve_geo_urn(location: str | None) -> str | None:
    """Substring-match (case-insensitive); prefer longest matching key."""
    if not location:
        return None
    needle = str(location).lower()
    matches: list[tuple[int, str]] = []
    for key, urn in GEO_URN_MAP.items():
        if key in needle:
            matches.append((len(key), urn))
    if not matches:
        return None
    matches.sort(reverse=True)
    return matches[0][1]


def _dedupe_buckets(buckets: list[tuple[str, str | None]]) -> list[tuple[str, str | None]]:
    """Drop empties and case-insensitive duplicate locations.

    Each entry is (bucket_label, location_string_or_None). The "global"
    bucket has location None and is always kept once.
    """
    seen_locs: set[str] = set()
    out: list[tuple[str, str | None]] = []
    for label, loc in buckets:
        if label == "global":
            if "__global__" in seen_locs:
                continue
            seen_locs.add("__global__")
            out.append((label, None))
            continue
        if not loc:
            continue
        key = loc.strip().lower()
        if not key:
            continue
        if key in seen_locs:
            continue
        seen_locs.add(key)
        out.append((label, loc))
    return out


# ---------------------------------------------------------------------------
# URL builders
# ---------------------------------------------------------------------------


def _people_url(company_id: str | None, keywords: str, geo_urn: str | None) -> str:
    """Build a LinkedIn people-search URL with proper percent-encoding.

    LinkedIn expects bracketed JSON-array-style values like
    ``["123"]`` for ``currentCompany`` and ``geoUrn``. We encode the
    full bracketed string via ``urllib.parse.quote``.
    """
    parts: list[str] = []
    if company_id:
        cc_value = '["' + str(company_id) + '"]'
        parts.append("currentCompany=" + urllib.parse.quote(cc_value, safe=""))
    parts.append("keywords=" + urllib.parse.quote(keywords, safe=""))
    if geo_urn:
        geo_value = '["' + str(geo_urn) + '"]'
        parts.append("geoUrn=" + urllib.parse.quote(geo_value, safe=""))
    return LINKEDIN_PEOPLE_SEARCH + "?" + "&".join(parts)


def _entries_for_bucket(
    bucket_label: str,
    location: str | None,
    company: str,
    company_id: str | None,
    role_keyword: str,
) -> list[dict]:
    """Build 2-3 entries for a single region bucket, kinds split across
    engineer / recruiter / hm. If company_id is None, use a degraded
    keyword-only fallback that includes the company name.
    """
    geo_urn = _resolve_geo_urn(location) if location else None
    rk = (role_keyword or "").strip() or "engineer"

    # Three keyword variants -> one per kind. The "engineer" kind targets
    # the role keyword directly; recruiter/hm bias the keyword field
    # toward the right people while still constraining to the company.
    engineer_kw = f'"{rk}"'
    recruiter_kw = f'"recruiter" OR "technical recruiter" OR "{rk}"'
    hm_kw = f'"hiring manager" OR "engineering manager" OR "head of engineering"'

    if company_id is None:
        # Degraded fallback: no currentCompany filter, AND company into
        # the keyword field so the search is at least company-scoped.
        engineer_kw = f'{company} AND ("{rk}")'
        recruiter_kw = f'{company} AND ("recruiter" OR "technical recruiter")'
        hm_kw = f'{company} AND ("hiring manager" OR "engineering manager")'

    candidates = [
        ("engineer", engineer_kw),
        ("recruiter", recruiter_kw),
        ("hm", hm_kw),
    ]

    out: list[dict] = []
    for kind, kw in candidates:
        url = _people_url(company_id, kw, geo_urn)
        out.append({
            "region": bucket_label,
            "url": url,
            "query": kw,
            "kind": kind,
        })
    return out


# ---------------------------------------------------------------------------
# Network: company id resolution
# ---------------------------------------------------------------------------


def _http_get(url: str, timeout: float = HTTP_TIMEOUT_S) -> tuple[int, str]:
    """GET ``url`` with our user-agent. Returns (status_code, body).

    On HTTPError we still return the status code (with empty body) so the
    caller can decide to cache a confirmed-miss for 4xx.
    """
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            try:
                body = raw.decode("utf-8", errors="replace")
            except Exception:
                body = ""
            return resp.getcode() or 200, body
    except urllib.error.HTTPError as e:
        return e.code, ""


def _parse_company_id(html: str) -> str | None:
    """Pull the canonical numeric company id out of a LinkedIn company page.

    Tries (in order): ``urn:li:company:N``, ``urn:li:organization:N``,
    ``urn:li:fsd_company:N``, then a JSON-encoded ``companyId``. The
    organization urn is what guest company pages currently render and
    works as the ``currentCompany`` value in people-search URLs.
    """
    if not html:
        return None
    for rx in (_RE_URN_COMPANY, _RE_URN_ORG, _RE_URN_FSD, _RE_COMPANY_ID):
        m = rx.search(html)
        if m:
            return m.group(1)
    return None


def resolve_company_id(
    company: str,
    cache_path: Path | None = None,
    *,
    network: bool = True,
) -> str | None:
    """Resolve a company name to its LinkedIn numeric id.

    Tries the cache first. On miss, performs ONE unauthenticated GET to
    ``https://www.linkedin.com/company/<slug>/`` (with one retry on
    transient failure) and parses the numeric id from the HTML.

    Caches the result (id-or-null) to ``data/linkedin_company_ids.json``.
    Returns None if the page format changed or the company can't be
    resolved (a "confirmed miss" is still cached as null).

    Set ``network=False`` to skip the network call entirely; useful for
    tests and for honoring an offline mode.
    """
    slug = _slugify(company)
    if not slug:
        return None
    cache_path = cache_path or DEFAULT_CACHE_PATH
    cache = _read_cache(cache_path)
    entry = cache.get(slug)
    if isinstance(entry, dict) and "id" in entry:
        # Honor cache including null (confirmed miss).
        return entry["id"] if entry["id"] else None

    if not network:
        return None

    url = LINKEDIN_COMPANY_URL.format(slug=urllib.parse.quote(slug, safe=""))
    company_id: str | None = None
    last_status: int | None = None
    last_err: Exception | None = None
    for attempt in range(2):  # one retry on transient failure
        try:
            status, body = _http_get(url)
            last_status = status
            if 200 <= status < 300:
                company_id = _parse_company_id(body)
                break
            if 400 <= status < 500:
                # Confirmed miss; do NOT retry, cache null.
                company_id = None
                break
            # 5xx or other transient -> retry once
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_err = e
        if attempt == 0:
            time.sleep(0.5)

    # Cache the result (including confirmed miss). Skip caching on a
    # transient network error so we'll try again next time.
    transient_failure = (
        company_id is None
        and last_status is not None
        and last_status >= 500
    ) or (company_id is None and last_err is not None)
    if not transient_failure:
        cache[slug] = {"id": company_id, "fetched_at": _now_iso()}
        try:
            _atomic_write_json(cache_path, cache)
        except OSError:
            # Don't fail URL building because the cache is unwritable.
            pass

    return company_id


# ---------------------------------------------------------------------------
# Public library API
# ---------------------------------------------------------------------------


def build_referral_urls(
    company: str,
    role_keyword: str,
    job_location: str,
    user_region: str | None = None,
    user_country: str | None = None,
) -> list[dict]:
    """Build up to 10 LinkedIn referral search URLs for a company/role/region.

    Returns a list of dicts shaped like:
        {"region": "<bucket>", "url": "...", "query": "...",
         "kind": "engineer|recruiter|hm"}

    Bucket order: job_location, user_region, user_country, global.
    Up to 3 entries per bucket, capped at 10 total.
    """
    company_id = resolve_company_id(company)

    raw_buckets: list[tuple[str, str | None]] = [
        ("job_location", job_location),
        ("user_region", user_region),
        ("user_country", user_country),
        ("global", None),
    ]
    buckets = _dedupe_buckets(raw_buckets)

    out: list[dict] = []
    for label, loc in buckets:
        entries = _entries_for_bucket(label, loc, company, company_id, role_keyword)
        for entry in entries:
            if len(out) >= MAX_TOTAL_ENTRIES:
                return out
            out.append(entry)
    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="linkedin_search.py",
        description="Build LinkedIn referral search URLs (no scraping, no login).",
    )
    p.add_argument("company", help="Company name, e.g. 'Stripe'")
    p.add_argument("--role-keyword", required=True,
                   help="Core role keyword, e.g. 'backend engineer'")
    p.add_argument("--location", required=True,
                   help="Job location, e.g. 'San Francisco Bay Area'")
    p.add_argument("--user-region", default=None,
                   help="User's preferred region (metro/country)")
    p.add_argument("--user-country", default=None,
                   help="User's country")
    p.add_argument("--out", default=None,
                   help="Optional path to write {job_id, company, candidates} JSON")
    p.add_argument("--job-id", default=None,
                   help="Required when --out is set: the originating job id")
    return p.parse_args(argv)


def main(argv: list[str]) -> int:
    args = _parse_args(argv)

    candidates = build_referral_urls(
        company=args.company,
        role_keyword=args.role_keyword,
        job_location=args.location,
        user_region=args.user_region,
        user_country=args.user_country,
    )

    if args.out:
        if not args.job_id:
            print("error: --out requires --job-id", file=sys.stderr)
            return 2
        payload = {
            "job_id": args.job_id,
            "company": args.company,
            "candidates": candidates,
        }
        out_path = Path(args.out)
        _atomic_write_json(out_path, payload)
        print(f"wrote {out_path} ({len(candidates)} candidates)")
    else:
        json.dump({"company": args.company, "candidates": candidates},
                  sys.stdout, indent=2)
        sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
