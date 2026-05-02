# Orchestrator guardrails

These are the non-obvious rules every agent and skill in this repo must
respect on every run. They are the load-bearing invariants of the
multi-agent job-search system; violating them silently corrupts the data
layer that the TUI and downstream agents depend on.

## Honesty

- **Never fabricate employment history.** Real roles in `master_resume.md`
  are the only allowed employer claims.
- **Fake projects are allowed only with a matching build plan** under
  `data/fake_projects/<slug>/PLAN.md`. If any project in `resume.json` has
  `fake: true`, the corresponding `READY.md` MUST say "build first" and
  MUST NOT recommend submitting yet.

## Data-layer discipline

- **`data/index.json` is written ONLY by `scripts/reindex.py`** (atomic
  tmp + rename). Agents must never write `index.json` directly.
- **All tracker mutations go through `scripts/tracker.py`.** Never edit
  `data/tracker.jsonl` by hand or with `Write`.
- **All event emissions go through `scripts/emit_event.py`.** Never append
  to `data/events.jsonl` directly. The allowed event kinds are listed in
  `scripts/emit_event.py: ALLOWED_KINDS`.
- **`data/gaps/gap_counts.json` is written ONLY by `scripts/gap_log.py`.**
  Use the `bump` and `bump-from-file` subcommands.
- Append-only files (`tracker.jsonl`, `events.jsonl`) must be opened with
  `O_APPEND` to stay safe under concurrent writers.

## Scraping & automation

- **No login-walled scraping.** LinkedIn integration is URL generation
  only — never automate clicks or scrape post-login pages.
- **ATS portals are user-supervised browser sessions only.** The TUI
  spawns a Claude Code session that drives the portal; nothing here
  submits forms autonomously.

## Auto-apply

- **Auto-apply is OFF in v1.** `profile/auto_apply.yaml` ships with
  `enabled: false`. The orchestrator never invokes `apply-bot` and the
  TUI never offers an "auto-apply" action. If an agent finds itself
  about to submit an application, stop and write `READY.md` instead.

## Company research

- **Cite every dossier claim.** Drop uncited claims; never paraphrase a
  comp band without at least two agreeing sources, and label confidence
  accordingly.
- Dossiers are cached for 30 days; `--refresh` is the only way to
  re-fetch sooner.

## Settings

- The canonical sources for agents, skills, and commands live at the
  repository root: `agents/`, `skills/`, `commands/`. Edit files there.
- Claude Code discovers these via `.claude/{agents,skills,commands}` —
  these are **symlinks back to the top-level dirs**, not real folders.
  Do not move files into `.claude/` directly; edit at the root.
- `.claude/hooks/` holds the small shell scripts referenced by
  `.claude/settings.json`. These read `tool_input.file_path` from stdin
  JSON (Claude Code does not export `$CLAUDE_FILE_PATH`).
- Do not modify `.claude/settings.local.json`; it is the user's local
  overrides.

## Skill/agent contract

- Every skill emits a final terse status line that the orchestrator
  pattern-matches: `OK <skill> <job_id|n/a>`.
- Per-job pipelines (`jd-reviewer -> fit-scorer -> resume-tailor`) are
  serial within a job and parallel across jobs (max 4 concurrent).
- `job-scout` and `status-tracker` may run in parallel with the per-job
  pipelines.

## File ownership during build

The system is built across parallel workstreams. When working in this
repo, only modify files in your assigned workstream's lane. Hooks and
file-system events are how workstreams communicate; do not reach across.
