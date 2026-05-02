#!/usr/bin/env python3
"""Quick CLI recall over ``data/index.json``.

Tokens (whitespace-separated):
    bare-token        substring match against company OR any tag
    status:<x>        exact status filter
    score:>N          composite score strictly greater than N
    score:<N          composite score strictly less than N
    last_resume       restrict output to the newest matching resume.pdf path

Output:
    ASCII table with columns: job_id  company  role  score  status

    Then for the top hit (by score desc, prepared first):

        Paths:
          resume: ...
          jd: ...
          apply: ...

Pure stdlib.
"""
from __future__ import annotations

import json
import os
import sys


_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
INDEX_JSON = os.path.join(_REPO_ROOT, "data", "index.json")


def _load_index() -> list[dict]:
    if not os.path.exists(INDEX_JSON):
        return []
    try:
        with open(INDEX_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(data, list):
        return data
    return []


def _parse_tokens(query: str):
    bare: list[str] = []
    status: str | None = None
    score_gt: int | None = None
    score_lt: int | None = None
    last_resume = False
    for tok in query.split():
        low = tok.lower()
        if low == "last_resume":
            last_resume = True
            continue
        if low.startswith("status:"):
            status = low.split(":", 1)[1]
            continue
        if low.startswith("score:>"):
            try:
                score_gt = int(low.split(">", 1)[1])
            except ValueError:
                pass
            continue
        if low.startswith("score:<"):
            try:
                score_lt = int(low.split("<", 1)[1])
            except ValueError:
                pass
            continue
        bare.append(low)
    return bare, status, score_gt, score_lt, last_resume


def _matches(row: dict, bare, status, score_gt, score_lt) -> bool:
    if status is not None and (row.get("status") or "").lower() != status:
        return False
    score = row.get("score")
    if score_gt is not None and not (isinstance(score, (int, float)) and score > score_gt):
        return False
    if score_lt is not None and not (isinstance(score, (int, float)) and score < score_lt):
        return False
    if bare:
        haystack_parts: list[str] = []
        for k in ("company", "role", "job_id", "location"):
            v = row.get(k)
            if v:
                haystack_parts.append(str(v).lower())
        for tag in row.get("tags") or []:
            haystack_parts.append(str(tag).lower())
        haystack = " ".join(haystack_parts)
        for token in bare:
            if token not in haystack:
                return False
    return True


def _format_table(rows: list[dict]) -> str:
    headers = ["job_id", "company", "role", "score", "status"]
    table = [headers]
    for r in rows:
        table.append([
            str(r.get("job_id") or ""),
            str(r.get("company") or ""),
            str(r.get("role") or ""),
            str(r.get("score") if r.get("score") is not None else ""),
            str(r.get("status") or ""),
        ])
    widths = [max(len(row[i]) for row in table) for i in range(len(headers))]
    out_lines = []
    for i, row in enumerate(table):
        out_lines.append("  ".join(cell.ljust(widths[j]) for j, cell in enumerate(row)))
        if i == 0:
            out_lines.append("  ".join("-" * widths[j] for j in range(len(headers))))
    return "\n".join(out_lines)


def _top_hit(rows: list[dict]) -> dict | None:
    if not rows:
        return None
    def key(r):
        prepared_first = 0 if r.get("status") == "prepared" else 1
        score = r.get("score") or 0
        return (prepared_first, -score)
    return sorted(rows, key=key)[0]


def recall(query: str) -> str:
    bare, status, score_gt, score_lt, last_resume = _parse_tokens(query)
    rows = [r for r in _load_index() if _matches(r, bare, status, score_gt, score_lt)]

    if last_resume:
        with_resume = [r for r in rows if (r.get("paths") or {}).get("resume_pdf")]
        if not with_resume:
            return ""
        with_resume.sort(
            key=lambda r: os.path.getmtime(
                os.path.join(_REPO_ROOT, r["paths"]["resume_pdf"])
            ) if os.path.exists(os.path.join(_REPO_ROOT, r["paths"]["resume_pdf"])) else 0,
            reverse=True,
        )
        return with_resume[0]["paths"]["resume_pdf"]

    if not rows:
        return "(no matches)"

    out = _format_table(rows)
    top = _top_hit(rows)
    if top:
        paths = top.get("paths") or {}
        out += "\n\nPaths:\n"
        out += f"  resume: {paths.get('resume_pdf') or ''}\n"
        out += f"  jd: {paths.get('jd') or ''}\n"
        out += f"  apply: {top.get('apply_url') or ''}"
    return out


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: recall.py <query>", file=sys.stderr)
        return 2
    print(recall(argv[1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
