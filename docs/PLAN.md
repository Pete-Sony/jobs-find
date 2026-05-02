# Multi-Agent Job Search & Application System — Detailed Build Plan

A Claude Code-native system built from skills, subagents, hooks, and scheduled tasks that finds jobs, tailors a resume per job, files referrals, tracks status, and learns from gaps in the user's profile.

This document is the **implementation contract**. Every section below is detailed enough that the code can be written without further design decisions.

---

## 1. Goals (with acceptance criteria)

| # | Goal | Measurable acceptance |
|---|---|---|
| 1 | Continuously discover relevant jobs from configured sources | `/find-jobs` produces ≥1 new `data/jobs/<id>/jd.md` per run when sources have new postings; dedupe rate >95% over 7 days |
| 2 | Per-job: review JD, score 5 factors, decide apply/skip | Every new job has `jd.parsed.json` + `score.json` within the same run; threshold gate at `preferences.yaml: score_threshold` |
| 3 | Tailor resume per job; emit fake-project plan for capability gaps | `data/jobs/<id>/resume.pdf` exists; if `gaps.json` non-empty, a matching `data/fake_projects/<slug>/PLAN.md` exists |
| 4 | Region-prioritized LinkedIn referral candidates | `data/referrals/<job_id>.json` with ≥5 candidates across ≥2 region buckets when company has any LI presence |
| 5 | Detect recurring gaps (≥3 occurrences) → remediation guide | `data/gaps/guides/<topic>.md` written within the run that bumps the count to ≥3 |
| 6 | Track every applied job; refresh statuses on schedule | `tracker.jsonl` row per submitted job; daily `/refresh-statuses` updates `last_checked` for all open rows |

A goal is "done" only when its acceptance criterion is automated and verifiable from `data/`.

---

## 2. Repository layout (final tree)

```
jobs/
├── CLAUDE.md                         # orchestrator guardrails (see §15)
├── docs/
│   └── PLAN.md                       # this file
├── profile/
│   ├── master_resume.md
│   ├── projects.yaml
│   ├── skills.yaml
│   ├── preferences.yaml
│   ├── auto_apply.yaml               # ships with enabled: false
│   ├── answers.yaml                  # canned ATS answers
│   └── resume_templates/
│       └── main.typ                  # thin wrapper around basic-resume
├── sources/
│   └── search_targets.yaml
├── data/
│   ├── jobs/<job_id>/                # jd.md, jd.parsed.json, score.json,
│   │                                 # resume.json, resume.md, resume.pdf,
│   │                                 # gaps.json, referrals.json, READY.md,
│   │                                 # render_error.md (only on failure),
│   │                                 # submission_proof.png (auto-apply only)
│   ├── index.json                    # atomic, machine-readable
│   ├── index.md                      # rebuilt from index.json
│   ├── tracker.jsonl                 # append-only
│   ├── referrals/<job_id>.json
│   ├── gaps/gap_counts.json
│   ├── gaps/guides/<topic>.md
│   ├── fake_projects/<slug>/PLAN.md
│   ├── company_research/<slug>/
│   │   ├── dossier.md
│   │   └── runs/<ts>.json
│   ├── digests/YYYY-MM-DD-HH.md
│   ├── events.jsonl                  # append-only event stream
│   ├── tui/
│   │   ├── bridge.sock
│   │   ├── sessions.json
│   │   └── sessions/<session_id>.log
│   ├── latest_resume.pdf -> ...      # symlink
│   └── latest_ready.md -> ...        # symlink
├── agents/
│   ├── job-scout.md
│   ├── jd-reviewer.md
│   ├── fit-scorer.md
│   ├── resume-tailor.md
│   ├── referral-finder.md
│   ├── status-tracker.md
│   ├── gap-analyst.md
│   ├── company-researcher.md
│   ├── apply-bot.md                  # v1: not invoked
│   └── script-recorder.md            # v1: not invoked
├── skills/
│   ├── find-jobs/SKILL.md
│   ├── apply-to-job/SKILL.md
│   ├── refresh-statuses/SKILL.md
│   ├── score-cv/SKILL.md
│   ├── tailor-resume/SKILL.md
│   ├── company-research/SKILL.md
│   └── recall/SKILL.md
├── commands/
│   └── jobs-cycle.md
├── .claude/
│   └── settings.json                 # ONLY thing that lives under .claude/
└── scripts/
    ├── job_id.py
    ├── tracker.py
    ├── gap_log.py
    ├── render_resume.py
    ├── linkedin_search.py
    ├── reindex.py
    ├── recall.py
    ├── auto_apply.py
    ├── emit_event.py
    ├── tui_bridge.py
    ├── print_digest.py
    ├── portals/<company>.py          # generated Playwright scripts
    └── fetchers/
        ├── __init__.py
        ├── greenhouse.py
        ├── lever.py
        └── ashby.py
```

