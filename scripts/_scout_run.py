#!/usr/bin/env python3
"""One-shot job-scout runner.

Reads sources/search_targets.yaml, calls each board fetcher, applies the
freshness gate, dedupes against existing data/jobs/ directories, writes
data/jobs/<job_id>/jd.md, and emits job.discovered events.

Prints new job_ids to stdout, one per line, then the terse status line.
"""
from __future__ import annotations

import importlib
import json
import os
import sys
from datetime import datetime, timezone, timedelta

import yaml

_REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
_SCRIPTS = os.path.join(_REPO, "scripts")
_FETCHERS = os.path.join(_REPO, "scripts", "fetchers")

# Ensure scripts/ and scripts/fetchers/ are importable.
for p in (_SCRIPTS, _FETCHERS):
    if p not in sys.path:
        sys.path.insert(0, p)

from job_id import make_job_id  # noqa: E402
from emit_event import emit as emit_event  # noqa: E402


def load_yaml(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def existing_job_dirs(jobs_dir: str) -> set[str]:
    if not os.path.isdir(jobs_dir):
        return set()
    return set(os.listdir(jobs_dir))


def freshness_cutoff(max_age_hours: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=max_age_hours)


def parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S+00:00",
                "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(s[:26], fmt[:len(fmt)])
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    # Try dateutil if available
    try:
        from dateutil import parser as dup
        return dup.parse(s)
    except Exception:
        pass
    return None


def load_fetcher(board: str):
    spec = importlib.util.spec_from_file_location(
        board, os.path.join(_FETCHERS, f"{board}.py"))
    mod = importlib.util.module_from_spec(spec)
    # make sure the fetchers package path is set so relative imports work
    sys.modules[board] = mod
    spec.loader.exec_module(mod)
    return mod


def write_jd(job_dir: str, posting) -> None:
    os.makedirs(job_dir, exist_ok=True)
    jd_path = os.path.join(job_dir, "jd.md")
    frontmatter = (
        "---\n"
        f"url: {posting.url}\n"
        f"company: {posting.company}\n"
        f"role: {posting.title}\n"
        f"location: {posting.location}\n"
        f"posted_at: {posting.posted_at}\n"
        f"source: {posting.source}\n"
        "---\n\n"
    )
    with open(jd_path, "w", encoding="utf-8") as fh:
        fh.write(frontmatter)
        fh.write(posting.raw_text or "")


def main() -> int:
    targets_path = os.path.join(_REPO, "sources", "search_targets.yaml")
    if not os.path.isfile(targets_path):
        print("WARNING: sources/search_targets.yaml missing — nothing to do.",
              file=sys.stderr)
        print("OK job-scout n/a")
        return 0

    config = load_yaml(targets_path)
    max_age_hours = int(config.get("max_age_hours") or 24)
    targets = config.get("targets") or []
    if not targets:
        print("WARNING: no targets in search_targets.yaml", file=sys.stderr)
        print("OK job-scout n/a")
        return 0

    cutoff = freshness_cutoff(max_age_hours)
    jobs_dir = os.path.join(_REPO, "data", "jobs")
    existing = existing_job_dirs(jobs_dir)

    new_ids: list[str] = []

    for source in targets:
        board = source.get("board", "").strip()
        if not board:
            continue

        # Load fetcher module
        fetcher_path = os.path.join(_FETCHERS, f"{board}.py")
        if not os.path.isfile(fetcher_path):
            print(f"WARNING: no fetcher for board={board!r}", file=sys.stderr)
            continue

        try:
            import importlib.util as _ilu
            spec = _ilu.spec_from_file_location(f"fetcher_{board}", fetcher_path)
            mod = _ilu.module_from_spec(spec)
            spec.loader.exec_module(mod)
            postings = mod.fetch(source)
        except Exception as exc:
            print(f"ERROR fetching {board}/{source.get('company')}: {exc}",
                  file=sys.stderr)
            continue

        for posting in postings:
            # Freshness gate
            dt = parse_dt(posting.posted_at)
            if dt is None:
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt < cutoff:
                continue

            # Compute job_id
            job_id = make_job_id(posting.company, posting.title, url=posting.url)

            # Dedupe gate
            if job_id in existing:
                continue

            # Write jd.md
            job_dir = os.path.join(jobs_dir, job_id)
            write_jd(job_dir, posting)

            # Emit event
            try:
                emit_event("job.discovered", job_id=job_id)
            except Exception as exc:
                print(f"WARNING: emit_event failed for {job_id}: {exc}",
                      file=sys.stderr)

            existing.add(job_id)
            new_ids.append(job_id)
            print(f"NEW: {job_id}", file=sys.stderr)

    # Output
    print(json.dumps(new_ids))
    print("OK job-scout n/a")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
