"""Shared helpers for fetchers: HTTP, HTML stripping, filtering, error log."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

USER_AGENT = "jobs-bot/0.1 (+local)"
TIMEOUT_S = 10
RETRY_BACKOFF_S = 2

# Resolve repo root relative to this file: scripts/fetchers/_common.py -> ../../
_REPO_ROOT = Path(__file__).resolve().parents[2]
_FETCH_ERRORS_PATH = _REPO_ROOT / "data" / "fetch_errors.jsonl"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

class FetchError(Exception):
    """Raised by `http_get_json` when an unrecoverable error occurs."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def http_get_json(url: str) -> Any:
    """GET ``url`` and decode JSON.

    Polite client: custom User-Agent, 10s timeout, one retry with 2s backoff
    on 5xx or transient network errors. 4xx surfaces as ``FetchError`` with
    the status code attached so the caller can log + return [].
    """
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})

    last_exc: Exception | None = None
    for attempt in range(2):  # initial try + one retry
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                data = resp.read()
            return json.loads(data.decode("utf-8"))
        except urllib.error.HTTPError as e:
            # 4xx: do not retry; surface for caller to log + return []
            if 400 <= e.code < 500:
                raise FetchError(f"HTTP {e.code} for {url}", status=e.code) from e
            # 5xx: retry once
            last_exc = e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last_exc = e
        except json.JSONDecodeError as e:
            # Bad payload: not retryable.
            raise FetchError(f"invalid JSON from {url}: {e}") from e

        if attempt == 0:
            time.sleep(RETRY_BACKOFF_S)

    raise FetchError(f"giving up on {url}: {last_exc!r}")


def log_fetch_error(source: str, slug: str, status: int | None, error: str) -> None:
    """Atomically append a structured error row to ``data/fetch_errors.jsonl``."""
    record = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": source,
        "slug": slug,
        "status": status,
        "error": error,
    }
    line = json.dumps(record, ensure_ascii=False) + "\n"
    _FETCH_ERRORS_PATH.parent.mkdir(parents=True, exist_ok=True)
    # O_APPEND on POSIX guarantees atomic line appends for writes <= PIPE_BUF.
    fd = os.open(_FETCH_ERRORS_PATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)


# ---------------------------------------------------------------------------
# HTML -> plain text
# ---------------------------------------------------------------------------

_BLOCK_BREAK_END = {"p", "li", "div", "section", "article", "header", "footer",
                    "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote",
                    "pre", "ul", "ol"}
_VOID_BREAK = {"br"}
_SKIP_BLOCKS = {"script", "style", "head"}
_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_TRAILING_WS_RE = re.compile(r"[ \t]+\n")


class _Stripper(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs):  # noqa: D401
        if tag in _SKIP_BLOCKS:
            self._skip_depth += 1
        if tag in _VOID_BREAK:
            self._parts.append("\n")

    def handle_startendtag(self, tag: str, attrs):
        if tag in _VOID_BREAK:
            self._parts.append("\n")

    def handle_endtag(self, tag: str):
        if tag in _SKIP_BLOCKS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag in _BLOCK_BREAK_END:
            self._parts.append("\n")

    def handle_data(self, data: str):
        if self._skip_depth:
            return
        self._parts.append(data)

    def get_text(self) -> str:
        return "".join(self._parts)


def strip_html(html: str) -> str:
    """Convert HTML to plain text, preserving paragraph breaks.

    - <br>, </p>, </li>, </div>, etc. become newlines.
    - <script>/<style>/<head> contents are dropped.
    - Trailing whitespace before newlines is removed.
    - 3+ consecutive blank lines are collapsed to 2.
    """
    if not html:
        return ""
    parser = _Stripper()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        # html.parser is fairly tolerant; if it blows up, fall back to regex.
        text = re.sub(r"<[^>]+>", " ", html)
    else:
        text = parser.get_text()

    text = _TRAILING_WS_RE.sub("\n", text)
    # Normalize Windows line endings + collapse runs of blank lines.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _MULTI_BLANK_RE.sub("\n\n", text)
    # Collapse runs of spaces/tabs (within a line) to a single space.
    text = "\n".join(re.sub(r"[ \t]{2,}", " ", line).strip()
                     for line in text.split("\n"))
    # The per-line strip above can produce 3+ blank lines again; collapse once more.
    text = _MULTI_BLANK_RE.sub("\n\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Filtering
# ---------------------------------------------------------------------------

def keep_posting(title: str, location: str, source: dict) -> bool:
    """Apply keyword + location filters from the source spec.

    - ``keywords``: keep if any keyword (case-insensitive) appears in ``title``.
    - ``locations``: keep if any value (case-insensitive substring) matches
      ``location``.
    - Filters are AND across {keywords, locations}, OR within each.
    - Missing/empty filter list = pass-through.
    """
    keywords = source.get("keywords") or []
    locations = source.get("locations") or []

    if keywords:
        t = title.lower()
        if not any(k.lower() in t for k in keywords):
            return False
    if locations:
        loc = (location or "").lower()
        if not any(L.lower() in loc for L in locations):
            return False
    return True


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

def unix_ms_to_iso(ms: int | float | None) -> str:
    """Convert unix milliseconds to ISO 8601 UTC. Returns '' on bad input."""
    if not ms:
        return ""
    try:
        dt = datetime.fromtimestamp(float(ms) / 1000.0, tz=timezone.utc)
    except (OSError, OverflowError, ValueError):
        return ""
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def passthrough_iso(value: Any) -> str:
    """Coerce a string-ish ISO timestamp to a clean string. '' on bad input."""
    if not value:
        return ""
    if isinstance(value, str):
        return value
    return ""
