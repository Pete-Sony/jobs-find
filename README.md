# Jobs — multi-agent job search & application system

A Claude Code-native pipeline that discovers jobs from public boards, scores
them against your profile, tailors a resume per job, finds referral candidates,
tracks applications, and learns from recurring gaps.

The full design contract is in [`docs/PLAN.md`](docs/PLAN.md). The
orchestrator-facing rules are in [`CLAUDE.md`](CLAUDE.md). This README is the
operator's guide.

---

## TL;DR

```bash
# 1. one-time setup
brew install typst poppler        # poppler gives you pdftotext
# (optional) pip install pyyaml — auto_apply works without it

# 2. fill in your profile
$EDITOR profile/master_resume.md
$EDITOR profile/skills.yaml profile/projects.yaml profile/preferences.yaml
$EDITOR sources/search_targets.yaml

# 3. open Claude Code in this directory
claude

# 4. run the pipeline
/jobs-cycle           # full discover -> score -> tailor -> ready
/find-jobs            # discover + score only
/apply-to-job <id>    # tailor + READY.md for one job
/recall stripe        # fast search across everything you've seen
```

That's the whole loop. Everything else below is "where do I put X."

---

## What you edit vs. what the system writes

```
jobs/
├── profile/          ← YOU edit this. Identity, skills, prefs, answers.
├── sources/          ← YOU edit this. Which boards to scan.
├── agents/           ← edit only if you want to change agent behavior
├── skills/           ← edit only if you want to change skill behavior
├── commands/         ← edit only if you want to change /jobs-cycle
├── scripts/          ← code; don't edit unless extending the system
├── data/             ← AGENTS write here. Don't hand-edit.
├── .claude/          ← settings + hook scripts. Mostly leave alone.
├── CLAUDE.md         ← orchestrator guardrails. Read once.
└── docs/PLAN.md      ← the design contract. Source of truth.
```

If you find yourself editing `data/` by hand, stop — there's a script for it
(`scripts/tracker.py`, `scripts/gap_log.py`, etc.).

---

## Setup

### Required tools

| Tool       | Why                                | Install                                  |
|------------|------------------------------------|------------------------------------------|
| Python 3.11+ | Runs everything in `scripts/`    | already on macOS via `python3`           |
| Claude Code | Runs the agents & skills          | https://docs.claude.com/claude-code      |
| typst      | Renders the resume PDF             | `brew install typst`                     |
| pdftotext  | ATS validation gate after render   | `brew install poppler`                   |

If `typst` or `pdftotext` is missing, `render_resume.py` writes a
`render_error.md` into the job dir and exits non-zero — the rest of the
pipeline still works, you just won't get a PDF.

### Optional tools

- `pyyaml` (`pip install pyyaml`) — auto_apply.py and a few yaml-reading
  paths fall back to a tiny inline parser if missing, so this is convenience
  only.
- Gmail MCP — for `/refresh-statuses` to read application emails. Off by
  default; flip `gmail_enabled: true` in `profile/preferences.yaml` and wire
  the MCP server in your Claude Code settings.

---

## Configure your profile

Five files under `profile/`. Edit them in this order.

### 1. `profile/master_resume.md`

Your real resume in markdown. The `resume-tailor` agent picks bullets from
here per job — never invents new ones, never modifies this file. Sections
must be `# Name`, `# Contact`, `# Summary`, `# Experience`, `# Projects`,
`# Skills`, `# Education`. Bullet structure: `- bullet text` under each role.

### 2. `profile/skills.yaml`

Authoritative list of what you can claim. `fit-scorer` checks JD must-haves
against this; `resume-tailor` will never put a skill on the resume that isn't
listed here.

```yaml
languages: [python, typescript, go]
frameworks: [fastapi, react]
infra: [aws, docker, kubernetes]
other: [postgres, redis, kafka]
domains: [payments, fintech]
yoe_in_stack:
  python: 6
  typescript: 3
```

### 3. `profile/projects.yaml`

Catalog of projects (real ones). `resume-tailor` ranks these by JD relevance
and includes the top N (default 3, configurable in `preferences.yaml`).

### 4. `profile/preferences.yaml`

The behavior knobs. Most-edited fields:

- `score_threshold: 70` — jobs scoring below this are skipped after scoring.
  Tune up if you're getting too many "tailor" verdicts; tune down if too
  few.
- `regions: [...]` — priority order. Drives logistics scoring + referral
  bucket order.
- `comp_floor: 180000` — comp band below this caps logistics factor at 40.
- `weights: {skill, experience, domain, seniority, logistics}` — must sum
  to 1.0. Defaults match PLAN §6.
