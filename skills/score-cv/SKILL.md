---
name: score-cv
description: Re-scores a single job against the user's profile without re-discovering or re-tailoring. Use when the user runs /score-cv <job_id>, when preferences/skills change and a stale score should be refreshed, or when the user asks "rescore <job_id>" / "would I be a fit for <job>".
allowed-tools: Read, Write, Bash, Task
---

# score-cv

## Args

- `<job_id>` (required) — must correspond to an existing `data/jobs/<job_id>/` directory with at least `jd.parsed.json`.

## Preconditions

1. `data/jobs/<job_id>/jd.parsed.json` exists. If only `jd.md` exists, ask the user to run `/find-jobs` (or `Task(jd-reviewer)` for this single id) first.
2. `profile/skills.yaml`, `profile/projects.yaml`, `profile/master_resume.md`, `profile/preferences.yaml` exist.

## Procedure

1. `Task(fit-scorer)` with the `job_id`. The agent reads `jd.parsed.json` plus profile files and writes `data/jobs/<job_id>/score.json`.
2. The PostToolUse hook on `data/jobs/*/score.json` triggers `reindex.py` and `emit_event.py job.scored` automatically.
3. Print the new composite score and verdict, then the status line `OK score-cv <job_id>`.

## Output line

`OK score-cv <job_id>`

## Failure modes

- `jd.parsed.json` missing: print a one-line message telling the user to run `/find-jobs` (or to `Task(jd-reviewer)` directly) and exit without invoking `fit-scorer`.
- `fit-scorer` writes `composite: 0`: surface the rationale; the verdict will be `skip`.

## Stop condition

Stop after `score.json` is written. Do not tailor, do not prep — those are `/tailor-resume` and `/apply-to-job`.
