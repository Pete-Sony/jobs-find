#!/usr/bin/env bash
# Routes PostToolUse Write events to the right script based on the file path.
# Reads tool_input.file_path from stdin JSON. Always exits 0 so a hook glitch
# never blocks the agent.
set -u
cd "${CLAUDE_PROJECT_DIR:-$(pwd)}"

INPUT=$(cat)
FILE_PATH=$(printf '%s' "$INPUT" | python3 -c 'import sys,json
try:
    d = json.load(sys.stdin)
    print(d.get("tool_input",{}).get("file_path",""))
except Exception:
    print("")')

[ -z "$FILE_PATH" ] && exit 0

# Strip leading repo path so globs work the same whether absolute or relative.
REPO="${CLAUDE_PROJECT_DIR:-$(pwd)}"
REL="${FILE_PATH#$REPO/}"

case "$REL" in
  data/jobs/*/gaps.json)
    python scripts/gap_log.py bump-from-file "$FILE_PATH" >/dev/null 2>&1 || true
    ;;
  data/jobs/*/score.json)
    python scripts/reindex.py >/dev/null 2>&1 || true
    python scripts/emit_event.py job.scored --path "$FILE_PATH" >/dev/null 2>&1 || true
    ;;
  data/jobs/*/READY.md)
    python scripts/emit_event.py job.ready --path "$FILE_PATH" >/dev/null 2>&1 || true
    ;;
  data/jobs/*/resume.pdf)
    python scripts/emit_event.py job.tailored --path "$FILE_PATH" >/dev/null 2>&1 || true
    ;;
  data/company_research/*/dossier.md)
    python scripts/emit_event.py dossier.written --path "$FILE_PATH" >/dev/null 2>&1 || true
    ;;
  data/tracker.jsonl)
    python scripts/reindex.py >/dev/null 2>&1 || true
    python scripts/emit_event.py job.status_changed --path "$FILE_PATH" >/dev/null 2>&1 || true
    ;;
esac

exit 0