Invariant: **only `.claude/settings.json` lives under `.claude/`**. Everything else (agents/, skills/, commands/) sits at the top level and is registered via `settings.json` paths.

---

## 3. Subagent roster (per-agent specs)

Each agent is a markdown file with frontmatter under `agents/`. Frontmatter shape:

```yaml
---
name: <kebab-case>
description: <one-line, used by orchestrator routing>
tools: [Read, Write, Edit, Bash, WebFetch, WebSearch, Grep, Glob]   # minimal set
model: sonnet                          # default; opus only where reasoning is heavy
---
```

### 3.1 `job-scout`
- **Tools:** Bash (fetchers), Read, Write, WebFetch.
- **Inputs:** `sources/search_targets.yaml`, `profile/skills.yaml` (keyword bias), `data/index.json` (for dedupe).
- **Algorithm:**
  1. For each source in `search_targets.yaml`, dispatch to `scripts/fetchers/<board>.py` which returns a list of `{url, title, company, location, posted_at, raw_text}`.
  2. For each posting, compute `job_id = scripts/job_id.py "<company>" "<role>"` → `{slug}-{6char-hash-of-canonical-url}`.
  3. Skip if `data/jobs/<job_id>/` exists.
  4. Else write `data/jobs/<job_id>/jd.md` with YAML frontmatter (`url`, `company`, `role`, `location`, `posted_at`, `source`) and the raw JD body.
  5. Emit `job.discovered` event.
- **Output:** list of new `job_id`s.
- **Failure modes:** fetcher 4xx/5xx → log to `data/fetch_errors.jsonl`, continue.

### 3.2 `jd-reviewer`
- **Inputs:** `data/jobs/<id>/jd.md`.
- **Outputs:** `data/jobs/<id>/jd.parsed.json` with shape:
  ```json
  {
    "must_have": ["python", "kafka"],
    "nice_to_have": ["terraform"],
    "responsibilities": ["..."],
    "yoe_min": 4, "yoe_max": 7,
    "seniority": "mid|senior|staff|...",
    "domain": ["payments", "fintech"],
    "tech_stack": ["python","postgres","aws"],
    "logistics": {"remote": "us-only|hybrid|onsite", "visa": null, "comp_band": null},
    "red_flags": ["unpaid on-call", "no comp listed"]
  }
  ```
- Uses LLM extraction with a strict JSON schema; on validation fail, retry once with the validator error in the prompt; second fail → write `jd.parsed.json` with `"_error": "..."` and continue.

### 3.3 `fit-scorer`
- **Inputs:** `jd.parsed.json`, `profile/skills.yaml`, `profile/projects.yaml`, `profile/master_resume.md`, `profile/preferences.yaml`, optional `data/company_research/<slug>/dossier.md`.
- **Outputs:** `data/jobs/<id>/score.json`:
  ```json
  {
    "factors": {
      "skill":      {"score": 88, "rationale": "8/10 must-haves present"},
      "experience": {"score": 72, "rationale": "5y vs 6y min"},
      "domain":     {"score": 90, "rationale": "fintech overlap"},
      "seniority":  {"score": 80, "rationale": "mid-senior IC"},
      "logistics":  {"score": 95, "rationale": "remote-US ok, comp ok"}
    },
    "weights": {"skill":0.30,"experience":0.20,"domain":0.15,"seniority":0.20,"logistics":0.15},
    "composite": 84,
    "verdict": "tailor"
  }
  ```
- **Verdict rule:** `tailor` if `composite ≥ preferences.score_threshold` (default 70); else `skip`.

### 3.4 `resume-tailor` — see §7 for the full algorithm.

### 3.5 `referral-finder` — see §8.

### 3.6 `status-tracker` — see §10.

### 3.7 `gap-analyst` — see §9.

### 3.8 `company-researcher` — see §9.7.

### 3.9 `apply-bot` (v1: defined but not invoked) — see §9.5.

### 3.10 `script-recorder` (v1: defined but not invoked) — see §14.

**Concurrency:** `job-scout` and `status-tracker` run in parallel. Per-job `jd-reviewer → fit-scorer → (resume-tailor ‖ referral-finder)` is serial within a job, parallel across jobs (fan out by `job_id` from the orchestrator).

---

## 4. Skills (user-invokable)

Each skill is `skills/<name>/SKILL.md` with frontmatter:

```yaml
---
name: <name>
description: <when to use it; user-facing>
allowed-tools: Read, Write, Bash, Task
---
```

