#!/usr/bin/env python3
"""Auto-apply policy gate (per PLAN.md §9.5).

v1: DISABLED. The very first gate (`enabled` flag in
``profile/auto_apply.yaml``) returns ``manual`` for every job until that
flag is flipped to true after milestone 12 has been stable for >=2 weeks.

CLI:
    python scripts/auto_apply.py decide <job_id>
        Prints "auto" or "manual" and exits 0.
        On hard error (unreadable yaml etc.), exits 1.

Library:
    decide(job_id, *, config_path=None) -> tuple[str, str]
        Returns ``(decision, reason)`` where decision in {"auto","manual"}.

Stdlib + pyyaml. Falls back to a minimal inline YAML parser if pyyaml is
unavailable so the gate is self-contained.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone


_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
_DEFAULT_CONFIG = os.path.join(_REPO_ROOT, "profile", "auto_apply.yaml")
_TRACKER_PATH = os.path.join(_REPO_ROOT, "data", "tracker.jsonl")
_INDEX_JSON = os.path.join(_REPO_ROOT, "data", "index.json")


# ---------------------------------------------------------------------------
# YAML loading (pyyaml first, tiny inline fallback otherwise).
# ---------------------------------------------------------------------------

def _load_yaml(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(text)
        if not isinstance(data, dict):
            return {}
        return data
    except ImportError:
        return _tiny_yaml(text)


def _coerce_scalar(raw: str):
    s = raw.strip()
    if s == "":
        return ""
    # quoted strings
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    low = s.lower()
    if low in ("true", "yes"):
        return True
    if low in ("false", "no"):
        return False
    if low in ("null", "none", "~"):
        return None
    # numbers
    if re.fullmatch(r"-?\d+", s):
        try:
            return int(s)
        except ValueError:
            pass
    if re.fullmatch(r"-?\d+\.\d+", s):
        try:
            return float(s)
        except ValueError:
            pass
    return s


def _tiny_yaml(text: str) -> dict:
    """Parse the limited shape of ``auto_apply.yaml``.

    Handles: top-level scalars, ``key: []`` empty lists, and a top-level
    ``companies:`` list whose items are ``- key: val`` blocks containing
    scalars or inline ``[a, b]`` lists.
    """
    result: dict = {}
    lines = text.splitlines()
    i = 0
    n = len(lines)
    while i < n:
        raw = lines[i]
        # strip inline comment outside quotes (best-effort)
        line = _strip_comment(raw)
        if not line.strip():
            i += 1
            continue
        # Determine indent (top-level only here)
        if line[0] in (" ", "\t"):
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue
        key, _, after = line.partition(":")
        key = key.strip()
        rest = after.strip()
        if rest == "":
            # could be a block list (e.g., companies:)
            items, consumed = _parse_block_list(lines, i + 1)
            if items is not None:
                result[key] = items
                i = i + 1 + consumed
                continue
            result[key] = None
            i += 1
            continue
        if rest.startswith("[") and rest.endswith("]"):
            result[key] = _parse_inline_list(rest)
            i += 1
            continue
        result[key] = _coerce_scalar(rest)
        i += 1
    return result


def _strip_comment(line: str) -> str:
    out_chars = []
    in_single = False
    in_double = False
    for ch in line:
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            break
        out_chars.append(ch)
    return "".join(out_chars).rstrip()


def _parse_inline_list(s: str) -> list:
    inner = s.strip()[1:-1].strip()
    if not inner:
        return []
    parts = [p.strip() for p in inner.split(",")]
    return [_coerce_scalar(p) for p in parts if p != ""]


def _parse_block_list(lines: list[str], start: int):
    """Parse a block list starting at ``lines[start]``.

    Returns ``(items, consumed)`` if a list is found, else ``(None, 0)``.
    """
    items: list = []
    i = start
    n = len(lines)
    consumed = 0
    while i < n:
        raw = lines[i]
        line = _strip_comment(raw)
        if not line.strip():
            i += 1
            consumed += 1
            continue
        # End of block: dedent to column 0
        if line[0] not in (" ", "\t"):
            break
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if not stripped.startswith("- "):
            # Not a list item — abort
            if not items:
                return None, 0
            break
        item_first = stripped[2:].strip()
        item: dict = {}
        if ":" in item_first:
            k, _, v = item_first.partition(":")
            k = k.strip()
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                item[k] = _parse_inline_list(v)
            elif v == "":
                item[k] = None
            else:
                item[k] = _coerce_scalar(v)
        i += 1
        consumed += 1
        # Consume continuation lines for this list item: indented deeper than '- '
        cont_indent = indent + 2
        while i < n:
            cline = _strip_comment(lines[i])
            if not cline.strip():
                i += 1
                consumed += 1
                continue
            if cline[0] not in (" ", "\t"):
                break
            cstripped = cline.lstrip()
            cindent = len(cline) - len(cstripped)
            if cindent < cont_indent:
                break
            if cstripped.startswith("- "):
                break
            if ":" not in cstripped:
                i += 1
                consumed += 1
                continue
            k, _, v = cstripped.partition(":")
            k = k.strip()
            v = v.strip()
            if v.startswith("[") and v.endswith("]"):
                item[k] = _parse_inline_list(v)
            elif v == "":
                item[k] = None
            else:
                item[k] = _coerce_scalar(v)
            i += 1
            consumed += 1
        items.append(item)
    return items, consumed


# ---------------------------------------------------------------------------
# Helpers for resolving job-specific data.
# ---------------------------------------------------------------------------

def _read_jd_frontmatter(job_id: str) -> dict:
    path = os.path.join(_REPO_ROOT, "data", "jobs", job_id, "jd.md")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return {}
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    fm_text = text[3:end].strip("\n")
    out: dict = {}
    for line in fm_text.splitlines():
        line = _strip_comment(line)
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        out[k.strip()] = _coerce_scalar(v.strip())
    return out


def _index_row(job_id: str) -> dict | None:
    if not os.path.exists(_INDEX_JSON):
        return None
    try:
        with open(_INDEX_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, list):
        return None
    for row in data:
        if isinstance(row, dict) and row.get("job_id") == job_id:
            return row
    return None


def _resolve_company(job_id: str) -> str | None:
    fm = _read_jd_frontmatter(job_id)
    company = fm.get("company") if isinstance(fm, dict) else None
    if company:
        return str(company)
    row = _index_row(job_id)
    if row and row.get("company"):
        return str(row["company"])
    return None


def _resolve_source(job_id: str) -> str | None:
    fm = _read_jd_frontmatter(job_id)
    if isinstance(fm, dict) and fm.get("source"):
        return str(fm["source"])
    row = _index_row(job_id)
    if row:
        # source is not in §9.8 schema; check both common locations
        if row.get("source"):
            return str(row["source"])
        paths = row.get("paths") or {}
        if isinstance(paths, dict) and paths.get("source"):
            return str(paths["source"])
    return None


def _company_slug(company: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-")
    return s or "company"


def _match_company(company: str, entries: list) -> dict | None:
    if not isinstance(entries, list):
        return None
    for e in entries:
        if not isinstance(e, dict):
            continue
        name = e.get("name")
        if name and isinstance(name, str) and name.strip().lower() == company.strip().lower():
            return e
        pattern = e.get("match")
        if pattern and isinstance(pattern, str):
            try:
                if re.search(pattern, company):
                    return e
            except re.error:
                continue
    return None


def _today_utc_date() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _count_auto_applied_today() -> int:
    if not os.path.exists(_TRACKER_PATH):
        return 0
    today = _today_utc_date()
    count = 0
    try:
        with open(_TRACKER_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not row.get("auto_applied"):
                    continue
                applied_at = row.get("applied_at")
                if isinstance(applied_at, str) and applied_at.startswith(today):
                    count += 1
    except OSError:
        return 0
    return count


def _read_score(job_id: str) -> dict | None:
    path = os.path.join(_REPO_ROOT, "data", "jobs", job_id, "score.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _read_resume(job_id: str) -> dict | None:
    path = os.path.join(_REPO_ROOT, "data", "jobs", job_id, "resume.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _read_gaps(job_id: str) -> list | None:
    path = os.path.join(_REPO_ROOT, "data", "jobs", job_id, "gaps.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(data, dict):
        gaps = data.get("gaps")
        if isinstance(gaps, list):
            return gaps
        return []
    if isinstance(data, list):
        return data
    return []


# ---------------------------------------------------------------------------
# Decision function.
# ---------------------------------------------------------------------------

def decide(job_id: str, *, config_path: str | None = None) -> tuple[str, str]:
    """Apply the §9.5 gates in order and return (decision, reason)."""
    cfg_path = config_path or _DEFAULT_CONFIG
    if not os.path.exists(cfg_path):
        return ("manual", "auto-apply config missing")
    try:
        cfg = _load_yaml(cfg_path)
    except OSError as e:
        raise SystemExit(f"could not read config {cfg_path}: {e}")
    if not isinstance(cfg, dict):
        cfg = {}

    # 1. global enable gate
    if not cfg.get("enabled"):
        return ("manual", "auto-apply globally disabled")

    # 2. score.json present
    score = _read_score(job_id)
    if score is None:
        return ("manual", "no score.json")

    # 3. company allowlist
    company = _resolve_company(job_id)
    if not company:
        return ("manual", "company unknown")
    entry = _match_company(company, cfg.get("companies") or [])
    if entry is None:
        return ("manual", "company not in allowlist")

    # 4. composite >= threshold
    threshold = cfg.get("auto_threshold", 80)
    composite = score.get("composite")
    if not isinstance(composite, (int, float)) or composite < threshold:
        return ("manual", f"composite {composite} < threshold {threshold}")

    # 5. fake projects gate
    if cfg.get("require_no_fake_projects", True):
        resume = _read_resume(job_id) or {}
        for proj in resume.get("projects") or []:
            if isinstance(proj, dict) and proj.get("fake") is True:
                return ("manual", "resume references fake projects")

    # 6. gaps gate
    if cfg.get("require_no_gaps", False):
        gaps = _read_gaps(job_id)
        if gaps:
            return ("manual", "open gaps recorded")

    # 7. portal type matches entry
    source = _resolve_source(job_id)
    portals = entry.get("portals") if isinstance(entry, dict) else None
    if not source:
        return ("manual", "job source unknown")
    if not isinstance(portals, list) or source not in portals:
        return ("manual", f"source {source!r} not in company portals")

    # 8. portal script exists
    slug = _company_slug(company)
    portal_script = os.path.join(_REPO_ROOT, "scripts", "portals", f"{slug}.py")
    if not os.path.exists(portal_script):
        return ("manual", f"portal script {slug}.py missing")

    # 9. daily cap
    daily_cap = cfg.get("daily_cap", 5)
    if isinstance(daily_cap, int) and _count_auto_applied_today() >= daily_cap:
        return ("manual", "daily cap reached")

    # 10. all gates passed
    return ("auto", "all gates passed")


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="auto_apply.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("decide", help="decide auto vs manual for a job")
    d.add_argument("job_id")
    d.add_argument("--config", default=None, help="path to auto_apply.yaml")
    args = p.parse_args(argv[1:])
    if args.cmd == "decide":
        try:
            decision, _reason = decide(args.job_id, config_path=args.config)
        except SystemExit:
            raise
        except Exception as e:  # hard error
            print(f"error: {e}", file=sys.stderr)
            return 1
        print(decision)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
