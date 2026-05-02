---
name: apply-to-job
description: Prepares one job for application — tailors the resume, finds referrals, renders the PDF, and writes READY.md. Use when the user runs /apply-to-job <job_id> or asks "prep <company>" / "get me ready for <job>". Does NOT submit; auto-apply is disabled in v1.
allowed-tools: Read, Write, Bash, Task
---

# apply-to-job

## Args

- `<job_id>` (required) — must correspond to an existing `data/jobs/<job_id>/` directory with at least `jd.md` and `score.json`.
- `--reuse` (optional) — skip resume tailoring if a fresh `resume.pdf` already exists.

## Preconditions

1. `data/jobs/<job_id>/jd.md` and `data/jobs/<job_id>/score.json` exist.
2. `profile/master_resume.md`, `profile/projects.yaml`, `profile/skills.yaml`, `profile/preferences.yaml` exist.
3. `typst` is available on PATH (the renderer needs it).

## Procedure

1. Read `data/jobs/<job_id>/score.json`. Surface the composite score in the run header.
2. Tailor + referrals branch:
   - If `--reuse` was passed AND `data/jobs/<job_id>/resume.pdf` exists AND its mtime is newer than `profile/master_resume.md`: skip the tailor step, only re-render referrals if `data/referrals/<job_id>.json` is missing.
   - Otherwise run in parallel: `Task(resume-tailor)` and `Task(referral-finder)`. Both take the `job_id`.
3. Render the PDF: `python scripts/render_resume.py <job_id>`. The renderer enforces the ATS validation gate (every `must_have` keyword must appear in `pdftotext` output). On failure, the script writes `data/jobs/<job_id>/render_error.md` — surface that path to the user and stop.
4. Read `data/jobs/<job_id>/resume.json` to detect any `projects[].fake == true` entries; collect their `fake_plan_path` values and `est_effort` totals from the matching `data/fake_projects/<slug>/PLAN.md`.
5. Write `data/jobs/<job_id>/READY.md` using the §11 template:
   ```markdown
   # READY — <company> — <role> (<job_id>)
   score: <composite> · prepared: <ts> · fake_projects_pending: <n>

   ## Apply URL
   <url>

   ## Resume
   data/jobs/<job_id>/resume.pdf

   ## Recommended referrers
   - <region>: <linkedin url>

   ## Answers to paste
   - visa: <profile.answers.visa>
   - comp expectation: …

   ## Gaps flagged
   - <gap> (see data/gaps/guides/<gap>.md if present)

   ## Fake projects referenced (BUILD BEFORE SEND)
   - <slug> — data/fake_projects/<slug>/PLAN.md — est <hours>h
   ```
   If `fake_projects_pending > 0`, the README header line must read `BUILD FIRST` instead of `submit now` — never tell the user to submit a fake-project resume as-is.
6. Append the prepared row to the tracker: `python scripts/tracker.py append <job_id> status=prepared resume_pdf=data/jobs/<job_id>/resume.pdf`.
7. The PostToolUse hook on `data/jobs/*/READY.md` will emit `job.ready`; do not emit it by hand.
8. Print the final status line: `OK apply-to-job <job_id>`.

## Output line

`OK apply-to-job <job_id>`

## Failure modes

- `score.json.verdict == "skip"`: refuse to prep. Print the rationale and exit with `OK apply-to-job <job_id>` — do not waste a tailoring round on a skip.
- Renderer fails the ATS validation gate: leave `READY.md` unwritten, point the user at `render_error.md`, do not append a tracker row.
- `--reuse` set but neither `resume.pdf` exists nor `master_resume.md` is older: fall back to a full tailor, log a one-line note about the fallback.
- Either subagent (`resume-tailor` or `referral-finder`) fails: surface the failure but still try to render and write `READY.md` with whatever artifacts exist; flag missing sections explicitly.

## Stop condition

Stop after `READY.md` is written and the tracker row is appended. Do not submit the application. Do not invoke `apply-bot` (disabled in v1).
