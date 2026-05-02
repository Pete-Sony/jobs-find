# Jobs TUI — OpenTUI implementation plan

Concrete plan for building the consumer side of §9.8 of `PLAN.md` using [OpenTUI](https://github.com/sst/opentui). This plan covers only the TUI app; the producer side (skills, agents, hooks, `tui_bridge.py`, `events.jsonl`, `index.json`) is owned by `PLAN.md` and treated here as a fixed contract.

## 1. Why OpenTUI

- TypeScript/JS — same toolchain as the rest of any future web dashboard, easy to share types with `index.json`'s schema.
- React-style declarative components with a real reconciler — list/detail/tail panes compose cleanly.
- Built-in support for split layouts, focus management, scrollable lists, and live-updating text — all of which §9.8 needs.
- Runs under Bun or Node; Bun is preferred (faster cold start, native TS, single binary install).

## 2. Stack

- **Runtime:** Bun ≥ 1.1
- **Framework:** `@opentui/core` + `@opentui/react`
- **Language:** TypeScript, strict mode
- **State:** plain React — `useState` / `useReducer` in `<App/>`, passed down. No external state.
- **File watching:** `chokidar` for `data/index.json` + tail of `data/events.jsonl`
- **RPC client:** plain `net.createConnection` to the Unix socket at `data/tui/bridge.sock` (HTTP fallback to `127.0.0.1:7711`), framed JSON-RPC 2.0
- **PDF preview:** shell out to `pdftotext -layout` and render in a scroll pane (no embedded PDF viewer in a TTY)
- **Markdown rendering:** `marked` + `marked-terminal` for `READY.md` / dossier panes

## 3. Directory layout

The TUI lives next to the rest of the project so it can be invoked as `bun run tui` from the repo root.

```
jobs/
└── tui/
    ├── package.json
    ├── tsconfig.json
    ├── bun.lockb
    ├── src/
    │   ├── main.tsx                 # entrypoint, mounts <App/>
    │   ├── app.tsx                  # top-level layout + key router
    │   ├── state.ts                 # useReducer reducer + action types (jobs, filters, focus, sessions)
    │   ├── contract/
    │   │   ├── index-schema.ts      # zod schemas mirroring data/index.json
    │   │   ├── event-schema.ts      # zod schemas for events.jsonl kinds
    │   │   └── rpc.ts               # tui_bridge.py method types + client
    │   ├── io/
    │   │   ├── watch-index.ts       # chokidar on data/index.json → state
    │   │   ├── tail-events.ts       # line-by-line tail of events.jsonl → state
    │   │   └── bridge-client.ts     # Unix-socket JSON-RPC client
    │   ├── views/
    │   │   ├── job-list.tsx         # left pane: filterable table
    │   │   ├── job-detail.tsx       # right pane: TL;DR + score + READY.md
    │   │   ├── session-tail.tsx     # tab: live Claude session log
    │   │   ├── filter-bar.tsx       # top: status / company / score filters
    │   │   ├── help-overlay.tsx     # `?` keybinding cheatsheet
    │   │   └── status-bar.tsx       # bottom: counts, active session, errors
    │   ├── actions/
    │   │   ├── apply.ts             # spawn /apply-to-job session via RPC
    │   │   ├── research.ts          # spawn /company-research
    │   │   ├── recall.ts            # spawn /recall
    │   │   ├── refresh-statuses.ts  # spawn /refresh-statuses
    │   │   ├── mark-status.ts       # mark_status RPC
    │   │   └── archive.ts           # archive_job RPC
    │   ├── hooks/
    │   │   ├── use-keybindings.ts   # vim-style key handler
    │   │   └── use-poll-fallback.ts # 2s poll if chokidar fires nothing
    │   └── util/
    │       ├── paths.ts             # resolve repo root, sock path, pdf path
    │       ├── format.ts            # score color, age, status badges
    │       └── pdf-preview.ts       # pdftotext shellout cache
    └── tests/
        ├── contract.test.ts         # validates fixtures against zod schemas
        ├── state.test.ts            # reducer-style transitions
        └── tail-events.test.ts      # synthetic events.jsonl writes
```

## 4. Layout

```
┌ filter-bar ─────────────────────────────────────────────────────────┐
│ status:* score:>70 company: tag:                              q:?  │
├──────────────────────────────┬──────────────────────────────────────┤
│ job-list                     │ job-detail                           │
│   score  company   role  st  │   TL;DR (from dossier)               │
│ > 84     Stripe    BE    P   │   Score: 84  (skill 88, exp 72…)     │
│   78     Linear    FE    P   │   READY.md (rendered)                │
│   71     Acme      Plat  S   │   Apply URL · Resume PDF · Refs (5)  │
│                              │                                      │
├──────────────────────────────┴──────────────────────────────────────┤
│ session-tail (visible when a Claude session is active)              │
│ $ /apply-to-job stripe-be-eng-7af                                   │
│ … live stdout streaming via tail_session RPC …                      │
├─────────────────────────────────────────────────────────────────────┤
│ status-bar  142 jobs · 8 prepared · session: stripe-be-eng-7af ●    │
└─────────────────────────────────────────────────────────────────────┘
```

Single `<Box>` tree using OpenTUI's flex layout. The session-tail row is conditionally rendered with a fixed height (12 rows) and toggled with `t`.

## 5. Keybindings

Vim-flavored, all defined in one map in `use-keybindings.ts`.

| Key     | Action                                                      |
|---------|-------------------------------------------------------------|
| `j/k`   | move selection in job-list                                  |
| `gg/G`  | jump to top / bottom                                        |
| `/`     | focus filter-bar (free-text fuzzy across company+role+tags) |
| `f`     | cycle status filter (all → prepared → submitted → open …)   |
| `s`     | cycle sort (score desc / age / status)                      |
| `o`     | open `resume.pdf` via `open` (macOS) / `xdg-open` (Linux)   |
| `O`     | open `apply_url` in the default browser                     |
| `a`     | apply (spawn `/apply-to-job <job_id>`)                      |
| `A`     | apply with headed browser (env `BROWSER_HEADLESS=0`)        |
| `r`     | research company (`/company-research`)                      |
| `R`     | refresh statuses (`/refresh-statuses`)                      |
| `m`     | mark status (modal: prepared / submitted / screen / …)      |
| `x`     | archive job (modal: reason)                                 |
| `t`     | toggle session-tail pane                                    |
| `S`     | session list overlay (re-attach / stop)                     |
| `?`     | help overlay                                                |
| `q`     | quit (warns if a session is still running)                  |

## 6. Data flow

1. **On startup**, `watch-index.ts` reads `data/index.json` once, validates each row against `index-schema.ts` (zod), and seeds the state. Invalid rows are logged to `data/tui/tui.log` and skipped — never crash on producer drift.
2. **Watch loop:** chokidar `awaitWriteFinish` on `data/index.json`. On change, re-read and diff into the state (id-keyed map; React reconciliation handles the rest). The atomic-rename guarantee from §9.8 means we only ever read a complete file.
3. **Event tail:** open `data/events.jsonl` with `fs.createReadStream` from `position = stat.size`, then watch for appends. Parse line-delimited JSON, dispatch to per-kind reducers in the state. Used for: live score updates, "session.started" badge, "gap.guide_written" toast.
4. **Poll fallback:** if no chokidar event fires for 5s while the file mtime changed (rare on some fs), fall back to a 2s poll. This is the only concession to "the watcher might miss it."
5. **Outbound RPC:** every action (apply, research, mark-status, archive, tail-session, stop-session) goes through `bridge-client.ts`. The client lazy-connects, queues requests, and reconnects with backoff if the socket disappears. Errors surface as a toast in the status bar — never crash the UI.
6. **Session tail:** `tail_session` RPC streams chunks; we render the last N=2000 lines in a scroll buffer with auto-follow toggleable by `End`.

## 7. Contract validation

Producer drift will happen — `PLAN.md` will gain fields, scripts will rename keys. The TUI handles this without becoming brittle:

- All reads (`index.json` rows, event lines, RPC responses) pass through zod parsers.
- Schemas use `.passthrough()` so unknown fields don't error; only required fields are checked.
- A single `contract/version.ts` records the index schema version the TUI was built against. On mismatch, the status bar shows `contract: v3 (TUI knows v2 — some fields may be missing)` instead of bailing.
- `tests/contract.test.ts` runs against fixtures captured from a real `data/jobs/*` tree so the build fails fast when the producer schema is incompatible.

## 8. Session management

- The TUI never spawns `claude` itself. It only calls `open_*_session` RPCs. This matches §9.8's "the bridge is the only place that spawns Claude Code processes."
- `data/tui/sessions.json` (written by the bridge) is read on startup so the TUI can re-attach to live sessions after a TUI restart.
- The session-tail pane subscribes via `tail_session` and renders incrementally. Closing the pane only unsubscribes; the underlying session keeps running.
- Quit (`q`) with active sessions: prompt with "N session(s) still running. Detach (d) or stop all (S)?" — never auto-kill.

## 9. Build order

1. **Skeleton + contract** — `package.json`, `tsconfig`, zod schemas, fixture-driven tests. App boots, reads `index.json`, prints row count, exits.
2. **Job list + detail** — render the two main panes, `j/k` navigation, score/status formatting.
3. **Filters + sort** — filter-bar with `/`, `f`, `s`. All filter state in the state.
4. **READY.md / dossier rendering** — markdown via `marked-terminal`, scrollable.
5. **Resume / apply-url openers** — `o`, `O` keys; cross-platform open shellout.
6. **RPC client** — Unix socket JSON-RPC, retry/backoff, error toasts.
7. **Apply / research / recall actions** — `a`, `r`, recall modal. Status bar reflects "session started."
8. **Event tail** — incremental updates from `events.jsonl`. Visible effect: a new `job.scored` event highlights the row.
9. **Session-tail pane** — `tail_session` streaming, follow-mode, `t` toggle.
10. **Mark-status / archive modals** — `m`, `x` with form input.
11. **Help overlay + status bar polish** — `?`, contract-version indicator, error log link.
12. **Packaging** — `bun build --compile` to a single binary `tui/dist/jobs-tui` and a top-level `bun run tui` script.

Stops 1–4 are usable as a read-only browser; stops 5–12 add the action surface. Each stop ends with the app still launching cleanly — no big-bang merges.

## 10. Tradeoffs vs. alternatives

- **Textual (Python):** would sit closer to `scripts/`, share the `tui_bridge.py` runtime. Rejected because OpenTUI's React model fits the live-updating list/detail/tail layout better and TypeScript gives us shared types with the JSON contract.
- **Bubble Tea (Go):** fastest, single static binary. Rejected because Elm-style update functions get painful for the multi-pane state we need, and we'd lose ergonomic JSON typing.
- **Ratatui (Rust):** great runtime, but build/iteration loop is slower than Bun's. Save for a v2 if performance ever matters (it won't — a job list has hundreds of rows, not millions).

## 11. Open decisions

- **Bundle or system Bun?** Ship `bun run tui` requiring system Bun (simpler) vs. `bun build --compile` to a static binary (one-step install, larger artifact). Default: ship the script, add the compiled binary in stop 12 if install friction shows up.
- **Theme:** default to OpenTUI's built-in dark theme; expose a single `JOBS_TUI_THEME=light|dark` env var.
- **Mouse:** off by default (TTY purists). Enable with `JOBS_TUI_MOUSE=1` — OpenTUI supports it natively but key-only is the design center.