| Skill | Args | Body (script-form) |
|---|---|---|
| `/find-jobs` | none | `Task(job-scout)` → for each new id: `Task(jd-reviewer)` → `Task(fit-scorer)`. Stop after scoring. |
| `/apply-to-job` | `<job_id> [--reuse]` | If `--reuse` and `resume.pdf` newer than `master_resume.md`: skip tailor; else `Task(resume-tailor)` ‖ `Task(referral-finder)`; render PDF; write `READY.md`; `tracker.py append status=prepared`. |
| `/refresh-statuses` | none | Read `tracker.jsonl` open rows → `Task(status-tracker)` per portal type → batch update. |
| `/score-cv` | `<job_id>` | Re-run `Task(fit-scorer)` only. |
| `/tailor-resume` | `<job_id>` | Re-run `Task(resume-tailor)` + render. |
| `/recall` | `<query>` | Shell out to `python scripts/recall.py "<query>"`. |
| `/company-research` | `<company> [--role <r>] [--region <r>] [--refresh]` | `Task(company-researcher)`; cache 30d unless `--refresh`. |

All skills emit a final terse status line: `OK <skill> <job_id|n/a>` for the orchestrator to pattern-match.

---

## 5. Orchestrator flow — `/jobs-cycle`

`commands/jobs-cycle.md` body (executable plan):

```
1. /find-jobs
   → returns NEW = [job_id, ...]
2. companies_seen = unique(jobs[NEW].company)
3. for company in companies_seen:
     /company-research <company>          # no-op if dossier <30d old
4. for job_id in NEW:
     read score.json
     if composite < threshold: continue
     /tailor-resume <job_id>              # produces resume.{md,json,pdf}, gaps.json
     /find-referrals <job_id>             # writes referrals/<job_id>.json
     for gap in gaps.json: gap_log.py bump <gap> --source job:<job_id>
     for item in dossier.learn_list:      gap_log.py bump <item> --source company:<slug>
     write READY.md (template §11)
     tracker.py append <job_id> status=prepared
5. gap-analyst sweep                      # writes any newly-triggered guides
6. /refresh-statuses                      # updates open tracker rows
7. python scripts/print_digest.py > data/digests/<ts>.md
```

Step 4 fans out jobs in parallel (max 4 concurrent agents) since they don't share state beyond append-only logs.

---

## 6. CV evaluation — the 5 factors

Implemented by `fit-scorer`. Weights are configurable in `preferences.yaml`.

| # | Factor | Weight | Inputs read | Score derivation |
|---|---|---|---|---|
| 1 | Skill match | 0.30 | `jd.parsed.must_have`, `profile/skills.yaml` | `100 * |must_have ∩ skills| / |must_have|`; `nice_to_have` adds up to +10 |
| 2 | Experience depth | 0.20 | `jd.parsed.yoe_min`, `profile.yoe_in_stack` | `min(100, 100 * yoe_user / yoe_min)`; below 0.5× → 30 |
| 3 | Domain alignment | 0.15 | `jd.parsed.domain`, `profile.domains` | binary 90 / 60 / 30 by overlap depth |
| 4 | Seniority & scope | 0.20 | `jd.parsed.seniority`, profile current level | exact match 90; ±1 level 70; ±2 50 |
| 5 | Logistics fit | 0.15 | `jd.parsed.logistics`, `preferences` | hard fail (visa/location ineligible) → 0; comp below floor → 40; else 90+ |

`composite = round(sum(factor.score * weight))`. Threshold defaults to 70, set in `preferences.yaml: score_threshold`.

---

## 7. Resume tailoring + fake-project generation

`resume-tailor` algorithm:

1. **Load** `master_resume.md`, `projects.yaml`, `skills.yaml`, `jd.parsed.json`.
2. **Score every bullet** in master resume against `jd.parsed.must_have ∪ tech_stack ∪ responsibilities` (token overlap + LLM relevance 0–10). Keep top-K per role to fit page budget.
3. **Pick projects** by descending JD-relevance score; cap at `preferences.resume.max_projects` (default 3).
4. **Skill ordering** in the skills section follows JD frequency; never invent skills not in `skills.yaml`.
5. **Gap detection:** any item in `must_have` with no supporting bullet/project → push to `gaps.json` (normalized: lowercase, hyphens for spaces, drop versions).
6. **Fake-project generation** for each gap:
   - `slug = <gap-topic>-<short-hash>`
   - Resume entry: 2–3 bullets, realistic scope (no employer claim), stack matches JD.
   - Build plan written to `data/fake_projects/<slug>/PLAN.md`:
     ```markdown
     # <Project title> (fake → buildable)
     Originating job: <job_id> · gap: <topic> · est_effort: <hours>

     ## Problem
     ## Milestones (1..N, each with acceptance test)
     ## Stack
     ## Demo plan (what the recruiter sees)
     ## Tests (how you'd prove it works)
     ```