- `resume.max_projects: 3` — cap on projects in the rendered resume.
- `gmail_enabled: false` — flip on once Gmail MCP is configured.
- `answers: {visa, comp_expectation, start_date, remote, relocation}` —
  one-liners pasted into READY.md and (later) ATS auto-fill.

### 5. `profile/answers.yaml`

Long-form ATS answers keyed by canonical question slug (`why_company`,
`hardest_problem`, etc.). Used by `apply-bot` (currently disabled — see
"Auto-apply" below).

### 6. `profile/auto_apply.yaml`

**Ships disabled** (`enabled: false`) and stays that way in v1. See "Auto-apply"
below before flipping anything.

---

## Configure your sources

`sources/search_targets.yaml` — one entry per company-board pair. Add a row,
re-run `/find-jobs`, done.

```yaml
targets:
  - board: greenhouse           # one of: greenhouse, lever, ashby
    company: Stripe             # display name (used in jd.md frontmatter)
    slug: stripe                # board URL slug
    keywords: [backend, platform]   # OPTIONAL — title must contain one
    locations: [remote, san francisco]  # OPTIONAL — location must contain one
```

To find the slug:
- **Greenhouse:** the company's careers page URL is usually
  `boards.greenhouse.io/<slug>` or `<co>.com/careers` redirects to it.
- **Lever:** `jobs.lever.co/<slug>`.
- **Ashby:** `jobs.ashbyhq.com/<slug>`.

If a slug 404s, the fetcher logs to `data/fetch_errors.jsonl` and continues —
nothing crashes.

---

## Daily use

All commands are slash commands inside Claude Code (`claude` in this dir).

### `/jobs-cycle`

Full pipeline. Discover -> score -> for each high-scoring job: company
research -> tailor resume -> find referrals -> bump gap counters -> write
READY.md. Then refresh statuses on tracked apps. Then write a digest.

Run this once or twice a day. It's idempotent — already-seen jobs are
deduped.

### `/find-jobs`

Just discover + score. Stops before tailoring. Use when you want to skim
the pipeline before committing the time to tailor.

### `/apply-to-job <job_id>`

Tailor + render PDF + write READY.md for ONE job. Use after `/find-jobs`
when you want to manually pick which jobs are worth the effort.

`<job_id>` looks like `stripe-backend-engineer-7af`. List them with
`/recall` (see below) or look in `data/index.md`.

Add `--reuse` to skip retailoring if a fresh PDF already exists.

### `/refresh-statuses`

Walks `data/tracker.jsonl` open rows (status in {prepared, submitted, screen,
onsite}), groups by portal type, and updates `last_checked` for each. Wires
into Gmail MCP if `gmail_enabled: true`. Run daily.

### `/score-cv <job_id>`

Re-runs only the scorer on a job — useful after editing skills.yaml or
preferences.yaml weights.

### `/tailor-resume <job_id>`

Re-runs only the resume tailor + render. Useful after editing
master_resume.md.

### `/recall <query>`

Fast search across everything you've seen. Token syntax:

| Token              | Meaning                                |
|--------------------|----------------------------------------|
| `stripe`           | substring match on company or tag      |
| `status:prepared`  | filter by tracker status               |
| `score:>80`        | numeric score filter                   |
| `score:<60`        | numeric score filter                   |
| `last_resume`      | return only the newest matching PDF    |

Example: `/recall stripe status:prepared score:>75`

### `/company-research <company> [--refresh]`

Builds a one-page dossier on a company (comp band, hiring loop, learn list)
into `data/company_research/<slug>/dossier.md`. Cached 30 days. Auto-runs
inside `/jobs-cycle` for any new company.

---

## Where data lives

You'll mostly look at:

| Path                                  | What's in it                                          |
|---------------------------------------|-------------------------------------------------------|
| `data/index.md`                       | Human-readable list of all known jobs, sorted        |
| `data/index.json`                     | Same, machine-readable (for the TUI)                  |
| `data/jobs/<id>/READY.md`             | The "submit this" packet for a tailored job          |
| `data/jobs/<id>/resume.pdf`           | The tailored PDF                                      |
| `data/jobs/<id>/jd.md`                | Original JD with frontmatter                          |
| `data/jobs/<id>/score.json`           | Fit score + factor breakdown                          |
| `data/jobs/<id>/gaps.json`            | Skills the JD wants that you don't have               |
| `data/referrals/<id>.json`            | LinkedIn search URLs by region bucket                 |
| `data/company_research/<slug>/`       | Dossier + audit trail                                 |
| `data/gaps/guides/<topic>.md`         | Auto-written when 3+ jobs flagged the same gap        |
| `data/digests/YYYY-MM-DD-HH.md`       | One-screen "what changed" summary                     |
| `data/tracker.jsonl`                  | Append-only application log                           |

