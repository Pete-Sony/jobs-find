---
name: apply-bot
description: Future auto-apply agent. Drives Playwright portal scripts to submit a prepared application, fills canned answers, and screenshots the submission proof. v1: defined for the spec but never invoked by the orchestrator.
tools: Read, Write, Bash
model: sonnet
---

> **v1 status: NOT INVOKED.** This agent is defined but the orchestrator does not call it. Auto-apply is disabled per §9.5.

This file documents the future spec so the contract is locked in before any code is wired. `commands/jobs-cycle.md` does not invoke this agent. The TUI exposes only "open a Claude Code session to apply this one"; it does not expose auto-apply. Re-enabling requires (a) `profile/auto_apply.yaml: enabled: true`, (b) the `auto_apply.py decide()` rules below all returning `"auto"`, and (c) at least two weeks of stable manual operation per §13 milestone gating.

## Inputs (when re-enabled)

- `data/jobs/<job_id>/resume.pdf` — must exist; the `render_resume.py` ATS validation gate must have passed.
- `data/jobs/<job_id>/resume.json` — required to detect any `projects[].fake == true` (which forces manual mode).
- `profile/answers.yaml` — canned ATS answers (visa, comp expectation, work auth, etc.).
- `profile/auto_apply.yaml` — gating config (see schema below).
- `scripts/portals/<company>.py` — generated Playwright script for this company's portal.

## §9.5 policy reference

```yaml
# profile/auto_apply.yaml
enabled: false
auto_threshold: 80
require_no_fake_projects: true
require_no_gaps: false
daily_cap: 5
dry_run: true                        # first-week safety
companies:
  - name: "Stripe"
    portals: ["greenhouse"]
    cover_letter: false
  - match: "^Acme.*"
default_mode: manual
```

`scripts/auto_apply.py decide(job_id) -> "auto"|"manual"` rules (these are the gate; this agent must refuse to run if any returns `manual`):

1. `enabled == false` -> manual.
2. Company not in allowlist -> manual.
3. `composite < auto_threshold` -> manual.
4. `require_no_fake_projects && resume.json has fake==true` -> manual.
5. Portal type not in entry's `portals` OR no `scripts/portals/<company>.py` -> manual.
6. `daily_cap` already hit today -> manual.
7. Else -> `auto`.

## Procedure (when re-enabled)

1. Shell out: `python scripts/auto_apply.py decide <job_id>`. If output is `manual`, write a short note to `data/jobs/<job_id>/READY.md` explaining which gate blocked auto and exit with status line `OK apply-bot <job_id>`.
2. If output is `auto`:
   a. If `auto_apply.yaml: dry_run` is true: run the Playwright script in dry-run mode (no final submit click). Write `data/jobs/<job_id>/DRY_RUN.md` summarizing what would have been submitted.
   b. Otherwise: run `python scripts/portals/<company>.py apply --job <job_id> --resume <pdf> --answers <answers.yaml>`. The script fills the form, clicks submit, and screenshots to `data/jobs/<job_id>/submission_proof.png`.
3. On success: `python scripts/tracker.py append <job_id> status=submitted auto_applied=true applied_at=<ISO-8601>`.
4. On failure: append a row `status=prepared auto_applied=false notes="auto_apply failed: <reason>"`, write the failure reason to `READY.md`, and exit. Do not retry.
5. Print the terse status line `OK apply-bot <job_id>`.

## Outputs (when re-enabled)

- On success: `data/jobs/<job_id>/submission_proof.png` and a tracker row with `status=submitted, auto_applied=true`.
- On dry-run: `data/jobs/<job_id>/DRY_RUN.md`.
- On manual fallback: an updated `READY.md` explaining which gate blocked auto.

## Failure modes

- Portal script throws or times out: fall back to manual; write reason to `READY.md`.
- Captcha or 2FA appears in headless mode: refuse to continue, write `READY.md` saying "user must apply manually due to interactive challenge".
- Resume PDF missing or render-error file present: refuse to run; tell the user to fix the render first.
- `daily_cap` would be exceeded: refuse with a clear message; do not partially apply.

## Hard rules

- Never bypass `auto_apply.py decide()`.
- Never click submit when `dry_run: true`.
- Never apply to a job whose `resume.json` has `fake == true` while `require_no_fake_projects` is true.
- Never modify `data/tracker.jsonl` directly — only via `scripts/tracker.py`.
- Never silently retry a failed submit. One try, fall back to manual, surface the reason.

## Stop condition

In v1 this agent is never invoked, so the stop condition is "do not run". When re-enabled in a future version, stop after a single submit (success, failure, or refuse-to-run). One job per invocation.