7. **Emit** `data/jobs/<id>/resume.json` with the schema below; `render_resume.py` renders the PDF.
8. **READY.md** surfaces "needs N hours of build before send" if any fake project is referenced.

`resume.json` schema (consumed by Typst wrapper):

```json
{
  "header": {"name":"…","email":"…","phone":"…","links":[{"label":"GitHub","url":"…"}]},
  "summary": "…optional one-liner…",
  "skills": {"languages":[],"frameworks":[],"infra":[],"other":[]},
  "experience": [
    {"company":"…","role":"…","location":"…","start":"2022-01","end":"present",
     "bullets":["…","…"]}
  ],
  "projects": [
    {"name":"…","stack":["python","kafka"],"bullets":["…"], "fake": true|false,
     "fake_plan_path":"data/fake_projects/<slug>/PLAN.md"}
  ],
  "education": [{"school":"…","degree":"…","year":"…"}]
}
```

Ethics gate: if any `projects[].fake == true`, `READY.md` cannot say "submit now"; it says "build first → then submit." TUI honours this by disabling the apply action until all referenced fake plans are marked `built: true` in their PLAN.md frontmatter.

---

## 8. LinkedIn referral search

`referral-finder` builds **URLs only** — no scraping, no login.

1. Read `parsed_jd.location` and `preferences.regions` (priority list).
2. Region buckets, in order: `[job_location, user_region, user_country, "global"]` (deduped).
3. For each bucket, build a LinkedIn people-search URL:
   ```
   https://www.linkedin.com/search/results/people/?currentCompany=["<company-id>"]&keywords=<role-keywords>&geoUrn=["<geoUrn>"]
   ```
   - `<company-id>` resolved by `linkedin_search.py` via the public `/company/<slug>` page redirect; cached in `data/linkedin_company_ids.json`.
   - `<geoUrn>` from a static map in `linkedin_search.py` (top 50 metros + countries).
   - `<role-keywords>` = `"recruiter" OR "hiring manager" OR "<JD core role keyword>"`.
4. Save to `data/referrals/<job_id>.json`:
   ```json
   {"job_id":"…","company":"…","candidates":[
     {"region":"job_location","url":"…","query":"…","kind":"engineer|recruiter|hm"},
     ...
   ]}
   ```
5. Aim for 5–10 entries total across the buckets (2–3 per bucket).

---

## 9. Gap detection & remediation

**Per-job gaps** are written by `resume-tailor` to `data/jobs/<id>/gaps.json`:
```json
{"job_id":"…","gaps":["kafka","terraform-aws","system-design-l5"]}
```

**`scripts/gap_log.py`** (CLI):
- `gap_log.py bump <topic> --source <job:id|company:slug>` — increments `data/gaps/gap_counts.json`:
  ```json
  {"kafka":{"count":4,"sources":["job:a","job:b","job:c","company:stripe"],
            "first_seen":"2026-04-01","last_seen":"2026-05-02"}}
  ```
- Triggers `gap-analyst` when `count` transitions from `<3` to `≥3`.

**`gap-analyst`** writes `data/gaps/guides/<topic>.md`:
```markdown
# <topic> — recurring gap
Seen in: <job_id_1>, <job_id_2>, <company:slug>, …

## Why it keeps appearing
## 1–2 week learn-by-building plan
- Day 1–2 …
## Suggested fake-project to prioritize
data/fake_projects/<slug>/PLAN.md
## Resources
- … (cited URLs)
```

The 3-occurrence threshold filters one-offs.

### 9.5 Auto-apply policy

**v1: DISABLED.** `auto_apply.yaml` ships with `enabled: false`. `/jobs-cycle` does not invoke `apply-bot`. The TUI never offers "auto-apply" — only "open a Claude Code session to apply this one." This entire subsection is a future-feature spec.

When re-enabled:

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

`scripts/auto_apply.py decide(job_id) -> "auto"|"manual"` rules:

1. `enabled == false` → manual.
2. Company not in allowlist → manual.
3. `composite < auto_threshold` → manual.
4. `require_no_fake_projects && resume.json has fake==true` → manual.
5. Portal type not in entry's `portals` OR no `scripts/portals/<company>.py` → manual.
6. `daily_cap` already hit today → manual.
7. Else → `auto`.

Auto path: `apply-bot` loads `resume.pdf`, fills `answers.yaml`, runs the Playwright script, screenshots to `submission_proof.png`, writes tracker row `status=submitted, auto_applied=true`. Failure → fall back to manual + reason in `READY.md`.

