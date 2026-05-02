#!/usr/bin/env python3
"""Rebuild ``data/index.json`` and ``data/index.md`` from per-job artifacts.

Inputs:
    - ``data/jobs/*/score.json``       (composite + factors)
    - ``data/jobs/*/jd.md``            (YAML frontmatter: company/role/location/url/...)
    - ``data/tracker.jsonl``           (latest row per job_id)
    - ``data/jobs/*/gaps.json``        (optional; surfaces gaps[] / fake_projects[])
    - ``data/jobs/*/resume.json``      (optional; surfaces fake_projects[])

Outputs (atomic via tmp + os.rename):
    - ``data/index.json`` (array of objects matching §9.8(a))
    - ``data/index.md``   (sorted: status==prepared first, then composite desc)

Side effects:
    - ``data/latest_resume.pdf`` symlink -> newest ``data/jobs/*/resume.pdf``
    - ``data/latest_ready.md``  symlink -> newest ``data/jobs/*/READY.md``

Pure stdlib. Frontmatter parsing handles the simple ``key: value`` form
without requiring PyYAML.
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
from datetime import datetime, timezone


_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
DATA_DIR = os.path.join(_REPO_ROOT, "data")
JOBS_DIR = os.path.join(DATA_DIR, "jobs")
TRACKER_PATH = os.path.join(DATA_DIR, "tracker.jsonl")
INDEX_JSON = os.path.join(DATA_DIR, "index.json")
INDEX_MD = os.path.join(DATA_DIR, "index.md")
LATEST_RESUME = os.path.join(DATA_DIR, "latest_resume.pdf")
LATEST_READY = os.path.join(DATA_DIR, "latest_ready.md")


# --- frontmatter parsing -----------------------------------------------------

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_KV_RE = re.compile(r"^([A-Za-z_][\w\-]*)\s*:\s*(.*)$")


def _parse_frontmatter(text: str) -> dict:
    """Tiny YAML-subset parser: ``key: value`` and ``key: [a, b, c]``.

    Strings are unquoted; ``"a"`` and ``'a'`` are stripped. Arrays use
    bracket form. Anything more exotic should switch to PyYAML; the JD
    frontmatter we control is always simple.
    """
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}
    out: dict = {}
    for line in m.group(1).splitlines():
        line = line.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        km = _KV_RE.match(line)
        if not km:
            continue
        key = km.group(1)
        raw = km.group(2).strip()
        out[key] = _coerce_yaml_scalar(raw)
    return out


def _coerce_yaml_scalar(raw: str):
    if raw == "":
        return ""
    if raw.startswith("[") and raw.endswith("]"):
        inner = raw[1:-1].strip()
        if not inner:
            return []
        return [_coerce_yaml_scalar(x.strip()) for x in inner.split(",")]
    if (raw.startswith('"') and raw.endswith('"')) or (raw.startswith("'") and raw.endswith("'")):
        return raw[1:-1]
    low = raw.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none", "~"):
        return None
    try:
        if raw.lstrip("-").isdigit():
            return int(raw)
    except ValueError:
        pass
    return raw


# --- tracker -----------------------------------------------------------------


def _latest_tracker_rows() -> dict[str, dict]:
    rows: dict[str, dict] = {}
    if not os.path.exists(TRACKER_PATH):
        return rows
    with open(TRACKER_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            jid = row.get("job_id")
            if jid:
                rows[jid] = row
    return rows


# --- per-job assembly --------------------------------------------------------


def _path_if_exists(p: str) -> str | None:
    return os.path.relpath(p, _REPO_ROOT) if os.path.exists(p) else None


def _read_json(p: str) -> dict | None:
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _read_text(p: str) -> str | None:
    try:
        with open(p, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _isoformat(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_row(job_dir: str, tracker_rows: dict[str, dict]) -> dict | None:
    job_id = os.path.basename(job_dir.rstrip(os.sep))
    score_path = os.path.join(job_dir, "score.json")
    score_data = _read_json(score_path)
    if score_data is None:
        return None

    jd_path = os.path.join(job_dir, "jd.md")
    jd_text = _read_text(jd_path) or ""
    fm = _parse_frontmatter(jd_text)

    resume_json_path = os.path.join(job_dir, "resume.json")
    gaps_path = os.path.join(job_dir, "gaps.json")
    resume_pdf_path = os.path.join(job_dir, "resume.pdf")
    resume_md_path = os.path.join(job_dir, "resume.md")
    parsed_jd_path = os.path.join(job_dir, "jd.parsed.json")
    ready_path = os.path.join(job_dir, "READY.md")

    resume_data = _read_json(resume_json_path) or {}
    gaps_data = _read_json(gaps_path) or {}

    fake_projects = []
    for proj in (resume_data.get("projects") or []):
        if isinstance(proj, dict) and proj.get("fake"):
            fake_projects.append(proj.get("name") or proj.get("slug") or "fake")

    gaps_list = gaps_data.get("gaps") or []

    factors = score_data.get("factors") or {}
    factor_scores = {}
    for k, v in factors.items():
        if isinstance(v, dict) and "score" in v:
            factor_scores[k] = v["score"]
        else:
            factor_scores[k] = v

    company_slug = None
    company = fm.get("company")
    if company:
        # cheap inline slugify to avoid sys.path gymnastics
        s = re.sub(r"[^a-z0-9]+", "-", str(company).lower()).strip("-")
        company_slug = s
    dossier_path = None
    if company_slug:
        candidate = os.path.join(DATA_DIR, "company_research", company_slug, "dossier.md")
        if os.path.exists(candidate):
            dossier_path = os.path.relpath(candidate, _REPO_ROOT)

    tracker = tracker_rows.get(job_id) or {}
    status = tracker.get("status") or "discovered"

    discovered_at = None
    if os.path.exists(jd_path):
        try:
            discovered_at = _isoformat(os.path.getmtime(jd_path))
        except OSError:
            discovered_at = None
    updated_at = None
    try:
        updated_at = _isoformat(os.path.getmtime(score_path))
    except OSError:
        updated_at = None

    row = {
        "job_id": job_id,
        "company": company,
        "role": fm.get("role") or fm.get("title"),
        "location": fm.get("location"),
        "score": score_data.get("composite"),
        "score_factors": factor_scores,
        "status": status,
        "tags": fm.get("tags") or [],
        "paths": {
            "jd": _path_if_exists(jd_path),
            "parsed_jd": _path_if_exists(parsed_jd_path),
            "resume_pdf": _path_if_exists(resume_pdf_path),
            "resume_md": _path_if_exists(resume_md_path),
            "ready": _path_if_exists(ready_path),
            "referrals": _path_if_exists(os.path.join(DATA_DIR, "referrals", f"{job_id}.json")),
            "dossier": dossier_path,
        },
        "apply_url": fm.get("url") or tracker.get("portal_url"),
        "discovered_at": discovered_at,
        "updated_at": updated_at,
        "fake_projects": fake_projects,
        "gaps": gaps_list,
    }
    return row


# --- index writers -----------------------------------------------------------


def _atomic_write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _render_md(rows: list[dict]) -> str:
    def sort_key(r: dict):
        prepared_first = 0 if r.get("status") == "prepared" else 1
        score = r.get("score") or 0
        return (prepared_first, -score, r.get("job_id") or "")

    sorted_rows = sorted(rows, key=sort_key)
    lines = ["# Jobs index", ""]
    lines.append("| status | score | company | role | location | job_id |")
    lines.append("|---|---|---|---|---|---|")
    for r in sorted_rows:
        lines.append(
            f"| {r.get('status') or ''} | {r.get('score') if r.get('score') is not None else ''} "
            f"| {r.get('company') or ''} | {r.get('role') or ''} "
            f"| {r.get('location') or ''} | {r.get('job_id')} |"
        )
    lines.append("")
    return "\n".join(lines)


# --- symlink updates ---------------------------------------------------------


def _newest(glob_pattern: str) -> str | None:
    candidates = glob.glob(glob_pattern)
    if not candidates:
        return None
    candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return candidates[0]


def _update_symlink(link_path: str, target_abs: str | None) -> None:
    # Remove an existing link/file at link_path if present.
    if os.path.islink(link_path) or os.path.exists(link_path):
        try:
            os.remove(link_path)
        except OSError:
            return
    if target_abs is None:
        return
    # Use a path relative to the link's directory for portability.
    rel = os.path.relpath(target_abs, os.path.dirname(link_path))
    try:
        os.symlink(rel, link_path)
    except OSError:
        # Symlink not supported (e.g. some Windows configs); skip silently.
        pass


def reindex() -> dict:
    os.makedirs(JOBS_DIR, exist_ok=True)
    tracker_rows = _latest_tracker_rows()
    rows: list[dict] = []
    for job_dir in sorted(glob.glob(os.path.join(JOBS_DIR, "*"))):
        if not os.path.isdir(job_dir):
            continue
        row = _build_row(job_dir, tracker_rows)
        if row is not None:
            rows.append(row)

    rows_sorted = sorted(rows, key=lambda r: r.get("job_id") or "")
    _atomic_write(INDEX_JSON, json.dumps(rows_sorted, indent=2, ensure_ascii=False) + "\n")
    _atomic_write(INDEX_MD, _render_md(rows))

    _update_symlink(LATEST_RESUME, _newest(os.path.join(JOBS_DIR, "*", "resume.pdf")))
    _update_symlink(LATEST_READY, _newest(os.path.join(JOBS_DIR, "*", "READY.md")))

    return {"jobs": len(rows_sorted), "index_json": INDEX_JSON, "index_md": INDEX_MD}


def main(argv: list[str]) -> int:
    summary = reindex()
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