Symlinks for convenience:
- `data/latest_resume.pdf` → newest tailored PDF
- `data/latest_ready.md` → newest READY.md

---

## When `READY.md` says "build first"

If `resume-tailor` had to invent a project to cover a gap, the resume entry
will have `fake: true` and a build plan will be written to
`data/fake_projects/<slug>/PLAN.md`. The READY.md will explicitly say "build
first → then submit" and the TUI's apply action will be disabled until you
mark the plan as built (set `built: true` in the PLAN.md frontmatter).

This is the ethics gate. It's deliberate. Don't bypass it by editing
`fake: false` — instead, build the thing.

---

## Auto-apply

**Disabled in v1.** `profile/auto_apply.yaml` ships with `enabled: false`. The
orchestrator never invokes `apply-bot`. Every application goes through
`READY.md` + your manual review.

The auto-apply spec is fully implemented (gate logic in
`scripts/auto_apply.py`, agent in `agents/apply-bot.md`, portal scripts
will live in `scripts/portals/<company>.py`) — but it stays off until v1
has been stable for ≥2 weeks per PLAN §15. To even consider re-enabling it,
read PLAN §9.5 in full and add specific company allowlist entries.

---

## Adding to the system

### Add a new company source

Edit `sources/search_targets.yaml`. That's it. Re-run `/find-jobs`.

### Add a new ATS portal type

Implement `scripts/fetchers/<board>.py` exposing `fetch(source) -> list[Posting]`
(see existing `greenhouse.py` for the shape), then register it in
`scripts/fetchers/__init__.py`.

### Add a new event kind

Add the kind to `ALLOWED_KINDS` in `scripts/emit_event.py`. Add a hook in
`.claude/hooks/on-write.sh` if it should fire on a file write.

### Tune scoring weights

`profile/preferences.yaml: weights:` — must sum to 1.0. Re-score one job
with `/score-cv <id>` to see the effect before re-running everything.

### Change which agent runs in a skill

Edit `skills/<name>/SKILL.md` — the `Task(<agent>)` calls in the body
control orchestration. Frontmatter `allowed-tools` controls what the skill
can do.

### Change a hook

`.claude/hooks/on-write.sh` routes `Write` events. The dispatcher reads
`tool_input.file_path` from stdin JSON (Claude Code does NOT export
`$CLAUDE_FILE_PATH` — read CLAUDE.md "Settings" section before changing
this).

---

## Troubleshooting

**"render_error: typst binary not found"** — install typst (`brew install
typst`).

**"render_error: missing ATS keywords: [...]"** — the rendered PDF didn't
contain a JD must-have. Either the keyword is genuinely absent from your
master resume / skills, or the tailor agent couldn't find a place to put
it. Add it to `profile/skills.yaml` if true; ask the tailor to retry
otherwise.

**`/recall` returns nothing for a job you know exists** — `data/index.json`
is stale. Run `python scripts/reindex.py` directly, or write to any
`data/jobs/*/score.json` (the hook will reindex).

**Hooks aren't firing** — check `.claude/hooks/on-write.sh` is executable
(`chmod +x`). Confirm the symlinks `.claude/{agents,skills,commands}` point
to the top-level dirs (`ls -la .claude/`).

**Fetcher returns 0 postings** — the company's slug may have changed, or
your `keywords`/`locations` filters are too tight. Test in isolation:
`python scripts/fetchers/greenhouse.py <slug>`.

**Auto-apply isn't running** — by design. See "Auto-apply" above.

---

## Architecture in 30 seconds

- **Skills** are user-invokable entry points (`/find-jobs`, `/apply-to-job`).
- **Agents** are Claude subagents that skills delegate to via `Task(<name>)`.
- **Scripts** are deterministic Python utilities — agents shell out to them
  rather than reimplementing the logic in prose. This is what makes the
  system reproducible.
- **Hooks** fire on file writes (e.g. `data/jobs/*/score.json`) and run
  small scripts that maintain the index, emit events, and update the gap
  log without any agent having to remember to.
- **Data** is the single source of truth. The orchestrator's state is
  whatever's on disk under `data/`; the TUI is a separate consumer reading
  the same files.

For the full design — including the auto-apply gate, the TUI bridge, the
gap-analyst loop, and the company-research dossier format — read
[`docs/PLAN.md`](docs/PLAN.md). The TUI implementation plan is in
[`docs/TUI_PLAN.md`](docs/TUI_PLAN.md).
