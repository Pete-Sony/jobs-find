---
description: Full discovery -> score -> tailor -> ready -> status-refresh cycle
allowed-tools: Read, Write, Bash, Task, SlashCommand
---

# /jobs-cycle

End-to-end run of the job system: discover new postings, parse and score them, tailor resumes for the keepers, find referrals, log gaps, sweep recurring gaps for guides, refresh the status of every open application, and write a digest.

This command is the single orchestrator entry point. The schedule (`jobs-discover`, every 12h) calls it. The user can also call it interactively. It is safe to run repeatedly — every step dedupes on disk.

## Preconditions

- `profile/preferences.yaml` exists with `score_threshold` (default 70).
- `sources/search_targets.yaml` has at least one entry.
- `scripts/print_digest.py`, `scripts/tracker.py`, `scripts/gap_log.py`, `scripts/render_resume.py`, `scripts/reindex.py` are runnable.

## Executable plan

```
1. /find-jobs
   -> NEW = list of newly-discovered job_ids that now have score.json
   -> if NEW is empty: continue to step 6 (still refresh statuses + write digest)

2. companies_seen = unique(jd.md.company for job_id in NEW)

3. for company in companies_seen:
     /company-research <company>
     # No-op if data/company_research/<slug>/dossier.md mtime < 30d.
     # Owned by the company-research workstream; do not duplicate its logic here.

4. THRESHOLD = profile/preferences.yaml: score_threshold (default 70)
   for job_id in NEW (parallel, max 4 concurrent):
     read data/jobs/<job_id>/score.json
     if score.composite < THRESHOLD:
       continue
     if score.verdict == "skip":
       continue

     /tailor-resume <job_id>
       # Task(resume-tailor) -> resume.json + gaps.json + any data/fake_projects/<slug>/PLAN.md
       # python scripts/render_resume.py <job_id> -> resume.pdf (ATS-validated)

     Task(referral-finder) for <job_id>
       # writes data/referrals/<job_id>.json

     for gap in data/jobs/<job_id>/gaps.json:
       python scripts/gap_log.py bump <gap> --source job:<job_id>

     # Pull learn-list items from the dossier we just (maybe) refreshed:
     read data/company_research/<slug>/dossier.md
     for item in dossier.learn_list:
       python scripts/gap_log.py bump <item> --source company:<slug>

     write data/jobs/<job_id>/READY.md   # §11 template
       # If any resume.json projects[].fake == true, header reads "BUILD FIRST" not "submit now".

     python scripts/tracker.py append <job_id> status=prepared

5. Task(gap-analyst)
   # Sweeps data/gaps/gap_counts.json for topics that crossed from <3 to >=3 this run
   # and writes data/gaps/guides/<topic>.md for each.

6. /refresh-statuses
   # Updates last_checked + status for every open tracker row.

7. python scripts/print_digest.py > data/digests/<YYYY-MM-DD-HH>.md
   # One-screen summary of what just happened.
```

## Concurrency notes

- Step 4 fans out per `job_id`. Cap at **4 concurrent agents**; jobs share no mutable state beyond append-only logs (`tracker.jsonl`, `gap_counts.json` via `gap_log.py`, `events.jsonl` via `emit_event.py`).
- Within a single job, `Task(resume-tailor)` and `Task(referral-finder)` run in parallel; the renderer (`render_resume.py`) runs after `resume-tailor` returns.
- Step 6 (`/refresh-statuses`) runs after step 5 because the gap-analyst's writes do not affect tracker state.
- The PostToolUse hooks on `score.json`, `READY.md`, `resume.pdf`, `tracker.jsonl`, and `gaps.json` handle reindex + event emission; never call `reindex.py` or `emit_event.py` from inside this command.

## Branching rules

- `if NEW is empty after step 1`: skip steps 2-5; still run step 6 (status refresh) and step 7 (digest).
- `if score.composite < THRESHOLD or score.verdict == "skip"` for a job: skip the whole step-4 body for that job. Do not write `READY.md`. Do not append a tracker row.
- `if data/jobs/<job_id>/render_error.md` exists after the renderer: do not write `READY.md`, do not append a tracker row, surface the error path in the digest.
- `if no dossier exists for a company` after step 3 (research workstream returned an empty dossier): step 4's "for item in dossier.learn_list" loop iterates over zero items. Continue.

## Output

- Per-job artifacts in `data/jobs/<job_id>/` (jd.md, jd.parsed.json, score.json, resume.{json,md,pdf}, gaps.json, READY.md).
- Per-company dossier in `data/company_research/<slug>/dossier.md`.
- Per-job referrals in `data/referrals/<job_id>.json`.
- Per-cycle digest at `data/digests/<YYYY-MM-DD-HH>.md`.
- Append-only updates to `data/tracker.jsonl`, `data/events.jsonl`, `data/gaps/gap_counts.json`, plus any new `data/gaps/guides/<topic>.md`.

## Hard rules

- Never invoke `apply-bot` (auto-apply is disabled in v1).
- Never write `data/index.json` directly — only `reindex.py` does that, via the PostToolUse hook.
- Never edit `data/tracker.jsonl` by hand — only via `scripts/tracker.py append`.
- Never append to `data/events.jsonl` by hand — only via `scripts/emit_event.py` (and most events are emitted by hooks, not by this command).
- If any prepared job has a `fake == true` project entry, `READY.md` must say "BUILD FIRST" — do not paper over the gate to make the digest tidier.

## Final status line

`OK jobs-cycle n/a`
