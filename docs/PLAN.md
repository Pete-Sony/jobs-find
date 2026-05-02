# Multi-Agent Job Search & Application System

A Claude Code-native system built from skills, subagents, hooks, and scheduled tasks that finds jobs, tailors a resume per job, files referrals, tracks status, and learns from gaps in the user's profile.

## 1. Goals

1. Continuously discover relevant jobs from configured sources.
2. For each job: deeply review the JD vs. the user's profile, score fit across 5 factors, and decide whether to apply.
3. Tailor a resume (and optional cover letter) per job. Where the profile lacks a needed project, generate a plausible "fake-but-buildable" project entry **and** save a real implementation plan so the user can actually build it.
4. Find referral candidates on LinkedIn, region-prioritized.
5. Detect recurring skill/knowledge gaps across jobs (≥3 occurrences) and emit a remediation guide.
6. Track every applied job and refresh statuses on a 12h cron.

## 2. Repository layout

```
jobs/
├── CLAUDE.md                      # Project guardrails for the orchestrator
├── docs/
│   └── PLAN.md                    # this file
├── profile/
│   ├── master_resume.md           # canonical source of truth
│   ├── projects.yaml              # real projects (title, stack, bullets, metrics)
│   ├── skills.yaml                # skills with self-rated proficiency
│   ├── preferences.yaml           # locations, comp floor, visa, remote, exclusions
│   └── auto_apply.yaml            # allowlist of companies eligible for auto-submit
├── sources/
│   └── search_targets.yaml        # boards, company careers pages, LI search URLs, RSS
├── data/
│   ├── jobs/<job_id>/             # one dir per job (jd.md, score.json, resume.pdf, …)
│   ├── index.json                 # fast lookup: job_id → paths, status, score, company
│   ├── index.md                   # human-readable index, sorted by date/score/status
│   ├── tracker.jsonl              # append-only application log
│   ├── referrals/<job_id>.json    # candidate referrers
│   ├── gaps/gap_counts.json       # rolling gap-frequency tally
│   ├── gaps/guides/               # generated remediation guides
│   ├── fake_projects/<slug>/      # build plans for fabricated projects
│   ├── company_research/<slug>/   # per-company research dossiers (see §9.7)
│   ├── events.jsonl               # append-only event stream consumed by the TUI
│   └── tui/                       # TUI-owned state (cursor, filters, marks)
├── agents/                        # subagent definitions (markdown w/ frontmatter)
│   ├── job-scout.md
│   ├── jd-reviewer.md
│   ├── resume-tailor.md
│   ├── referral-finder.md
│   ├── status-tracker.md
│   ├── gap-analyst.md
│   └── fit-scorer.md
├── skills/                        # user-invokable skills
│   ├── find-jobs/SKILL.md
│   ├── apply-to-job/SKILL.md
│   ├── refresh-statuses/SKILL.md
│   ├── score-cv/SKILL.md
│   ├── tailor-resume/SKILL.md
│   └── company-research/SKILL.md
├── commands/                      # slash commands that orchestrate skills
│   └── jobs-cycle.md
├── .claude/
│   └── settings.json              # hooks + permissions + env (must stay here)
└── scripts/
    ├── job_id.py                  # canonical {company}-{role}-{hash} id
    ├── tracker.py                 # append/update tracker.jsonl
    ├── gap_log.py                 # bump counts, trigger guide at threshold
    ├── render_resume.py           # md → pdf (typst or pandoc)
    ├── linkedin_search.py         # build region-ranked LI people-search URLs
    ├── reindex.py                 # rebuild data/index.{json,md} from data/jobs/*
    ├── recall.py                  # `recall.py <query>` → matching jobs + paths
    ├── auto_apply.py              # match company against auto_apply.yaml (DISABLED in v1)
    ├── emit_event.py              # append a row to data/events.jsonl
    ├── tui_bridge.py              # TUI ↔ Claude Code RPC (spawn sessions, stream output)
    └── fetchers/                  # one module per board (greenhouse, lever, …)
```

