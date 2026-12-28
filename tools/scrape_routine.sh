#!/bin/bash
# Job search routine: scrape, then rebuild the dashboard.
#
# On macOS launchd starts it (jobsearch.scrape, summer track: jobsearch.scrape.summer).
# When and how often is set on the dashboard (Log, tile "Schedule";
# tools/scrape_schedule.py). On Linux put it into cron. By hand at any time:
#
#   bash tools/scrape_routine.sh                  full run, main track
#   bash tools/scrape_routine.sh --track summer   full run, summer track
#   bash tools/scrape_routine.sh --every 2        only in even calendar weeks
#                                                 (two-week rhythm of the schedule)
#   bash tools/scrape_routine.sh --test           only check that a background run
#                                                 starts and is logged in (cheap)
#
# launchd and cron start with an almost empty PATH, so the usual install places of claude,
# bun and python3 are added here.

set -u

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/.local/bin:$HOME/.bun/bin:$PATH:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
CLAUDE="$(command -v claude || echo claude)"
PYTHON="$(command -v python3 || echo python3)"
LOG="$PROJECT/logs/scrape.log"

mkdir -p "$PROJECT/logs/agent"
cd "$PROJECT" || exit 1

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >>"$LOG"; }

TEST_MODE=0
TRACK=main
EVERY=1
while [ $# -gt 0 ]; do
  case "$1" in
    --test)  TEST_MODE=1 ;;
    --track) TRACK="${2:-}"; shift ;;
    --every) EVERY="${2:-1}"; shift ;;
    *) log "ERROR: unknown argument $1"; exit 2 ;;
  esac
  shift
done
case "$TRACK" in main|summer) ;; *) log "ERROR: --track main or summer"; exit 2 ;; esac

# Two-week rhythm: launchd fires every week, the run only happens in even calendar weeks.
if [ "$EVERY" = "2" ] && [ $((10#$(date +%V) % 2)) -ne 0 ]; then
  log "Schedule ($TRACK): odd week $(date +%V), every 2 weeks - skipped"
  exit 0
fi

# The test run is a check by hand, not a scrape: it writes no log entry for the dashboard
# on purpose (it would look like a failed or empty scrape).
if [ $TEST_MODE -eq 1 ]; then
  log "=== Test run (no scrape) ==="
  ANSWER="$("$CLAUDE" -p "Answer only with the word READY." 2>&1 | head -3)"
  log "Answer: $ANSWER"
  case "$ANSWER" in
    *READY*) log "OK: the background run starts and is logged in" ;;
    *)       log "ERROR: no READY - see the answer above (often: not logged in)"
             echo "Failed, see logs/scrape.log: $ANSWER" >&2 ; exit 1 ;;
  esac
  "$PYTHON" tools/build_dashboard.py >>"$LOG" 2>&1 \
    && log "OK: the dashboard could be built" \
    || { log "ERROR: the dashboard could not be built"; echo "Dashboard build failed, see logs/scrape.log" >&2; exit 1; }
  log "=== Test run passed ==="
  echo "Test run passed."
  exit 0
fi

# Only one scheduled scrape at a time: both tracks write seen_jobs.json. If they fall on the
# same time, the second waits (3 hours at most). A lock with a dead PID (crash, computer
# switched off) does not count.
LOCK="$PROJECT/logs/scrape-routine.lock"
WAITED=0
until mkdir "$LOCK" 2>/dev/null; do
  OLD="$(cat "$LOCK/pid" 2>/dev/null)"
  if [ -n "$OLD" ] && ! kill -0 "$OLD" 2>/dev/null; then rm -rf "$LOCK"; continue; fi
  [ $WAITED -eq 0 ] && log "Schedule ($TRACK): another scrape is running, waiting"
  WAITED=$((WAITED + 1))
  [ $WAITED -gt 180 ] && { log "ERROR: still locked after 3 hours - gave up"; exit 1; }
  sleep 60
done
echo $$ >"$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT

if [ "$TRACK" = summer ]; then COMMAND="/scrape summer"; else COMMAND="/scrape"; fi

log "=== Run started ($TRACK) ==="

# For the log on the dashboard (logs/agent-runs.jsonl): start time, where in the log file the
# output of claude begins, and how many ads were known before. None of this may hold up the
# run - if it fails, only the number of new ads is missing.
START="$(date '+%Y-%m-%dT%H:%M:%S')"
SEEN_BEFORE="$("$PYTHON" tools/agent_job.py seen-count 2>>"$LOG")"
OFFSET="$(wc -c <"$LOG" 2>/dev/null | tr -d ' ')"

# Permissions are narrow on purpose: the portal CLIs and the tools /scrape needs anyway. The
# state files (seen_jobs.json, gmail_state.json) are only written through
# tools/scrape_state.py; the run first puts its entries as JSON under logs/agent/ (Edit also
# covers Write). Gmail is read-only. ToolSearch loads WebSearch and the Gmail tools, which
# are deferred in -p mode. No --dangerously-skip-permissions: an unattended run with all
# permissions would be a far bigger bet than this routine is worth.
NOTE="$("$PYTHON" tools/agent_job.py scrape-note --key "$TRACK" 2>>"$LOG")"
"$CLAUDE" -p "$COMMAND

This run is the scheduled routine, nobody is at the terminal: ask no questions and wait for nothing. ${NOTE}" \
  --allowedTools \
    "Bash(bun run .agents/skills/*)" \
    "Bash(python3 tools/job_key.py:*)" \
    "Bash(python3 tools/rank_state.py:*)" \
    "Bash(python3 tools/ad_identity.py:*)" \
    "Bash(python3 tools/scrape_state.py:*)" \
    "Bash(python3 tools/fetch_page.py:*)" "Bash(python3 tools/robots_check.py:*)" \
    "Bash(python3 tools/posting_guard.py:*)" \
    "Read" "Glob" "Grep" "WebSearch" "WebFetch" "ToolSearch" \
    "Edit(logs/agent/**)" "Edit(job_scraper/summer_calendar.json)" \
    "mcp__claude_ai_Gmail__search_threads" "mcp__claude_ai_Gmail__get_thread" \
  >>"$LOG" 2>&1
STATUS=$?

# Every run goes into the log of the dashboard, also without a find or with an error. Before
# the rebuild below, so that the page shows it right away.
"$PYTHON" tools/agent_job.py routine --key "$TRACK" --started "$START" --code "$STATUS" \
  --log "$LOG" --offset "${OFFSET:-0}" --seen-before "${SEEN_BEFORE:-}" >>"$LOG" 2>&1 \
  || log "ERROR: log entry (logs/agent-runs.jsonl) not written"

if [ $STATUS -ne 0 ]; then
  log "ERROR: /scrape ended with code $STATUS - the dashboard is rebuilt anyway"
else
  log "/scrape finished"
fi

# Tick off past appointments, move held interviews to feedback (tools/timing_sweep.py).
"$PYTHON" tools/timing_sweep.py >>"$LOG" 2>&1 || log "ERROR: timing_sweep.py"

"$PYTHON" tools/build_dashboard.py >>"$LOG" 2>&1 \
  && log "Dashboard rebuilt" \
  || log "ERROR: the dashboard could not be built"

log "=== Run finished ==="

# Do not let the log grow forever: the last 2000 lines are enough.
if [ -f "$LOG" ] && [ "$(wc -l <"$LOG")" -gt 2000 ]; then
  tail -n 2000 "$LOG" >"$LOG.tmp" && mv "$LOG.tmp" "$LOG"
fi

exit $STATUS
