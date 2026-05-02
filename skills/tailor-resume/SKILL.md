---
name: tailor-resume
description: Re-tailors the resume for one job and re-renders the PDF, without redoing referrals or rewriting READY.md. Use when the user runs /tailor-resume <job_id>, after editing master_resume.md, or when the user asks "redo the resume for <job>" / "regen the PDF".
allowed-tools: Read, Write, Bash, Task
---

# tailor-resume

## Args

- `<job_id>` (required) — must correspond to an existing `data/jobs/<job_id>/` directory with at least `jd.parsed.json`.

## Preconditions

1. `data/jobs/<job_id>/jd.parsed.json` exists.
2. `profile/master_resume.md`, `profile/projects.yaml`, `profile/skills.yaml`, `profile/preferences.yaml` exist.
3. `typst` is on PATH for the renderer.

## Procedure

1. `Task(resume-tailor)` with the `job_id`. The agent writes `resume.json`, `gaps.json`, and any `data/fake_projects/<slug>/PLAN.md` files.
2. Render the PDF: `python scripts/render_resume.py <job_id>`. The renderer enforces the ATS validation gate. On failure, the renderer writes `data/jobs/<job_id>/render_error.md` — surface that path and stop.
3. Print the path to the new PDF and the count of gaps, then the status line `OK tailor-resume <job_id>`.

## Output line

`OK tailor-resume <job_id>`

## Failure modes

- `jd.parsed.json` missing: print a one-line message telling the user to run `/find-jobs` first and exit without invoking `resume-tailor`.
- `resume-tailor` writes a fake-project entry: surface the build-first warning; the renderer still produces a PDF, but the user should not submit until each fake plan is `built: true`.
- Renderer fails the ATS gate: do not overwrite an existing `READY.md`; point the user at `render_error.md`.

## Stop condition

Stop after the PDF is rendered (or the renderer has written `render_error.md`). Do not write `READY.md` (that belongs to `/apply-to-job`). Do not refresh referrals. Do not append a tracker row.