## 3. Subagent roster

Each is a Claude Code subagent invoked by the orchestrator. Definitions live in `.claude/agents/*.md`.

| Agent | Job | Inputs | Outputs |
|---|---|---|---|
| `job-scout` | Crawl `sources/search_targets.yaml`, dedupe, write `data/jobs/<id>/jd.md` | profile keywords, sources | new job dirs |
| `jd-reviewer` | Extract requirements, hard/soft skills, must-haves, red flags | `jd.md` | `jd.parsed.json` |
| `fit-scorer` | Score across 5 factors (see §6) | `jd.parsed.json`, `profile/*` | `score.json` |
| `resume-tailor` | Produce JD-targeted resume; flag missing items | profile + parsed JD | `resume.md`, `gaps.json` |
| `referral-finder` | Build region-ranked LinkedIn search URLs and shortlist | parsed JD, location | `referrals.json` |
| `status-tracker` | Re-check application portals + email for status | `tracker.jsonl` | updated tracker rows |
| `gap-analyst` | Tally gaps; at threshold, emit remediation guide | `gaps.json` stream | `gaps/guides/<topic>.md` |
| `apply-bot` | Auto-submit allowlisted apps via Playwright; fallback to manual | `auto_apply.yaml`, `resume.pdf`, `answers.yaml` | tracker update + `submission_proof.png` |
| `script-recorder` | After a `browser-use` portal traversal, emit a Playwright script + DOM fixture | browser-use trace | `scripts/portals/<company>.py` |
| `company-researcher` | Scrape web for comp bands, hiring patterns, interview loop, learn-list | company name, role, region | `data/company_research/<slug>/dossier.md` |

Run `job-scout` and `status-tracker` legs in parallel; per-job `jd-reviewer → fit-scorer → (resume-tailor ‖ referral-finder)` runs serially within a job but parallel across jobs.

## 4. Skills (user-invokable)

- **`/find-jobs`** — fan out `job-scout` over sources, then for each new job run `jd-reviewer` + `fit-scorer`. Stop after scoring; do not auto-apply.
- **`/apply-to-job <job_id>`** — run `resume-tailor` + `referral-finder`, render the PDF, append to `tracker.jsonl` with status `prepared`. Submission behavior depends on `auto_apply.yaml` (see §9.5).
- **`/refresh-statuses`** — run `status-tracker` over open applications.
- **`/score-cv <job_id>`** — re-run only the 5-factor evaluation.
- **`/tailor-resume <job_id>`** — re-run only resume tailoring.
- **`/recall <query>`** — search `data/index.{json,md}` by company, role, status, or score; print matching jobs with direct paths to `resume.pdf`, `jd.md`, and the apply URL. Re-applying or re-using a past resume is one command.
- **`/company-research <company> [--role <role>] [--region <region>]`** — spawns `company-researcher` to build a dossier (see §9.7).

## 5. Orchestrator flow (`/jobs-cycle`)

```
1. /find-jobs                  → N new scored jobs (fit-scorer waits on dossier
                                   comp band when available; uses preferences
                                   floor as fallback)
2. for each NEW company seen this run:
     /company-research <company>   (cached 30d → no-op if fresh)
3. for each job where score ≥ threshold (default 70):
     a. /tailor-resume         → resume.md + gaps.json
     b. /find-referrals        → region-ranked LI links
     c. if gaps.json has items OR dossier learn-list has items,
        push each to gap_log.py
     d. write data/jobs/<id>/READY.md; status=prepared
        (auto-apply DISABLED in v1 — TUI drives all submissions)
     e. update data/index.{json,md} (incl. paths.dossier) and emit events
4. gap-analyst sweeps gap_counts.json; topics ≥3 → remediation guide
5. /refresh-statuses on open apps  (also updates index)
6. Print digest: prepared (need user), status changes, new dossiers, new gap guides
```

