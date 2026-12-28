#!/bin/bash
# Mail check: Claude reads new mail and the calendar, keeps todos.json current and puts
# tracker proposals into gmail_sync/pending.json (skill smart-update). After that it writes
# the change log and rebuilds the dashboard.
#
# Started by the dashboard button "Mail check" (tools/serve_dashboard.py) or by hand:
#
#   bash tools/smart_update.sh                 Opus, effort medium
#   bash tools/smart_update.sh --effort high   more thorough
#   bash tools/smart_update.sh --test          only check that Claude is logged in and
#                                              reaches Gmail (cheap, writes nothing)
#
# Needs the Gmail connector of your claude.ai account; Google Calendar is optional.
# Undo: python3 tools/smart_update_log.py list / undo <run>
#
# The dashboard service starts with an almost empty PATH, so the usual install places are
# added here, as in scrape_routine.sh.

set -u

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/.local/bin:$PATH:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
CLAUDE="${SMART_CLAUDE:-$(command -v claude || echo claude)}"
PYTHON="$(command -v python3 || echo python3)"
LOG="$PROJECT/logs/smart-update.log"
LOCK="$PROJECT/logs/smart-update.lock"

mkdir -p "$PROJECT/logs" "$PROJECT/gmail_sync"
cd "$PROJECT" || exit 1

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >>"$LOG"; }

EFFORT="${SMART_EFFORT:-medium}"
TEST_MODE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --test)   TEST_MODE=1 ;;
    --effort) shift; EFFORT="${1:-}" ;;
    *)        echo "Unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
case "$EFFORT" in
  low|medium|high) ;;
  *) echo "--effort must be low, medium or high" >&2; exit 2 ;;
esac

# Only one run at a time, whether from the button or the terminal. mkdir is atomic; an
# orphaned lock (crashed run) is recognised by its dead PID.
if ! mkdir "$LOCK" 2>/dev/null; then
  OLD="$(cat "$LOCK/pid" 2>/dev/null)"
  if [ -n "$OLD" ] && kill -0 "$OLD" 2>/dev/null; then
    echo "The mail check is already running (PID $OLD)." >&2
    exit 3
  fi
  rm -rf "$LOCK"
  mkdir "$LOCK" || exit 3
fi
echo $$ >"$LOCK/pid"
OUTPUT="$(mktemp "${TMPDIR:-/tmp}/smart-update.XXXXXX")"
trap 'rm -rf "$LOCK" "$OUTPUT"' EXIT

if [ $TEST_MODE -eq 1 ]; then
  log "=== Test run (only reads the Gmail labels) ==="
  "$CLAUDE" -p "Call mcp__claude_ai_Gmail__list_labels once. Then answer only with 'READY <number of labels>', or with 'ERROR <reason>' if the tool is missing or fails." \
    --model opus --effort low \
    --allowedTools mcp__claude_ai_Gmail__list_labels ToolSearch >"$OUTPUT" 2>&1
  ANSWER="$(tail -n 3 "$OUTPUT")"
  log "Answer: $ANSWER"
  case "$ANSWER" in
    *READY*) log "OK: logged in, Gmail reachable" ; echo "$ANSWER" ; exit 0 ;;
    *)       log "ERROR: see the answer above" ; echo "$ANSWER" >&2 ; exit 1 ;;
  esac
fi

RUN="$(date '+%Y%m%d-%H%M%S')"
# Fixed session id: "Discuss" on the dashboard continues exactly this run with
# claude --resume, including the emails it read and its last answer.
SESSION="$("$PYTHON" -c 'import uuid; print(uuid.uuid4())')"
log "=== Run $RUN started (Opus, effort $EFFORT) ==="
"$PYTHON" tools/smart_update_log.py status running "$RUN" --effort "$EFFORT"
"$PYTHON" tools/smart_update_log.py snapshot "$RUN" >>"$LOG" 2>&1

# Permissions are narrow on purpose: read, write the three state files (Edit also covers
# Write), Gmail and calendar read-only. No Bash, no sending, no drafts, no
# --dangerously-skip-permissions. What is not on the list is refused in -p mode. Emails are
# untrusted input; with these permissions a crafted email can do nothing outside these files.
"$CLAUDE" -p "/smart-update" --model opus --effort "$EFFORT" --session-id "$SESSION" \
  --allowedTools \
    "Read" "Glob" "Grep" "ToolSearch" \
    "Edit(todos.json)" "Edit(gmail_sync/pending.json)" "Edit(gmail_sync/smart_state.json)" \
    "mcp__claude_ai_Gmail__search_threads" "mcp__claude_ai_Gmail__get_thread" \
    "mcp__claude_ai_Gmail__get_message" "mcp__claude_ai_Gmail__list_labels" \
    "mcp__claude_ai_Google_Calendar__list_events" "mcp__claude_ai_Google_Calendar__get_event" \
    "mcp__claude_ai_Google_Calendar__list_calendars" \
  >"$OUTPUT" 2>&1
STATUS=$?
cat "$OUTPUT" >>"$LOG"

if [ $STATUS -ne 0 ]; then
  log "ERROR: Claude ended with code $STATUS"
fi

"$PYTHON" tools/smart_update_log.py record "$RUN" >>"$LOG" 2>&1 \
  || log "ERROR: change log failed"
# Write the history before building, so that the card and Mail-Check.html show this run. The
# status file ("done") only afterwards, otherwise the button reloads the old page.
"$PYTHON" tools/smart_update_log.py finish "$RUN" --effort "$EFFORT" --code "$STATUS" \
  --summary-file "$OUTPUT" --session "$SESSION" >>"$LOG" 2>&1 || log "ERROR: history not written"
if ! "$PYTHON" tools/build_dashboard.py >>"$LOG" 2>&1; then
  log "ERROR: the dashboard could not be built"
  [ $STATUS -eq 0 ] && STATUS=4
  "$PYTHON" tools/smart_update_log.py finish "$RUN" --effort "$EFFORT" --code "$STATUS" \
    --summary-file "$OUTPUT" --session "$SESSION" >>"$LOG" 2>&1
fi

"$PYTHON" tools/smart_update_log.py status done "$RUN" --effort "$EFFORT" --code "$STATUS" \
  --summary-file "$OUTPUT"
log "=== Run $RUN finished (code $STATUS) ==="

if [ -f "$LOG" ] && [ "$(wc -l <"$LOG")" -gt 2000 ]; then
  tail -n 2000 "$LOG" >"$LOG.tmp" && mv "$LOG.tmp" "$LOG"
fi

exit $STATUS
