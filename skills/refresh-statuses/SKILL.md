---
name: refresh-statuses
description: Refreshes the status of every open application by driving portal scripts and (optionally) Gmail. Use when the user runs /refresh-statuses, on the daily 09:00 schedule, or when the user asks "any status updates" / "what's new with my apps".
allowed-tools: Read, Write, Bash, Task
---

# refresh-statuses

## Args

None.

## Preconditions

1. `data/tracker.jsonl` exists.
2. `scripts/tracker.py` is runnable.
3. (Optional) For email updates, `profile/preferences.yaml: gmail_enabled: true` and the Gmail MCP is authenticated.

## Procedure

1. Read open rows: `python scripts/tracker.py open`. The script returns one JSON line per row whose status is in `prepared|submitted|screen|onsite`.
2. Group rows by portal type, inferred from `portal_url` host (`greenhouse.io`, `lever.co`, `ashbyhq.com`, `mailto:` / email, `other`).
3. Spawn one `Task(status-tracker)` per portal-type group, in parallel (max 4 concurrent). Pass each group as the inputs list. The agent will:
   - Drive the matching `scripts/portals/<company>.py status` for each ATS row.
   - Fall back to `browser-use` on Playwright drift (read-only) and log to `data/portal_drift.jsonl`.
   - Use `mcp__claude_ai_Gmail__*` for email rows when `gmail_enabled` is true.
   - Append updated rows via `python scripts/tracker.py append <job_id> status=<x> last_checked=<iso>`.
4. The PostToolUse hook on `data/tracker.jsonl` triggers `reindex.py` and `emit_event.py job.status_changed` automatically.
5. Print a short summary (rows checked, rows whose status changed, rows that drifted), then the status line `OK refresh-statuses n/a`.

## Output line

`OK refresh-statuses n/a`

## Failure modes

- `tracker.py open` returns zero rows: print `OK refresh-statuses n/a` and stop. Not an error.
- One portal group fails entirely (e.g. greenhouse is down): leave its rows unchanged, log to stderr, do not bump `last_checked` for those rows, continue with the other groups.
- Gmail MCP unauthenticated while `gmail_enabled: true`: print a one-line warning, skip email rows, continue.

## Stop condition

Stop after every open row has been visited (or explicitly skipped) and tracker appends are complete. Do not draft follow-ups, do not advance any application's stage on the user's behalf.
