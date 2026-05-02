---
name: find-jobs
description: Discovers new job postings from configured boards, parses each JD into structured JSON, and scores it against the user's profile. Use when the user runs /find-jobs, when /jobs-cycle starts, or when the user asks "any new jobs" / "scan for postings". Stops after scoring; does not tailor resumes.
allowed-tools: Read, Write, Bash, Task
---

# find-jobs

## Args

None.

## Preconditions

1. `sources/search_targets.yaml` exists and has at least one entry.
2. `profile/skills.yaml`, `profile/preferences.yaml` exist.
3. `data/index.json` may or may not exist; the discovery step writes the directory regardless.

## Procedure

1. Invoke discovery: `Task(job-scout)`. Capture the list of new `job_id`s it returns. If empty, print `OK find-jobs n/a` and stop.
2. For each new `job_id`, in parallel (max 4 concurrent):
   a. `Task(jd-reviewer)` with the `job_id` — produces `data/jobs/<job_id>/jd.parsed.json`.
   b. After `jd-reviewer` finishes for this job, `Task(fit-scorer)` — produces `data/jobs/<job_id>/score.json`.
3. The PostToolUse hook on `data/jobs/*/score.json` triggers `scripts/reindex.py` and `scripts/emit_event.py job.scored` automatically; do not call them by hand.
4. Print a short summary (count of new jobs, count scored at or above `preferences.score_threshold`).
5. Print the final status line: `OK find-jobs n/a`.

## Output line

`OK find-jobs n/a`

## Failure modes

- `job-scout` returns zero new jobs: print `OK find-jobs n/a` and stop. Not an error.
- `jd-reviewer` writes `_error` for a job: still proceed to `fit-scorer`; the scorer will emit `composite: 0, verdict: skip` and the orchestrator will skip it downstream.
- `fit-scorer` crashes for one job: log the failure, continue with the others, do not abort the whole run.
- `sources/search_targets.yaml` missing: refuse to run with a clear error pointing at the file.

## Stop condition

Stop after every new job has a `score.json`. Do not call `/tailor-resume` or `/apply-to-job` from inside this skill — `/jobs-cycle` does that based on the verdict.
