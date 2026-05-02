#!/usr/bin/env python3
"""Render a one-screen digest under ``data/digests/YYYY-MM-DD-HH.md``.

Inputs:
    - ``data/index.json``           (current jobs)
    - ``data/events.jsonl``         (recent events; default: last 12h)
    - ``data/tracker.jsonl``        (status changes)

Flag:
    --on-stop   Only write if there is at least one event since the last
                digest's mtime; print the existing path otherwise.

Stdout: the path of the digest file (always; even when --on-stop suppressed
a write, we still print the most recent existing digest path or nothing).

Pure stdlib.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone


_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
DATA_DIR = os.path.join(_REPO_ROOT, "data")
INDEX_JSON = os.path.join(DATA_DIR, "index.json")
EVENTS_PATH = os.path.join(DATA_DIR, "events.jsonl")
TRACKER_PATH = os.path.join(DATA_DIR, "tracker.jsonl")
DIGESTS_DIR = os.path.join(DATA_DIR, "digests")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load_index() -> list[dict]:
    if not os.path.exists(INDEX_JSON):
        return []
    try:
        with open(INDEX_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def _load_events_since(since: datetime) -> list[dict]:
    if not os.path.exists(EVENTS_PATH):
        return []
    out = []
    with open(EVENTS_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = ev.get("ts")
            if ts:
                try:
                    when = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    if when < since:
                        continue
                except ValueError:
                    pass
            out.append(ev)
    return out


def _latest_digest_path() -> str | None:
    paths = sorted(glob.glob(os.path.join(DIGESTS_DIR, "*.md")), key=os.path.getmtime)
    return paths[-1] if paths else None


def _render(now: datetime, index: list[dict], events: list[dict]) -> str:
    new_scored = [e for e in events if e.get("kind") == "job.scored"]
    new_ready = [e for e in events if e.get("kind") == "job.ready"]
    status_changes = [e for e in events if e.get("kind") == "job.status_changed"]
    dossiers = [e for e in events if e.get("kind") == "dossier.written"]
    guides = [e for e in events if e.get("kind") == "gap.guide_written"]

    prepared = [r for r in index if r.get("status") == "prepared"]
    high_score = [r for r in index if (r.get("score") or 0) >= 70]

    lines = []
    header_ts = now.strftime("%Y-%m-%d %H:%M")
    lines.append(f"# Jobs digest — {header_ts}")
    lines.append("")
    lines.append(f"- New: {len(new_scored)} jobs scored ({len(high_score)} at >=70 in index)")
    if prepared:
        lines.append(f"- Prepared: {len(prepared)} awaiting your review (TUI: press `a`)")
        for r in prepared[:10]:
            lines.append(
                f"  - {r.get('job_id')}  ·  {r.get('company')} — {r.get('role')}  "
                f"(score {r.get('score')})"
            )
    else:
        lines.append("- Prepared: 0 awaiting your review")

    if status_changes:
        lines.append(f"- Status changes: {len(status_changes)}")
        for e in status_changes[:10]:
            jid = e.get("job_id") or "?"
            data = e.get("data") or {}
            lines.append(f"  - {jid} -> {data.get('status') or 'updated'}")
    if dossiers:
        names = sorted({(e.get("path") or "").split(os.sep)[-2] for e in dossiers if e.get("path")})
        if names:
            lines.append(f"- New dossiers: {', '.join(names)}")
    if guides:
        topics = sorted({(e.get("path") or "").split(os.sep)[-1].rsplit(".", 1)[0] for e in guides if e.get("path")})
        if topics:
            lines.append(f"- New gap guides: {', '.join(topics)}")

    if new_ready:
        lines.append(f"- Ready: {len(new_ready)} new READY.md")

    if not (prepared or new_scored or status_changes or dossiers or guides or new_ready):
        lines.append("- (no new activity)")

    lines.append("")
    return "\n".join(lines)


def write_digest(now: datetime | None = None, hours: int = 12,
                 on_stop: bool = False) -> str | None:
    now = now or _now()
    since = now - timedelta(hours=hours)
    events = _load_events_since(since)

    if on_stop:
        last = _latest_digest_path()
        if last is not None:
            try:
                last_mtime = datetime.fromtimestamp(os.path.getmtime(last), tz=timezone.utc)
            except OSError:
                last_mtime = None
            if last_mtime is not None:
                fresh = [
                    e for e in events
                    if e.get("ts")
                    and datetime.strptime(e["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) > last_mtime
                ]
                if not fresh:
                    return last  # nothing new; print existing path

    index = _load_index()
    body = _render(now, index, events)
    os.makedirs(DIGESTS_DIR, exist_ok=True)
    fname = now.strftime("%Y-%m-%d-%H") + ".md"
    out_path = os.path.join(DIGESTS_DIR, fname)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(body)
    os.replace(tmp, out_path)
    return out_path


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="print_digest.py")
    p.add_argument("--on-stop", action="store_true",
                   help="only write if new events since last digest")
    p.add_argument("--hours", type=int, default=12)
    args = p.parse_args(argv[1:])
    path = write_digest(hours=args.hours, on_stop=args.on_stop)
    if path:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
