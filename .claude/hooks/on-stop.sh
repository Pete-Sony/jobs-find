#!/usr/bin/env bash
set -u
cd "${CLAUDE_PROJECT_DIR:-$(pwd)}"
python scripts/print_digest.py --on-stop >/dev/null 2>&1 || true
exit 0