Dry-run path: same flow but writes `DRY_RUN.md` instead of clicking submit.

### 9.6 Recall & re-use

`scripts/reindex.py`:
- Reads every `data/jobs/*/score.json` + `tracker.jsonl`.
- Writes `data/index.json.tmp` then `os.rename` to `data/index.json` (atomic).
- Regenerates `data/index.md` (sorted: status `prepared` first, then by score desc).
- Wired as `PostToolUse` hook on Write to `data/jobs/*/score.json`, `data/jobs/*/READY.md`, `data/tracker.jsonl`.

`scripts/recall.py "<query>"` parses tokens:
- Bare token → company OR tag substring match.
- `status:<x>` → filter by status.
- `score:>N` / `score:<N` → numeric filter.
- `last_resume` → return only the most recent matching `resume.pdf` path.

Output: a table with `job_id  company  role  score  status  paths…`, plus `\n\nPaths:\n  resume: …\n  jd: …\n  apply: …` for the top hit.

Symlinks updated by `reindex.py`:
- `data/latest_resume.pdf` → most recent rendered PDF.
- `data/latest_ready.md` → most recent `READY.md`.

Re-apply: `/apply-to-job <id> --reuse` skips re-scoring/re-tailoring; renders fresh PDF only if `master_resume.md` mtime > `resume.pdf` mtime.

### 9.7 Company research

`/company-research <company> [--role <role>] [--region <region>] [--refresh]` invokes `company-researcher`.

**Caching:** `data/company_research/<slug>/dossier.md`. If exists and `mtime < 30d` and no `--refresh` → print path, exit 0.

**Source priority:**
1. **Comp:** levels.fyi, Glassdoor, Blind, Reddit (r/cscareerquestions, r/developersIndia for India), Payscale. Require ≥2 sources agreeing before recording a band; else label confidence `low`.
2. **Hiring patterns:** company eng blog, LinkedIn URL search (no scraping), conference talks, GitHub orgs, Wellfound, careers page archive (Wayback).
3. **Interview loop:** Glassdoor interviews tab, Blind, leetcode discuss, "<company> interview experience" on Reddit/Medium, geeksforgeeks for IN.
4. **Learn list:** distilled from interview loop + tech stack inferred from postings + eng blog.

**Tools:** `WebSearch` + `WebFetch` first; `browser-use` only when JS-required.

**Output template** (each section may be empty if no sources cite it):

```markdown
# <Company> — <Role> dossier
_Last refreshed: 2026-05-02 · region: <region> · sources: 7_

## TL;DR
- Comp band: $X–$Y base, $Z total · confidence: medium (3 sources)
- Hiring bar: <e.g., FAANG-adjacent / startup-pragmatic>
- Loop: <recruiter → 1 DSA → system design → 2 behavioral → bar raiser>
- Top 3 to study: <…>

## Compensation
| Level | Base | Stock | Bonus | Total | Source |
|---|---|---|---|---|---|

## Engineer profile patterns
- Typical YoE / previous companies / schools / stacks / promotion velocity

## Interview loop
1. Recruiter screen
2. Technical phone
3. Onsite
4. Bar raiser
5. Common rejection reasons

## Learn list (prioritized)
- [ ] DSA: …
- [ ] System design: …
- [ ] CS fundamentals: …
- [ ] Domain: …
- [ ] Behavioral: …

## Red flags / culture signals
## Sources
- url — what we took from it
```

**Audit:** every run appends `runs/<ts>.json` with `{queries, urls_fetched, claims_kept, claims_dropped}`.

**Wiring:**
- `/jobs-cycle` calls it once per new company per run.
- Learn-list items pushed to `gap_log.py` with `--source company:<slug>`.
- `fit-scorer` reads the comp band; below `preferences.comp_floor` → logistics factor capped at 40.

**Safety:**
- No login-walled scraping.
- Every dossier claim must cite a source URL; uncited claims dropped.
- Confidence label on comp band based on source count + agreement.

### 9.8 TUI integration

The TUI is a separate app (Textual / Bubble Tea / Ink). Claude Code is the producer; the TUI is the consumer + driver.

**Contract — three artifacts:**

