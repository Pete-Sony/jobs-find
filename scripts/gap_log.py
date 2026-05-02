#!/usr/bin/env python3
"""Gap-counter for recurring profile shortfalls.

File: ``data/gaps/gap_counts.json`` — overwritten via tmp+rename.

Subcommands:
    bump <topic> --source <job:id|company:slug>
        Increment ``topic``'s count, dedupe sources, refresh first/last_seen.
        On count transition <3 -> >=3, prints ``TRIGGER_GAP_ANALYST topic=<topic>``
        on stdout (the orchestrator pattern-matches this).

    bump-from-file <path>
        Reads ``data/jobs/<id>/gaps.json`` and bumps each ``gaps[]`` entry
        with ``--source job:<id>`` derived from the path.

Library:
    bump(topic, source) -> {"count": int, "triggered": bool}

Pure stdlib.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone


_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
GAP_COUNTS_PATH = os.path.join(_REPO_ROOT, "data", "gaps", "gap_counts.json")

TRIGGER_THRESHOLD = 3


def _today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _load() -> dict:
    if not os.path.exists(GAP_COUNTS_PATH):
        return {}
    try:
        with open(GAP_COUNTS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _save(data: dict) -> None:
    os.makedirs(os.path.dirname(GAP_COUNTS_PATH), exist_ok=True)
    tmp = GAP_COUNTS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, GAP_COUNTS_PATH)


def bump(topic: str, source: str) -> dict:
    """Increment ``topic`` for ``source``; return ``{count, triggered}``."""
    if not topic:
        raise ValueError("topic must be non-empty")
    if not source:
        raise ValueError("source must be non-empty")

    data = _load()
    today = _today_iso()
    entry = data.get(topic) or {
        "count": 0,
        "sources": [],
        "first_seen": today,
        "last_seen": today,
    }

    prev_count = int(entry.get("count", 0))
    sources = list(entry.get("sources", []))
    if source in sources:
        # Dedup: don't double-count the same source.
        new_count = prev_count
    else:
        sources.append(source)
        new_count = prev_count + 1

    entry["count"] = new_count
    entry["sources"] = sources
    entry["first_seen"] = entry.get("first_seen") or today
    entry["last_seen"] = today

    data[topic] = entry
    _save(data)

    triggered = prev_count < TRIGGER_THRESHOLD <= new_count
    if triggered:
        print(f"TRIGGER_GAP_ANALYST topic={topic}")

    return {"count": new_count, "triggered": triggered}


def _job_id_from_path(path: str) -> str | None:
    """Given .../data/jobs/<id>/gaps.json -> <id>."""
    norm = os.path.normpath(path)
    parts = norm.split(os.sep)
    try:
        i = parts.index("jobs")
    except ValueError:
        return None
    if i + 1 < len(parts):
        return parts[i + 1]
    return None


def _cmd_bump(args: argparse.Namespace) -> int:
    result = bump(args.topic, args.source)
    print(json.dumps(result, sort_keys=True))
    return 0


def _cmd_bump_from_file(args: argparse.Namespace) -> int:
    path = args.path
    job_id = _job_id_from_path(path)
    if not job_id:
        print(f"could not derive job_id from path: {path}", file=sys.stderr)
        return 2
    if not os.path.exists(path):
        print(f"file not found: {path}", file=sys.stderr)
        return 2
    with open(path, "r", encoding="utf-8") as f:
        payload = json.load(f)
    gaps = payload.get("gaps") or []
    source = f"job:{job_id}"
    any_triggered = False
    for topic in gaps:
        if not topic:
            continue
        res = bump(str(topic), source)
        any_triggered = any_triggered or res.get("triggered", False)
    print(json.dumps({"job_id": job_id, "bumped": len(gaps), "triggered": any_triggered}))
    return 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="gap_log.py")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("bump", help="increment a topic's count")
    b.add_argument("topic")
    b.add_argument("--source", required=True, help="job:<id> or company:<slug>")
    b.set_defaults(func=_cmd_bump)

    bf = sub.add_parser("bump-from-file", help="bump every entry in a gaps.json")
    bf.add_argument("path", help="data/jobs/<id>/gaps.json")
    bf.set_defaults(func=_cmd_bump_from_file)

    args = p.parse_args(argv[1:])
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
