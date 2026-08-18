#!/usr/bin/env bash
# Daily run: scan, value, write the digest, then notify if anything is catchable.
# Wire this to cron or launchd (see QUICKSTART.md).

set -uo pipefail

cd "$(dirname "$0")" || exit 1

PYTHON="./.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="python3"

STAMP="$(date +%Y-%m-%d)"
mkdir -p logs
LOG="logs/cron.log"
DIGEST="logs/digest_${STAMP}.md"

{
  echo "=== $(date -u +%Y-%m-%dT%H:%M:%SZ) starting daily run ==="
  "$PYTHON" -m src.cli scan
  "$PYTHON" -m src.cli valuate
  "$PYTHON" report_snapshot.py
} >> "$LOG" 2>&1

"$PYTHON" -m src.cli digest > "$DIGEST" 2>> "$LOG"
BODY="$("$PYTHON" -m src.cli digest --notify 2>> "$LOG")"

echo "$BODY" >> "$LOG"

# Only interrupt for something actionable.
case "$BODY" in
  *"nothing catchable"*) exit 0 ;;
esac

if command -v terminal-notifier >/dev/null 2>&1; then
  terminal-notifier -title "Domain radar" -message "$BODY" -open "file://$PWD/$DIGEST"
elif command -v osascript >/dev/null 2>&1; then
  # osascript takes a single line; collapse newlines and escape quotes.
  SAFE="$(printf '%s' "$BODY" | tr '\n' ' ' | sed 's/"/\\"/g')"
  osascript -e "display notification \"${SAFE}\" with title \"Domain radar\""
fi