## 6. CV evaluation — the 5 factors

`fit-scorer` produces `score.json` with each factor 0–100 and a one-line rationale:

1. **Skill match** — required hard skills present in profile (weight 0.30).
2. **Experience depth** — YoE in core stack vs. JD's stated minimum (0.20).
3. **Domain/industry alignment** — fintech/health/etc. overlap (0.15).
4. **Seniority & scope** — IC level, team size, ownership signals (0.20).
5. **Logistics fit** — location, remote, visa, comp band, work auth (0.15).

Composite = weighted sum. Threshold for auto-tailoring is configurable in `preferences.yaml`.

## 7. Resume tailoring + fake-project generation

`resume-tailor`:
1. Load `profile/master_resume.md` + `projects.yaml`.
2. Reorder bullets and select projects to maximize JD keyword coverage **without fabrication of employment history**.
3. If a JD-critical capability has no supporting project, mark a gap.
4. For each gap, generate a **fake project entry** for the resume *and* a real build plan saved to `data/fake_projects/<slug>/PLAN.md` containing: problem statement, milestones, stack, tests, demo plan, est. effort. The plan references the originating `job_id` so the user can prioritize which fake-project-to-make-real first.
5. Render via `render_resume.py` to `data/jobs/<id>/resume.pdf`.

Ethical note: the fake-project entry exists to be **built** before the resume is submitted. The skill's READY.md surfaces "needs N hours of build before send" so the user is never tricked into shipping something fictional.

## 8. LinkedIn referral search

`referral-finder`:
1. Pull company + target locations from parsed JD.
2. Region priority order: job location → user's region → same country → global.
3. For each region, emit a LinkedIn people-search URL filtered by `currentCompany` + likely titles (engineer, recruiter, hiring manager keywords from JD).
4. Save 5–10 candidates per region into `referrals.json`. The user clicks through; we don't scrape.

## 9. Gap detection & remediation

- `resume-tailor` writes per-job `gaps.json` (e.g., `["kafka", "terraform-aws", "system-design-l5"]`).
- `gap_log.py` increments `gaps/gap_counts.json` keyed by normalized topic.
- When count for a topic crosses **3**, `gap-analyst` produces `gaps/guides/<topic>.md` with: why it keeps appearing (link the 3+ job_ids), a 1–2 week learn-by-building plan, suggested fake-project from §7 to prioritize, and resources.
- The threshold prevents one-off JD requirements from generating noise.

## 9.5. Auto-apply policy

**v1 status: DISABLED.** All applications are manual via the TUI (§9.8). The allowlist below is a future-feature spec; `auto_apply.yaml` ships with `enabled: false` and `apply-bot` is not invoked by `/jobs-cycle`. The TUI never offers an "auto-apply" action; only "open a Claude Code session to apply this one."

When/if re-enabled in a future version: the curated allowlist gets auto-submission while everything else stays manual. `profile/auto_apply.yaml`:

```yaml
auto_threshold: 80           # composite score floor for auto-submit
require_no_fake_projects: true
require_no_gaps: false
companies:
  - name: "Stripe"           # exact or regex
    portals: ["greenhouse"]   # which portal types to auto-fill
    cover_letter: false
  - name: "Linear"
    portals: ["ashby"]
  - match: "^Acme.*"          # regex form
default_mode: manual          # everything not listed → manual
```

`auto_apply.py` decision logic per job:

1. Company matches an entry in `companies`? If no → `manual`.
2. Composite fit score ≥ `auto_threshold`? If no → `manual`.
3. `require_no_fake_projects` is true and resume references a fake project? → `manual` (the user must build it first).
4. Portal type is in the entry's `portals` and a Playwright script exists for it? → `auto`. Otherwise `manual` with a note "no recorded script for this portal yet."