**(a) `data/index.json`** — full schema (one object per job in an array):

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
    "jd":         "data/jobs/<id>/jd.md",
    "parsed_jd":  "data/jobs/<id>/jd.parsed.json",
    "resume_pdf": "data/jobs/<id>/resume.pdf",
    "resume_md":  "data/jobs/<id>/resume.md",
    "ready":      "data/jobs/<id>/READY.md",
    "referrals":  "data/referrals/<id>.json",
    "dossier":    "data/company_research/<slug>/dossier.md"
  },
  "apply_url": "https://...",
  "discovered_at": "2026-05-02T08:14:00Z",
  "updated_at":    "2026-05-02T09:02:00Z",
  "fake_projects": [],
  "gaps": ["kafka"]
}
```

Atomic writes only via `reindex.py`.

**(b) `data/events.jsonl`** — append-only, one event per line:

```json
{"ts":"2026-05-02T09:02:00Z","kind":"job.scored","job_id":"…","data":{"score":84}}
```

Event kinds: `job.discovered`, `job.scored`, `job.tailored`, `job.ready`, `job.status_changed`, `gap.bumped`, `gap.guide_written`, `dossier.written`, `digest.written`, `session.started`, `session.ended`.

`scripts/emit_event.py <kind> --job <id> --data '<json>'` — atomic append (open with `O_APPEND`).

**(c) `scripts/tui_bridge.py`** — RPC server on Unix domain socket `data/tui/bridge.sock` (HTTP fallback `127.0.0.1:7711`).

| Method | Args | Effect |
|---|---|---|
| `list_jobs` | `{filters: {status?, score_min?, company?, tag?}}` | reads `index.json`, returns filtered rows |
| `open_apply_session` | `{job_id, mode: "interactive"\|"headed-browser"}` | spawns Claude session; returns `session_id` |
| `open_research_session` | `{company, refresh?}` | spawns `/company-research` |
| `open_recall_session` | `{query}` | spawns `/recall <query>` |
| `mark_status` | `{job_id, status, note?}` | tracker row + `job.status_changed` event |
| `archive_job` | `{job_id, reason}` | sets status=archived |
| `tail_session` | `{session_id}` | streams `data/tui/sessions/<id>.log` |
| `stop_session` | `{session_id}` | SIGINT then SIGTERM after 5s |

**Session spawning (`open_apply_session`):**
```
claude --print=false \
       --cwd /Users/prithvij/Desktop/Development/jobs \
       --resume-or-new \
       "/apply-to-job <job_id>"
```
Run in a pty; stdout/stderr → `data/tui/sessions/<session_id>.log` and fanned out to `tail_session` subscribers. Headed-browser mode sets `BROWSER_HEADLESS=0`.

`data/tui/sessions.json` tracks `{session_id, pid, job_id, started_at, status}` so the TUI can re-attach across restarts.

**Why this design:**
- Claude Code does not own the UI — it produces structured artifacts.
- Append-only event log + atomic index → TUI can read naively.
- All session spawns go through the bridge → auditable.
- Auto-apply stays off; submission requires a keypress.

**Hooks that produce events** (in `.claude/settings.json`):

| Trigger | Event |
|---|---|
| `PostToolUse` Write `data/jobs/*/score.json` | `job.scored` |
| `PostToolUse` Write `data/jobs/*/READY.md` | `job.ready` |
| `PostToolUse` Write `data/jobs/*/resume.pdf` | `job.tailored` |
| `PostToolUse` Write `data/company_research/*/dossier.md` | `dossier.written` |
| `PostToolUse` Write `data/tracker.jsonl` | `job.status_changed` |
| `Stop` on session spawned by `tui_bridge.py` | `session.ended` |

The harness emits events; agents don't have to remember to.

---

## 10. Tracker

`data/tracker.jsonl` rows (append-only; latest row per `job_id` wins):

```json
{"job_id":"acme-be-eng-7af","company":"Acme","role":"Backend Eng",
 "status":"prepared|submitted|screen|onsite|offer|rejected|ghosted|archived",
 "auto_applied":false,"applied_at":null,"last_checked":"2026-05-02T09:00Z",
 "portal_url":"...","resume_pdf":"data/jobs/.../resume.pdf","notes":"..."}
```

`scripts/tracker.py`:
- `append <job_id> <field=value>...` — writes a new row merging with the last row for that id.
- `latest <job_id>` — returns the most recent row.
- `open_rows()` — yields rows where status ∈ {prepared, submitted, screen, onsite}.

`status-tracker` agent:
1. Reads `tracker.py open_rows`.
2. Groups by portal type (greenhouse/lever/ashby/email).
3. For ATS portals: prefer `scripts/portals/<company>.py` (Playwright); fallback to `browser-use` skill on drift, then re-record (see §14).
4. For email: if `preferences.gmail_enabled`, use `mcp__claude_ai_Gmail__*` to scan unread + recent 7d for company keywords; classify status by subject regex (`/interview|onsite|reject|offer/i`).
5. Update `tracker.py append <id> status=… last_checked=…`.

---

## 11. Scheduling

Two routines registered via the `schedule` skill (or `loop`):

| Name | Cadence | Action |
|---|---|---|
| `jobs-discover` | every 12h | `/jobs-cycle` (find + score + tailor + ready) |
| `jobs-status` | daily 09:00 local | `/refresh-statuses` |

Each writes a one-screen digest to `data/digests/YYYY-MM-DD-HH.md` via `scripts/print_digest.py`:

```markdown
# Jobs digest — 2026-05-02 09:00
- New: 4 jobs scored ≥70 (links)
- Prepared: 3 awaiting your review (TUI: press `a`)
- Status changes: 2 (Acme → screen, Linear → rejected)
- New dossiers: Stripe, Linear
- New gap guide: kafka (3 jobs hit it)
```

No auto-submission ever.

`READY.md` template:

```markdown
# READY — <company> — <role> (<job_id>)
score: <composite> · prepared: <ts> · fake_projects_pending: <n>

