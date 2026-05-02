---
name: company-research
description: Research a company before applying or interviewing. Spawns the company-researcher agent to scrape comp data, engineer profile patterns, interview loops, and a prioritized learn-list, then writes a dossier to data/company_research/<slug>/dossier.md. Use when the user runs /company-research, when /jobs-cycle encounters a new company, or when the user asks "what should I know about <company>" / "what do they pay" / "what's their interview like".
---

# company-research

## Inputs

- `company` (required) — company name (string). Normalized to slug via `scripts/slugify.py`.
- `--role <role>` (optional) — defaults to the role from the most recent matching job in `data/index.json`, else "Software Engineer".
- `--region <region>` (optional) — defaults to `profile/preferences.yaml: primary_region`.
- `--refresh` (optional) — bypass the 30-day cache.

## Preconditions

1. Resolve the company slug. Check `data/company_research/<slug>/dossier.md`.
2. If it exists and `mtime < 30 days` and `--refresh` not passed → print the path and exit. Do not re-research.
3. Otherwise create `data/company_research/<slug>/` if missing.

## Procedure

Spawn the `company-researcher` agent with the resolved inputs. The agent:

1. Runs WebSearch + WebFetch across the source priority list in `docs/PLAN.md` §9.7. Use `browser-use` only when a target page requires JS. Never log in to gated sites.
2. Cross-references at least 2 sources before recording any compensation number; assigns `confidence: low|medium|high` based on agreement and source count.
3. Saves raw evidence to `data/company_research/<slug>/runs/<ISO-timestamp>.json` (one row per fetched URL with `url`, `title`, `excerpt`, `extracted_facts`).
4. Writes the dossier to `data/company_research/<slug>/dossier.md` using the template in §9.7. Every claim cites a source URL; uncited claims are dropped.
5. Appends each item from the dossier's "Learn list" to the gap log via `python scripts/gap_log.py --topic <topic> --source company:<slug>` so the §9 gap-analyst can trigger remediation guides when 3+ companies want the same thing.
6. Updates `data/index.json` for any job rows belonging to this company with `dossier: data/company_research/<slug>/dossier.md`.

## Output

Print to the user:
- The dossier path.
- The TL;DR block from the dossier (comp band, hiring bar, loop summary, top 3 study items).
- A note if any learn-list item just crossed the gap threshold.

## Failure modes

- If fewer than 2 sources for compensation → write the dossier with `comp: unknown · confidence: low` rather than fabricating a band.
- If the company has no public engineering footprint → write a minimal dossier flagging this as a signal in itself, and recommend reaching out for a referral before applying blind.