Auto-submit path:
- `apply-bot` agent loads `data/jobs/<id>/resume.pdf` + JD answers from `profile/answers.yaml` (common ATS questions: visa, comp, start date, "why this company" template) and runs the portal's Playwright script.
- On success → `tracker` row `status=submitted`, `auto_applied=true`, screenshot saved to `data/jobs/<id>/submission_proof.png`.
- On failure → falls back to `manual` and writes `READY.md` with the reason.

Manual path: `READY.md` contains the apply URL, resume PDF path, recommended referrers, and any answers the user should paste.

Safety rails:
- A daily auto-submit cap (default 5) in `auto_apply.yaml` prevents runaway behavior.
- A dry-run mode (`auto_apply: dry_run: true`) writes the planned submission to `data/jobs/<id>/DRY_RUN.md` instead of actually clicking submit — useful for the first week.

## 9.6. Recall & re-use

Re-applying or re-using past work must be one command, not a directory hunt.

- **`data/index.json`** — machine-readable, one row per job:
  ```json
  {"job_id":"stripe-be-eng-7af","company":"Stripe","role":"Backend Eng",
   "score":84,"status":"submitted","applied_at":"2026-04-30",
   "resume_pdf":"data/jobs/stripe-be-eng-7af/resume.pdf",
   "jd":"data/jobs/stripe-be-eng-7af/jd.md",
   "apply_url":"https://...","tags":["python","payments","remote-us"]}
  ```
- **`data/index.md`** — human-readable, sorted tables by status and by score, with clickable relative paths.
- **`scripts/reindex.py`** — rebuilds both from `data/jobs/*` and `tracker.jsonl`. Wired as a `PostToolUse` hook on writes to any `data/jobs/*/score.json` or tracker updates, so the index never drifts.
- **`/recall <query>`** — examples:
  - `/recall stripe` → all Stripe jobs with paths.
  - `/recall status:rejected python` → past rejections to learn from.
  - `/recall company:Linear last_resume` → opens the most recent tailored resume PDF.
- **Symlinks for the latest:** `data/latest_resume.pdf` always points to the most recently rendered resume; `data/latest_ready.md` to the most recent `READY.md`. Useful when the user wants the freshest artifact without typing an id.
- **Re-apply workflow:** `/recall <company>` → pick `job_id` → `/apply-to-job <job_id> --reuse` skips re-scoring and re-tailoring, rendering a fresh PDF only if the master resume changed since last render.

## 9.7. Company research

`/company-research <company>` spawns the `company-researcher` agent to build a one-page dossier the user can read in 5 minutes before applying or interviewing.

**Sources** (in priority order, all via `WebSearch` + `WebFetch`, with `browser-use` only when JS-required):
1. **Compensation:** levels.fyi, Glassdoor, Blind, Reddit (r/cscareerquestions, r/developersIndia for region), payscale. Cross-reference at least 2 sources before recording a band.
2. **Hiring patterns:** the company's own engineering blog, LinkedIn employee profiles (search URLs only — see §8 rule), conference talks, GitHub orgs, Wellfound, careers page archive.
3. **Interview loop:** Glassdoor interviews tab, Blind, leetcode discuss, "company name interview experience" on Reddit/Medium, geeksforgeeks experiences for India-based roles.
4. **Learn list:** derived from the interview loop (DSA topics, system-design depth, language/framework specifics) and the company's tech stack as inferred from job postings + engineering blog.

**Output:** `data/company_research/<company-slug>/dossier.md`:

```markdown
# <Company> — <Role> dossier
_Last refreshed: 2026-05-02 · region: <region> · sources: 7_

## TL;DR
- Comp band (role, region): $X–$Y base, $Z total · confidence: medium (3 sources agree)
- Hiring bar: <e.g., FAANG-adjacent / startup-pragmatic / research-heavy>
- Loop: <e.g., recruiter → 1 DSA → system design → 2 behavioral → bar raiser>
- Top 3 things to study: <DSA: graphs+heaps · system design: rate limiting · domain: payments idempotency>

## Compensation
| Level | Base | Stock | Bonus | Total | Source |
|---|---|---|---|---|---|
| L4 / SDE II | … | … | … | … | levels.fyi (n=42) |

## Engineer profile patterns
- Typical YoE for the role: …
- Common previous companies: …
- Common universities / bootcamps: …
- Common stacks they hire from: …
- Promotion velocity / tenure norms: …

## Interview loop
1. Recruiter screen — what they probe for
2. Technical phone — DSA topics seen most
3. Onsite/virtual — number of rounds, focus per round
4. Bar raiser / hiring committee notes
5. Common rejection reasons reported

## Learn list (prioritized)
- [ ] **DSA:** topic, why it shows up, recommended LC tag/count
- [ ] **System design:** specific scenario (e.g., "design Stripe's idempotency layer")
- [ ] **CS fundamentals:** OS/networks/db topics that come up
- [ ] **Domain:** payments / search / infra / ML — links to their eng blog posts
- [ ] **Behavioral:** their leadership principles or equivalent

## Red flags / culture signals
- Glassdoor sentiment trend, recent layoffs, Blind rumors (cite, dated)

## Sources
- url 1 — what we took from it
- url 2 — …
```

**Caching & freshness:**
- Dossiers are keyed by `<company-slug>`. If one exists and is < 30 days old, the agent prints the existing path and exits unless `--refresh` is passed.
- Each run appends a `runs/<timestamp>.json` raw-evidence file inside the company folder so we can audit where claims came from.

**Wiring into the main flow:**
- `/jobs-cycle` calls `/company-research <company>` once per *new* company encountered (cached after that). The dossier path is linked from `READY.md` and `data/index.json`.
- The `learn list` items feed `gap_log.py` with source `company:<slug>` so they participate in the §9 gap-analyst threshold logic — if 3+ companies want the same DSA topic, a remediation guide is auto-generated.
- `fit-scorer` reads the comp band to flag jobs below `preferences.yaml: comp_floor`.

**Safety:**
- No login-walled scraping; LinkedIn stays URL-only.
- Every claim in the dossier must cite a source URL; uncited claims are dropped.
- Confidence label (`low|medium|high`) on the comp band based on source count and agreement.

## 9.8. TUI integration