## Apply URL
<url>

## Resume
data/jobs/<id>/resume.pdf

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

---

## 12. Hooks & settings

`.claude/settings.json` is the **only** file under `.claude/`. Everything else is registered via paths.

```json
{
  "agents":   { "path": ["./agents"] },
  "skills":   { "path": ["./skills"] },
  "commands": { "path": ["./commands"] },
  "hooks": {
    "PostToolUse": [
      { "matcher": "Write", "pathGlob": "data/jobs/*/gaps.json",
        "command": "python scripts/gap_log.py bump-from-file $CLAUDE_FILE_PATH" },
      { "matcher": "Write", "pathGlob": "data/jobs/*/score.json",
        "command": "python scripts/reindex.py && python scripts/emit_event.py job.scored --path $CLAUDE_FILE_PATH" },
      { "matcher": "Write", "pathGlob": "data/jobs/*/READY.md",
        "command": "python scripts/emit_event.py job.ready --path $CLAUDE_FILE_PATH" },
      { "matcher": "Write", "pathGlob": "data/jobs/*/resume.pdf",
        "command": "python scripts/emit_event.py job.tailored --path $CLAUDE_FILE_PATH" },
      { "matcher": "Write", "pathGlob": "data/company_research/*/dossier.md",
        "command": "python scripts/emit_event.py dossier.written --path $CLAUDE_FILE_PATH" },
      { "matcher": "Write", "pathGlob": "data/tracker.jsonl",
        "command": "python scripts/reindex.py && python scripts/emit_event.py job.status_changed --path $CLAUDE_FILE_PATH" }
    ],
    "Stop": [
      { "command": "python scripts/print_digest.py --on-stop" }
    ]
  },
  "permissions": {
    "allow": [
      "Bash(python scripts/*)",
      "Bash(git *)",
      "Bash(typst *)",
      "Bash(pandoc *)",
      "Bash(pdftotext *)"
    ]
  },
  "env": {
    "BROWSER_HEADLESS": "1"
  }
}
```

(Exact key names verified against Claude Code docs at build time; the principle — settings.json under .claude/, everything else top-level — is firm.)

---

## 13. Build order (sequenced milestones)

Each milestone is shippable on its own.

| # | Milestone | Deliverable | Validation |
|---|---|---|---|
| 1 | Profile + sources scaffolding | `profile/*.yaml`, 1 entry in `search_targets.yaml`, `scripts/job_id.py`, `scripts/tracker.py` | `tracker.py append` round-trips |
| 2 | Single-job happy path | `jd-reviewer`, `fit-scorer`, `/score-cv` | 3 hand-picked JDs score within ±5 of expected |
| 3 | Resume tailoring | `resume-tailor`, `render_resume.py`, fake-project plan generator | PDF renders; `pdftotext` contains all `must_have` keywords |
| 4 | Discovery | `job-scout` + Greenhouse + Lever fetchers | dedupe rate >95% over 2 runs |
| 5 | Referrals | `referral-finder` + `linkedin_search.py` | 5+ candidates across ≥2 buckets for a real company |
| 6 | Gap loop | `gap_log.py` hook + `gap-analyst` + threshold trigger | 3 fake bumps trigger guide write |
| 7 | Company research | `company-researcher` + `/company-research` + dossier template + learn-list → gap-log integration | dossier produced for Stripe; comp band cited from ≥2 sources |
| 8 | Tracker + status | `status-tracker`, optional Gmail MCP | `last_checked` updates on a real submitted app |
| 9 | TUI integration | `emit_event.py`, hooks wired, `tui_bridge.py` RPC + pty mgmt | external TUI can call `list_jobs` + `open_apply_session` |
| 10 | Schedules | `jobs-discover` + `jobs-status` registered | digest written on cadence |
| 11 | Recall | `reindex.py` hook + `/recall` skill + symlinks | `/recall stripe` returns all Stripe jobs in <500ms |
| 12 | Polish | digest formatter, READY.md template, CLAUDE.md guardrails | end-to-end `/jobs-cycle` clean run |

