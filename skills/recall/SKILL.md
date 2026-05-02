---
name: recall
description: Searches the local job index by company, tag, status, or score. Use when the user runs /recall <query>, asks "what stripe jobs do I have" / "show me prepared apps" / "anything scored above 80" / "where's my last resume". Read-only; never tailors or applies.
allowed-tools: Read, Write, Bash, Task
---

# recall

## Args

- `<query>` (required) — free-form query string. Token grammar:
  - Bare token: company OR tag substring match.
  - `status:<x>` — filter by status (`prepared|submitted|screen|onsite|offer|rejected|ghosted|archived`).
  - `score:>N` / `score:<N` — numeric filter on composite score.
  - `last_resume` — return only the most recent matching `resume.pdf` path.

## Preconditions

1. `data/index.json` exists. If not (fresh repo), suggest the user run `/find-jobs` first.
2. `scripts/recall.py` is runnable.

## Procedure

1. Shell out: `python scripts/recall.py "<query>"`. The script reads `data/index.json` (kept fresh by the `reindex.py` PostToolUse hook) and prints a table.
2. Pipe the script's stdout straight to the user. The script's own output already contains:
   - A table with `job_id  company  role  score  status  paths…`.
   - A trailing `\n\nPaths:\n  resume: …\n  jd: …\n  apply: …` block for the top hit.
3. Print the status line `OK recall n/a`.

Do not re-implement the query language inside this skill — the script is the single source of truth.

## Output line

`OK recall n/a`

## Failure modes

- `data/index.json` missing: print "no index yet, run /find-jobs first" and exit cleanly.
- `recall.py` returns zero rows: print "no matches" and exit cleanly.
- Query has invalid tokens (e.g. `score:foo`): the script exits non-zero with a usage hint; surface the hint verbatim.

## Stop condition

Stop after the script's output is printed. Recall is read-only — never trigger any other agent or modify any file.