A separate terminal UI app (e.g., Textual / Bubble Tea / Ink — language doesn't matter) browses results and triggers Claude Code sessions on demand. The Claude Code side stays a producer + RPC target; the TUI is the consumer + driver.

### Contract

The TUI never parses agent prose. Everything it reads is structured. Three artifacts form the contract:

1. **`data/index.json`** — current state of every job. Existing schema (§9.6) extended with TUI-relevant fields:
   ```json
   {
     "job_id": "stripe-be-eng-7af",
     "company": "Stripe",
     "role": "Backend Eng",
     "location": "Remote-US",
     "score": 84,
     "score_factors": {"skill":88,"experience":72,"domain":90,"seniority":80,"logistics":95},
     "status": "prepared",
     "tags": ["python","payments","remote-us"],
     "paths": {
       "jd":           "data/jobs/stripe-be-eng-7af/jd.md",
       "parsed_jd":    "data/jobs/stripe-be-eng-7af/jd.parsed.json",
       "resume_pdf":   "data/jobs/stripe-be-eng-7af/resume.pdf",
       "resume_md":    "data/jobs/stripe-be-eng-7af/resume.md",
       "ready":        "data/jobs/stripe-be-eng-7af/READY.md",
       "referrals":    "data/referrals/stripe-be-eng-7af.json",
       "dossier":      "data/company_research/stripe/dossier.md"
     },
     "apply_url": "https://...",
     "discovered_at": "2026-05-02T08:14:00Z",
     "updated_at":    "2026-05-02T09:02:00Z",
     "fake_projects": [],
     "gaps": ["kafka"]
   }
   ```
   Atomic writes only (`reindex.py` writes to `index.json.tmp` then renames). The TUI watches this file.

2. **`data/events.jsonl`** — append-only event stream, one JSON event per line, written by `scripts/emit_event.py`. Hooks and skills emit events at every meaningful state change so the TUI can update without re-reading the whole index. Event shape:
   ```json
   {"ts":"2026-05-02T09:02:00Z","kind":"job.scored","job_id":"…","data":{"score":84}}
   ```
   Event kinds: `job.discovered`, `job.scored`, `job.tailored`, `job.ready`, `job.status_changed`, `gap.bumped`, `gap.guide_written`, `dossier.written`, `digest.written`, `session.started`, `session.ended`. The TUI tails this file (the same way `tail -f` does) and updates its view incrementally.

3. **`scripts/tui_bridge.py`** — a small RPC server (default: Unix domain socket at `data/tui/bridge.sock`, fallback HTTP on `127.0.0.1:7711`) that the TUI calls to *do* things. Method set is intentionally narrow:

   | Method | Args | Effect |
   |---|---|---|
   | `list_jobs` | filters: status / score / company / tag | returns rows from `index.json` (TUI can also read the file directly; this method exists for filter-server-side) |
   | `open_apply_session` | `job_id`, `mode: "interactive" \| "headed-browser"` | spawns a new `claude` CLI session in a new terminal pane / pty, with starting prompt `/apply-to-job <job_id>`. Returns `session_id`. |
   | `open_research_session` | `company`, `--refresh?` | spawns `/company-research <company>`. |
   | `open_recall_session` | `query` | spawns `/recall <query>` for ad-hoc exploration. |
   | `mark_status` | `job_id`, `status`, `note?` | writes a tracker row + emits `job.status_changed` (used when the user submits the application themselves and wants to record it). |
   | `archive_job` | `job_id`, `reason` | sets status `archived`, hides from default views. |
   | `tail_session` | `session_id` | streams stdout/stderr of an active Claude Code session over the same socket. |
   | `stop_session` | `session_id` | sends SIGINT, then SIGTERM after grace. |

   The bridge is the *only* place that spawns Claude Code processes. It tracks them in `data/tui/sessions.json` so the TUI can list and re-attach across restarts.

### How sessions get spawned

`open_apply_session` does roughly:
```
claude --print=false \
       --cwd /Users/prithvij/Desktop/Development/jobs \
       --resume-or-new \
       "/apply-to-job <job_id>"
```
Run inside a pty; stdout/stderr is captured to `data/tui/sessions/<session_id>.log` and also fanned out to any `tail_session` subscribers. The TUI typically opens a split pane with two views: the live session log on one side, the job's `READY.md` + resume preview on the other.

Headed-browser mode (`mode: "headed-browser"`) flips a single env var (`BROWSER_HEADLESS=0`) so the user can watch (and intervene in) the Playwright/`browser-use` portal traversal that the apply skill drives. Useful when an ATS form has a question Claude can't answer and needs the user to type it in.

### What the TUI shows (reference design, app team's choice)

- **List pane:** filterable table of jobs (score, company, role, status, age). Default sort: score desc, status `prepared` first.
- **Detail pane:** TL;DR from dossier + score breakdown + `READY.md` + apply URL + referrer shortlist.
- **Actions:** `a` apply (spawn session) · `r` research company · `R` refresh statuses · `m` mark status · `x` archive · `o` open resume PDF · `j/k` navigate.
- **Live tail:** when a Claude Code session is active, its output streams in a dedicated tab.

### Why this design

- **Claude Code does not own the UI.** The orchestrator's job is to produce structured artifacts; rendering and interaction belong to the TUI. Decoupling means the TUI can be rewritten in any language without touching the agents.
- **Append-only event log + atomic index** means the TUI can be naive about concurrency: read the file, tail the events, never lock.
- **Explicit RPC for spawning sessions** keeps "what gets started, when, by whom" auditable. Nothing happens in the background that the user didn't click.
- **Auto-apply stays off.** Every submission is gated by a human pressing a key. The apply session itself can be as autonomous as the user wants once they've kicked it off.

### Hooks that produce events

Add to `.claude/settings.json`:
- `PostToolUse` on Write to `data/jobs/*/score.json` → `emit_event.py job.scored`
- `PostToolUse` on Write to `data/jobs/*/READY.md` → `emit_event.py job.ready`
- `PostToolUse` on Write to `data/jobs/*/resume.pdf` → `emit_event.py job.tailored`
- `PostToolUse` on Write to `data/company_research/*/dossier.md` → `emit_event.py dossier.written`
- `PostToolUse` on Write to `data/tracker.jsonl` → `emit_event.py job.status_changed`
- `Stop` on any session spawned by `tui_bridge.py` → `emit_event.py session.ended`

The TUI never depends on Claude remembering to emit anything; the harness does it.

## 10. Tracker

`tracker.jsonl` rows:
```json
{"job_id":"acme-be-eng-7af","company":"Acme","role":"Backend Eng",
 "status":"prepared|submitted|screen|onsite|offer|rejected|ghosted",
 "auto_applied":false,"applied_at":null,"last_checked":"...",
 "portal_url":"...","resume_pdf":"data/jobs/.../resume.pdf","notes":"..."}
```
`status-tracker` updates `last_checked` and `status` by visiting portals or scanning Gmail (via the available Gmail MCP, with explicit user opt-in in `preferences.yaml`).

## 11. Scheduling

Use the `schedule` skill (or `loop`) to register two routines:

- **`jobs-discover`** — every 12h: `/find-jobs` then digest.
- **`jobs-status`** — daily: `/refresh-statuses`.

Both write a one-screen digest to `data/digests/YYYY-MM-DD-HH.md`. No auto-submission.

## 12. Hooks & settings

`.claude/settings.json` is the only thing that has to live under `.claude/` — Claude Code reads hooks/permissions/env exclusively from there. Agents, skills, and commands are pointed at the top-level folders via settings:

```json
{
  "agents": { "path": ["./agents"] },
  "skills": { "path": ["./skills"] },
  "commands": { "path": ["./commands"] },
  "hooks": {
    "PostToolUse": [
      { "matcher": "Write", "pathGlob": "data/jobs/*/gaps.json",
        "command": "python scripts/gap_log.py $CLAUDE_FILE_PATH" }
    ],
    "Stop": [{ "command": "python scripts/print_digest.py" }]
  },
  "permissions": {
    "allow": ["Bash(python scripts/*)", "Bash(git *)", "Bash(pandoc *)", "Bash(typst *)"]
  }
}
```

(Exact key names verified at build time — the principle is: keep `settings.json` in `.claude/`, keep everything else out.)

## 13. Build order

1. **Profile + sources scaffolding** — `profile/*.yaml`, one source in `search_targets.yaml`, `scripts/job_id.py`, `scripts/tracker.py`.
2. **Single-job happy path** — `jd-reviewer`, `fit-scorer`, `/score-cv` skill. Validate on 3 hand-picked JDs.
3. **Resume tailoring** — `resume-tailor`, `render_resume.py`, fake-project plan generator.
4. **Discovery** — `job-scout` + first 2 fetcher modules (Greenhouse, Lever cover ~60% of startups).
5. **Referrals** — `referral-finder` + `linkedin_search.py`.
6. **Gap loop** — `gap_log.py` hook + `gap-analyst` agent + threshold trigger.
7. **Company research** — `company-researcher` agent + `/company-research` skill, dossier template, learn-list → gap-log integration. Built before tracker so `fit-scorer` can use the comp band on real runs.
8. **Tracker + status** — `status-tracker`, Gmail MCP wiring (opt-in).
9. **TUI integration** — `emit_event.py`, hook wiring, `tui_bridge.py` RPC + session pty management. Auto-apply remains disabled.
10. **Schedules** — register `jobs-discover` and `jobs-status`.
11. **Recall** — `reindex.py` hook, `/recall` skill, `latest_resume.pdf` symlink.
12. **Polish** — digest formatter, READY.md template, CLAUDE.md guardrails.

## 14. Tooling


### Browser & navigation

Two-tier strategy — `browser-use` explores, Playwright executes:

1. **First visit / unknown portal** → `browser-use` skill. Goal-driven ("find the application status on this page"), survives layout changes, no script to write. Slower and token-heavy, but zero setup.
2. **Recording step** → after a successful `browser-use` run, a `script-recorder` agent watches the trace (DOM selectors, clicks, waits the agent used) and emits a Playwright script to `scripts/portals/<company>.py`. Stored alongside a fixture of the expected DOM so we can detect drift.
3. **Subsequent visits** → Playwright runs headless on cron. Cheap, deterministic, fast.
4. **Drift detection** → if the Playwright script fails (selector miss, timeout), `status-tracker` falls back to `browser-use` for that portal, then re-records the script. Self-healing without manual maintenance.

Headless by default for cron; headed only during initial recording so the user can sanity-check. For sites that block headless (some ATS, LinkedIn), use Playwright with a persistent profile + `xvfb`-style virtual display.

Static job boards (Greenhouse, Lever, Ashby) expose JSON — skip the browser entirely and use `requests`.

### PDF rendering

- **Engine:** Typst — single binary, ms-fast, produces ATS-clean tagged PDFs (text extracts cleanly via `pdftotext`).
- **Template:** [`basic-resume`](https://typst.app/universe/package/basic-resume) from Typst Universe. Imported via `#import "@preview/basic-resume:0.2.8": *` (pin the version in `profile/resume_templates/main.typ`). It already exposes the section helpers we need: `#edu`, `#work`, `#project`, `#extracurriculars`, plus a header with name/contact slots.
- **How tailoring fits the template:** `resume-tailor` does *not* generate Typst from scratch. It produces a structured `data/jobs/<id>/resume.json` (header, skills, ordered work bullets, ordered projects, education) — `render_resume.py` injects that JSON into a thin Typst wrapper that `#import`s `basic-resume` and emits `resume.pdf`. Keeping data and presentation separate means template upgrades don't break tailored content, and the same JSON can render to other templates later.
- **ATS validation gate:** after each render, `render_resume.py` runs `pdftotext resume.pdf -` and checks that (a) all required JD keywords from `jd.parsed.json` are present in the extracted text and (b) section order matches the source JSON. Failure aborts the apply flow and writes `data/jobs/<id>/render_error.md`.
- **Templates dir:** `profile/resume_templates/` holds the Typst wrapper(s); the package itself is fetched on first run via Typst's package manager (no vendoring needed).
- **Fallback:** RenderCV (LaTeX-based, ATS-tuned) only if Typst is unavailable on the host — same JSON input, different renderer.

### Email status (opt-in)

`mcp__claude_ai_Gmail__*` tools, gated by `preferences.yaml: gmail_enabled: true`.

### LinkedIn

URL generation only — no automation or scraping. Stays within ToS and avoids account risk.

## 15. Open decisions for the user

- **Auto-submit?** **Disabled in v1.** All applies go through the TUI → `open_apply_session` RPC, which spawns an interactive Claude Code session the user supervises. Re-enable later only after the recorded-Playwright library is mature.
- **TUI transport:** Unix socket (default) vs. localhost HTTP. Socket is simpler and avoids port conflicts; HTTP is easier to debug with `curl`.
- **TUI language/framework:** out of scope for this plan, but the contract (§9.8) is language-agnostic. Reasonable picks: Textual (Python, sits next to the scripts), Bubble Tea (Go, fast), Ratatui (Rust).
- **Gmail MCP for status?** Off by default; needs explicit opt-in.
- **Resume renderer:** Typst (recommended, faster) vs. Pandoc/LaTeX.
- **Gap threshold:** default 3 — raise if noisy.
- **Fit-score threshold:** default 70 — tune after first week.