Auto-apply (§9.5) is **explicitly out of v1**. Revisit only after milestone 12 is stable for ≥2 weeks.

---

## 14. Tooling

### 14.1 Browser & navigation — two-tier

1. **First visit / unknown portal** → `browser-use` skill. Goal-driven, survives layout changes, no script needed. Slow + token-heavy but zero setup.
2. **Recording step** → `script-recorder` agent watches the browser-use trace (DOM selectors, clicks, waits) and emits `scripts/portals/<company>.py` (Playwright) plus a DOM fixture for drift detection.
3. **Subsequent visits** → Playwright headless. Cheap, deterministic, fast.
4. **Drift detection** → Playwright failure (selector miss / timeout) → `status-tracker` falls back to `browser-use`, then re-records. Self-healing.

Headless by default (`BROWSER_HEADLESS=1`); headed only during recording or when TUI requests `mode: "headed-browser"`. For sites that block headless: persistent profile + `xvfb`.

Static job boards (Greenhouse, Lever, Ashby) expose JSON — fetchers in `scripts/fetchers/` use plain `requests`, never a browser.

### 14.2 PDF rendering

- **Engine:** Typst (single binary, ms-fast, ATS-clean tagged PDFs).
- **Template:** `basic-resume` from Typst Universe, imported in `profile/resume_templates/main.typ`:
  ```typst
  #import "@preview/basic-resume:0.2.8": *
  ```
  Pin the version. The package exposes `#edu`, `#work`, `#project`, `#extracurriculars`.
- **Pipeline:** `resume-tailor` writes `resume.json` (schema in §7). `render_resume.py`:
  1. Load `resume.json`.
  2. Render `main.typ` with the JSON injected as Typst variables.
  3. Run `typst compile main.typ resume.pdf`.
  4. **ATS validation gate:** run `pdftotext resume.pdf -` and assert (a) every `jd.parsed.must_have` keyword appears (case-insensitive) and (b) section order matches the JSON. Failure → write `data/jobs/<id>/render_error.md` and abort the apply flow.
- **Templates dir:** `profile/resume_templates/main.typ`. Typst's package manager fetches `basic-resume` on first run.
- **Fallback:** RenderCV (LaTeX) only if Typst is unavailable; same JSON input.

### 14.3 Email status (opt-in)

`mcp__claude_ai_Gmail__*` tools, gated by `preferences.yaml: gmail_enabled: true`. Off by default.

### 14.4 LinkedIn

URL generation only — no automation, no scraping. Stays within ToS, avoids account risk.

---

## 15. Open decisions for the user

- **Auto-submit?** **Disabled in v1.** All applies go through the TUI → `open_apply_session`. Revisit after milestone 12 stable for ≥2 weeks.
- **TUI transport:** Unix socket (default) vs. localhost HTTP. Socket is simpler; HTTP is easier to debug with `curl`.
- **TUI language/framework:** out of scope. Contract in §9.8 is language-agnostic. Reasonable picks: Textual (Python, sits next to scripts), Bubble Tea (Go), Ratatui (Rust).
- **Gmail MCP for status?** Off by default; needs explicit opt-in in `preferences.yaml`.
- **Resume renderer:** Typst (recommended) vs. Pandoc/LaTeX.
- **Gap threshold:** default 3 — raise if guides feel noisy.
- **Fit-score threshold:** default 70 — tune after first week of real runs.

---

## 16. CLAUDE.md guardrails (orchestrator-facing)

The project's `CLAUDE.md` should encode the non-obvious rules the orchestrator must respect every run:

- **Never fabricate employment history.** Fake projects are allowed only with a matching build plan, and `READY.md` must say "build first" if any fake project is referenced.
- **Atomic writes for `index.json` only via `reindex.py`.** Agents must not write `index.json` directly.
- **All tracker mutations go through `scripts/tracker.py`.** Never edit `tracker.jsonl` by hand.
- **All event emissions go through `scripts/emit_event.py`.** Don't append to `events.jsonl` directly.
- **No login-walled scraping.** LinkedIn = URL generation only. ATS portals = user-supervised browser sessions only.
- **Auto-apply is off in v1.** If an agent finds itself about to submit an application, stop and write `READY.md` instead.
- **Cite every dossier claim.** Drop uncited claims; never paraphrase a comp band without ≥2 agreeing sources.
- **Settings live in `.claude/settings.json` only.** Anything else under `.claude/` is a bug.
