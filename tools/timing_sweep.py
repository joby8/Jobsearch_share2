#!/usr/bin/env python3
"""What the clock decides, the clock does: tick off past appointments, move interviews on.

Two things went stale until somebody updated them by hand:

  * todos.json: yesterday's appointment stayed "overdue" in the agenda. An appointment is
    over when its time is up - no email needed for that.
  * job_search_tracker.csv: an application stayed on `interview` although the interview had
    taken place. After it you are waiting for a decision, and that is called `feedback`
    (status vocabulary in /outcome). Only then does the follow-up count.

Rules, narrow on purpose:

  Appointment    `kind` is "appointment", or the due date or the text gives a time ("12:00",
                 "9.30"). Ticked off two hours after the start.
  Preparation    `kind` "prep": ticked off as soon as its due date is over.
  Everything     else (replies, deadlines, tasks without a time) stays open - a missed task
                 should be visibly overdue, not disappear.
  Interview      status `interview` with an `Appointment:` in the notes whose time is two
                 hours over and after which there is no later one -> `feedback`, with a dated
                 note; outcome.md follows.

Ticked off only means `"done": true` plus an addition in `why`; nothing is ever deleted
(smart-update, Step 5c). While a mail check is running nothing happens: that run changes
todos.json with Edit and would fail on a second change. The script writes the tracker only
if it has not changed since reading (tracker_ref.write_tracker), with its own line ending.

Usage:
  python3 tools/timing_sweep.py [--dry-run] [--now "2030-01-31 14:00"]

Runs before every rebuild of the dashboard (serve_dashboard.rebuild, scrape_routine.sh).
"""

import argparse
import datetime as dt
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import approve_pending  # noqa: E402  (find outcome.md, as when accepting)
import tracker_ref  # noqa: E402  (read the tracker and write it safely)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GRACE = dt.timedelta(hours=2)
TIME_RE = re.compile(r"(?<![\d.:])([01]?\d|2[0-3])[:.]([0-5]\d)(?![\d.:])")
DATE_RE = re.compile(r"^(20\d\d-\d\d-\d\d)(?:[ T]+(\d{1,2}:\d\d))?")
APPOINTMENT_RE = re.compile(r"Appointment:?\s*(20\d\d-\d\d-\d\d)(?:[ T]+(\d{1,2}:\d\d))?")


def smart_running(root):
    """As in serve_dashboard.smart_running: the lock with a living PID."""
    try:
        with open(os.path.join(root, "logs", "smart-update.lock", "pid"), encoding="utf-8") as fh:
            pid = int(fh.read().strip())
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False


def moment(day, time):
    d = dt.date.fromisoformat(day)
    if time:
        h, m = time.replace(".", ":").split(":")
        return dt.datetime.combine(d, dt.time(int(h), int(m)))
    return None


def todo_end(t):
    """From when a to-do is done by itself, or None if it is a task."""
    m = DATE_RE.match(str(t.get("due") or ""))
    if not m:
        return None
    day, time = m.group(1), m.group(2)
    kind = t.get("kind")
    if kind == "prep":
        start = moment(day, time) or dt.datetime.combine(dt.date.fromisoformat(day), dt.time(23, 59))
        return start
    if kind in ("reply", "deadline", "check"):
        return None
    if not time:
        hit = TIME_RE.search(t.get("what") or "")
        time = "%s:%s" % hit.groups() if hit else None
    if time:
        return moment(day, time) + GRACE
    if kind == "appointment":
        # All day: over on the day after.
        return dt.datetime.combine(dt.date.fromisoformat(day) + dt.timedelta(days=1), dt.time(0, 0))
    return None


def sweep_todos(root, now, dry=False):
    path = os.path.join(root, "todos.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        todos = data["todos"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    done = []
    for t in todos:
        if not isinstance(t, dict) or t.get("done"):
            continue
        end = todo_end(t)
        if end and end <= now:
            t["done"] = True
            t["why"] = ((t.get("why") or "") + " (done automatically: %s over)"
                        % ("preparation" if t.get("kind") == "prep" else "appointment")).strip()
            done.append(t.get("what"))
    if done and not dry:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, path)
    return done


def held_interview(notes, now):
    """The last appointment if it is over and no other follows, otherwise None."""
    found = []
    for day, time in APPOINTMENT_RE.findall(notes or ""):
        start = moment(day, time) or dt.datetime.combine(dt.date.fromisoformat(day), dt.time(23, 59))
        found.append(start)
    if not found or max(found) + GRACE > now:
        return None
    return max(found)


def sweep_tracker(root, now, dry=False):
    path = os.path.join(root, "job_search_tracker.csv")
    if not os.path.isfile(path):
        return []
    before = tracker_ref.snapshot(path)
    head, rows = tracker_ref.read_tracker(path)
    try:
        col = {k: head.index(k) for k in ("company", "role", "status", "notes")}
    except ValueError:
        return []
    moved = []
    for row in rows:
        if row[col["status"]].strip().lower() != "interview":
            continue
        held = held_interview(row[col["notes"]], now)
        if not held:
            continue
        note = "%s interview held (appointment over, moved to feedback automatically)" % held.date().isoformat()
        row[col["status"]] = "feedback"
        row[col["notes"]] = (row[col["notes"]] + " | " + note) if row[col["notes"]] else note
        moved.append((row[col["company"]], row[col["role"]], held.date().isoformat()))
    if moved and not dry:
        tracker_ref.write_tracker(path, head, rows, expect=before)
        for company, role, day in moved:
            update_outcome(root, company, role, day)
    return [m[0] for m in moved]


def update_outcome(root, company, role, day):
    """outcome.md follows if there is one: status and a notes line. None is created - that
    stays with /outcome."""
    try:
        path = approve_pending.find_outcome(root, company, role)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (approve_pending.Refused, OSError):
        return
    text = re.sub(r"(?m)^\*\*Status:\*\*\s*interview\s*$", "**Status:** feedback", text, count=1)
    line = "- %s: Interview held (scheduled time passed); tracker status set to feedback automatically.\n" % day
    if "## Notes" not in text:
        text = text.rstrip("\n") + "\n\n## Notes\n"
    text = text.rstrip("\n") + "\n" + line
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def run(root=ROOT, now=None, dry=False):
    now = now or dt.datetime.now()
    if smart_running(root):
        return {"skipped": "mail check running"}
    out = {"todos_done": sweep_todos(root, now, dry)}
    try:
        out["interviews_to_feedback"] = sweep_tracker(root, now, dry)
    except tracker_ref.Changed:
        out["interviews_to_feedback"] = []
        out["tracker"] = "changed during the run - next time"
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--now", help='"YYYY-MM-DD HH:MM", otherwise now')
    ap.add_argument("--root", default=ROOT)
    args = ap.parse_args()
    now = dt.datetime.strptime(args.now, "%Y-%m-%d %H:%M") if args.now else None
    print(json.dumps(run(args.root, now, args.dry_run), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
