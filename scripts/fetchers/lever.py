"""Lever public postings fetcher.

API: https://api.lever.co/v0/postings/<slug>?mode=json
Response: a JSON array of postings, each shaped roughly like:
    {
      "id", "text",
      "categories": {"location", "team", "commitment"},
      "hostedUrl",
      "createdAt",                # unix milliseconds
      "descriptionPlain",
      "additionalPlain",
      "lists": [{"text", "content"}]   # `content` is HTML
    }
"""

from __future__ import annotations

import sys
from urllib.parse import quote

if __package__ in (None, ""):
    import pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    from _common import (FetchError, http_get_json, log_fetch_error,
                         strip_html, keep_posting, unix_ms_to_iso)
    from posting import Posting
else:
    from ._common import (FetchError, http_get_json, log_fetch_error,
                          strip_html, keep_posting, unix_ms_to_iso)
    from .posting import Posting

SOURCE = "lever"


def _join_body(p: dict) -> str:
    """Assemble a plain-text JD body from Lever's segmented fields."""
    parts: list[str] = []
    desc = (p.get("descriptionPlain") or "").strip()
    if desc:
        parts.append(desc)
    elif p.get("description"):
        # Fallback: HTML description if plain isn't there.
        stripped = strip_html(p["description"])
        if stripped:
            parts.append(stripped)

    for item in p.get("lists") or []:
        header = (item.get("text") or "").strip()
        body = item.get("content") or ""
        body_text = strip_html(body)
        if header and body_text:
            parts.append(f"{header}\n{body_text}")
        elif body_text:
            parts.append(body_text)
        elif header:
            parts.append(header)

    add = (p.get("additionalPlain") or "").strip()
    if add:
        parts.append(add)
    elif p.get("additional"):
        stripped = strip_html(p["additional"])
        if stripped:
            parts.append(stripped)

    return "\n\n".join(parts).strip()


def fetch(source: dict) -> list[Posting]:
    slug = source.get("slug") or source.get("company")
    company = source.get("company") or slug or ""
    if not slug:
        return []

    url = f"https://api.lever.co/v0/postings/{quote(str(slug))}?mode=json"
    try:
        payload = http_get_json(url)
    except FetchError as e:
        log_fetch_error(SOURCE, str(slug), e.status, str(e))
        return []

    if not isinstance(payload, list):
        log_fetch_error(SOURCE, str(slug), None,
                        f"unexpected response type: {type(payload).__name__}")
        return []

    out: list[Posting] = []
    for p in payload:
        title = (p.get("text") or "").strip()
        cats = p.get("categories") or {}
        loc = (cats.get("location") or "").strip()
        if not keep_posting(title, loc, source):
            continue
        out.append(Posting(
            url=(p.get("hostedUrl") or p.get("applyUrl") or "").strip(),
            title=title,
            company=company,
            location=loc,
            posted_at=unix_ms_to_iso(p.get("createdAt")),
            raw_text=_join_body(p),
            source=SOURCE,
        ))
    return out


def _cli(argv: list[str]) -> int:
    import json as _json
    if len(argv) < 2:
        print("usage: lever.py <slug> [keyword [keyword ...]]", file=sys.stderr)
        return 2
    src: dict = {"board": SOURCE, "company": argv[1], "slug": argv[1]}
    if len(argv) > 2:
        src["keywords"] = argv[2:]
    postings = fetch(src)
    print(_json.dumps([p.to_dict() for p in postings], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv))
