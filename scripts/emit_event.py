#!/usr/bin/env python3
"""Emit a structured event to ``data/events.jsonl`` (append-only).

Append uses ``os.open`` with ``O_APPEND`` so concurrent emitters do not
clobber each other.

CLI:
    emit_event.py <kind> [--job <id>] [--path <p>] [--data '<json>']

If ``--path`` is supplied and ``--job`` is not, the job_id is derived from
``data/jobs/<id>/...`` paths.

Allowed event kinds (per §9.8(b)):
    job.discovered, job.scored, job.tailored, job.ready,
    job.status_changed, gap.bumped, gap.guide_written,
    dossier.written, digest.written, session.started, session.ended

Pure stdlib.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone


_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
EVENTS_PATH = os.path.join(_REPO_ROOT, "data", "events.jsonl")

ALLOWED_KINDS = frozenset({
    "job.discovered",
    "job.scored",
    "job.tailored",
    "job.ready",
    "job.status_changed",
    "gap.bumped",
    "gap.guide_written",
    "dossier.written",
    "digest.written",
    "session.started",
    "session.ended",
})


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _job_id_from_path(path: str) -> str | None:
    """Extract <id> from .../data/jobs/<id>/<file>. Matches on the data/jobs pair so a project dir also called 'jobs' doesn't false-trigger."""
    if not path:
        return None
    parts = os.path.normpath(path).split(os.sep)
    for i in range(len(parts) - 2):
        if parts[i] == "data" and parts[i + 1] == "jobs":
            return parts[i + 2]
    return None


def emit(kind: str, job_id: str | None = None, path: str | None = None,
         data: dict | None = None) -> dict:
    if kind not in ALLOWED_KINDS:
        raise ValueError(f"unknown event kind: {kind!r}")
    if job_id is None and path:
        job_id = _job_id_from_path(path)
    record: dict = {"ts": _now_iso(), "kind": kind}
    if job_id:
        record["job_id"] = job_id
    if path:
        record["path"] = path
    if data is not None:
        record["data"] = data
    os.makedirs(os.path.dirname(EVENTS_PATH), exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    fd = os.open(EVENTS_PATH, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)
    return record


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="emit_event.py")
    p.add_argument("kind", help=f"one of: {sorted(ALLOWED_KINDS)}")
    p.add_argument("--job", dest="job_id", default=None)
    p.add_argument("--path", default=None)
    p.add_argument("--data", default=None, help="inline JSON object")
    args = p.parse_args(argv[1:])

    data = None
    if args.data is not None:
        try:
            data = json.loads(args.data)
        except json.JSONDecodeError as exc:
            print(f"--data must be valid JSON: {exc}", file=sys.stderr)
            return 2

    try:
        rec = emit(args.kind, job_id=args.job_id, path=args.path, data=data)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(rec, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
