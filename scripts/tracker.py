#!/usr/bin/env python3
"""Append-only JSONL tracker for applied jobs.

File: ``data/tracker.jsonl``. Latest row per ``job_id`` wins.

Subcommands:
    append <job_id> <field=value> [<field=value> ...]
        Merge with the latest row for the id and append a new row.
    latest <job_id>
        Print the most recent row for the id (JSON).
    open
        Print rows whose status is in {prepared, submitted, screen, onsite}.

Library:
    append_row(job_id, **fields) -> dict
    latest_row(job_id) -> dict | None
    open_rows() -> list[dict]

Schema (per §10):
    job_id, company, role, status, auto_applied, applied_at,
    last_checked, portal_url, resume_pdf, notes

Statuses: prepared | submitted | screen | onsite | offer |
          rejected | ghosted | archived

Pure stdlib.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone


_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
TRACKER_PATH = os.path.join(_REPO_ROOT, "data", "tracker.jsonl")

OPEN_STATUSES = frozenset({"prepared", "submitted", "screen", "onsite"})

# Allowed keys (stored as-is); unknown keys are also accepted but discouraged.
_KNOWN_FIELDS = (
    "job_id",
    "company",
    "role",
    "status",
    "auto_applied",
    "applied_at",
    "last_checked",
    "portal_url",
    "resume_pdf",
    "notes",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ensure_dir(path: str) -> None:
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)


def _coerce(value: str):
    """Best-effort scalar coercion for ``key=value`` CLI args."""
    if value == "":
        return ""
    low = value.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none"):
        return None
    # int / float
    try:
        if value.lstrip("-").isdigit():
            return int(value)
        f = float(value)
        # only accept floats with a dot to avoid surprising int->float on '1'
        if "." in value:
            return f
    except ValueError:
        pass
    return value


def _iter_rows():
    if not os.path.exists(TRACKER_PATH):
        return
    with open(TRACKER_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                # Skip corrupt lines rather than aborting the whole tracker.
                continue


def latest_row(job_id: str) -> dict | None:
    last = None
    for row in _iter_rows():
        if row.get("job_id") == job_id:
            last = row
    return last


def open_rows() -> list[dict]:
    """Return latest row per job_id where status is open."""
    latest: dict[str, dict] = {}
    for row in _iter_rows():
        jid = row.get("job_id")
        if not jid:
            continue
        latest[jid] = row
    return [r for r in latest.values() if r.get("status") in OPEN_STATUSES]


def append_row(job_id: str, **fields) -> dict:
    """Merge ``fields`` into the latest row for ``job_id`` and append."""
    base = latest_row(job_id) or {}
    merged = dict(base)
    merged["job_id"] = job_id
    merged.update(fields)
    merged.setdefault("last_checked", _now_iso())
    _ensure_dir(TRACKER_PATH)
    line = json.dumps(merged, ensure_ascii=False, sort_keys=True)
    # Append-only; open with O_APPEND for atomic-ish append on POSIX.
    fd = os.open(TRACKER_PATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, (line + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    return merged


def _parse_field_args(pairs: list[str]) -> dict:
    out: dict = {}
    for raw in pairs:
        if "=" not in raw:
            raise SystemExit(f"bad field arg (need key=value): {raw!r}")
        k, v = raw.split("=", 1)
        k = k.strip()
        if not k:
            raise SystemExit(f"empty field name in: {raw!r}")
        out[k] = _coerce(v)
    return out


def _cmd_append(args: argparse.Namespace) -> int:
    fields = _parse_field_args(args.field)
    row = append_row(args.job_id, **fields)
    print(json.dumps(row, ensure_ascii=False, sort_keys=True))
    return 0


def _cmd_latest(args: argparse.Namespace) -> int:
    row = latest_row(args.job_id)
    if row is None:
        print("null")
        return 1
    print(json.dumps(row, ensure_ascii=False, sort_keys=True))
    return 0


def _cmd_open(_args: argparse.Namespace) -> int:
    for row in open_rows():
        print(json.dumps(row, ensure_ascii=False, sort_keys=True))
    return 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="tracker.py")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("append", help="merge fields into latest row and append")
    a.add_argument("job_id")
    a.add_argument("field", nargs="*", help="key=value pairs")
    a.set_defaults(func=_cmd_append)

    l = sub.add_parser("latest", help="print latest row for job_id as JSON")
    l.add_argument("job_id")
    l.set_defaults(func=_cmd_latest)

    o = sub.add_parser("open", help="print open rows (status in prepared/submitted/screen/onsite)")
    o.set_defaults(func=_cmd_open)

    args = p.parse_args(argv[1:])
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
