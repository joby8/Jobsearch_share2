#!/usr/bin/env python3
"""Buttons on an application in Jobs.html, without Claude: "Sent" and "Followed up".

POST /__mark in tools/serve_dashboard.py calls this. The click is your statement that you
sent it yourself; what gets written is what /outcome writes for it (Step 2b logging,
Step 4): status, date and a dated note in job_search_tracker.csv, a notes line in
outcome.md. Nothing is sent here. What needs judgement (rejection, appointment, offer)
goes through the AI button "Record" (tools/agent_job.py outcome).

A row is named by its `ref` (tools/tracker_ref.py), without a `ref` by company and role
("row:<company>_<role>", folder rule from documents/README.md). If not exactly one row
matches, it refuses instead of guessing. Python standard library only.

Exit code 0: recorded, 3: refused (reason on stderr), anything else is an error.

Usage:
  python3 tools/tracker_actions.py sent <key> [--root <folder>]
  python3 tools/tracker_actions.py followed-up <key> [--root <folder>]
"""

import csv
import datetime as dt
import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import approve_pending  # noqa: E402  (folder rule, find and create outcome.md)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRACKER = approve_pending.TRACKER
APPS = approve_pending.APPS
# The follow-up draft of the AI button "Follow-up", until you have sent it. After that it
# is called followup_YYYY-MM-DD.md, as /outcome Step 2b files it.
DRAFT = "followup_draft.md"
FOLLOWED_RE = re.compile(r"followed up (20\d\d-\d\d-\d\d)")
# /outcome Rule 8: follow up twice at most.
MAX_FOLLOWUPS = 2
OPEN_SENT = ("applied", "waiting", "interview", "feedback", "offer")
WHAT = {"sent": "sent", "followed-up": "followed up"}
# main(): "not possible with a click". tools/serve_dashboard.py answers 409 then.
REFUSED_EXIT = 3


class Refused(Exception):
    """Cannot be recorded with a click; the message says why."""


def row_key(row):
    """Key of a tracker row for buttons and AI runs: its `ref`, otherwise company and role."""
    ref = (row.get("ref") or "").strip()
    if ref:
        return ref
    return "row:%s_%s" % (approve_pending.slug(row.get("company") or ""), approve_pending.slug(row.get("role") or ""))


def load_rows(root=ROOT):
    with open(os.path.join(root, TRACKER), encoding="utf-8", newline="") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def find_row(rows, key):
    """The one row for `key` (list of dicts). None or several: Refused."""
    hits = [r for r in rows if row_key(r) == key]
    if len(hits) != 1:
        raise Refused("%d tracker rows match %s - reload the page or sort it out in the chat." % (len(hits), key))
    return hits[0]


def followups(notes):
    """How often you followed up and when last (marker "followed up YYYY-MM-DD")."""
    found = sorted(FOLLOWED_RE.findall(notes or ""))
    return len(found), (found[-1] if found else None)


def archive_dir(row, root=ROOT):
    """Archive folder of the application, project-relative: the one from cv_file or
    cover_letter_file if it exists, otherwise the one of outcome.md."""
    for field in ("cv_file", "cover_letter_file"):
        m = re.search(r"documents/applications/([^/]+)/", row.get(field) or "")
        if m and os.path.isdir(os.path.join(root, APPS, m.group(1))):
            return os.path.join(APPS, m.group(1))
    try:
        path = approve_pending.find_outcome(root, row.get("company") or "", row.get("role") or "")
    except approve_pending.Refused:
        return None
    return os.path.relpath(os.path.dirname(path), root)


def followup_draft(row, root=ROOT):
    """Where the AI button "Follow-up" writes its draft (project-relative), or None."""
    folder = archive_dir(row, root)
    return os.path.join(folder, DRAFT) if folder else None


def _read_tracker(root):
    with open(os.path.join(root, TRACKER), encoding="utf-8", newline="") as fh:
        raw = fh.read()
    rows = list(csv.reader(io.StringIO(raw, newline="")))
    # Keep the line ending of the file: one changed row must not change all others.
    return rows, "\r\n" if "\r\n" in raw else "\n"


def _note_outcome(path, row, line):
    """Append a dated line to ## Notes in outcome.md; create the file if it is missing."""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        text = approve_pending.new_outcome(row["company"], row["role"])
    if "## Notes" not in text:
        text = text.rstrip("\n") + "\n\n## Notes\n"
    approve_pending._write(path, text.rstrip("\n") + "\n" + line + "\n")


def mark(what, key, root=ROOT, today=None):
    """Record "sent" (drafted -> applied) or "followed-up" for the row `key`. Check
    everything first, then write. Returns a short message."""
    if what not in WHAT:
        raise Refused("unknown: %s" % what)
    day = (today or dt.date.today()).isoformat()
    table, eol = _read_tracker(root)
    head = table[0]
    col = {k: head.index(k) for k in ("date", "company", "role", "status", "notes")}
    dicts = [dict(zip(head, r + [""] * (len(head) - len(r)))) for r in table[1:]]
    hits = [i for i, r in enumerate(dicts, 1) if row_key(r) == key]
    if len(hits) != 1:
        raise Refused("%d tracker rows match %s - reload the page or sort it out in the chat." % (len(hits), key))
    row = table[hits[0]]
    row += [""] * (len(head) - len(row))
    info = dicts[hits[0] - 1]
    status = row[col["status"]].strip().lower()
    if what == "sent":
        if status != "drafted":
            raise Refused("%s is already %s, not drafted." % (info["company"], status or "empty"))
        # /outcome Step 4: the draft date becomes the send date.
        row[col["date"]] = day
        row[col["status"]] = "applied"
        note = "%s applied: sent by the candidate (Jobs.html)" % day
        line = "- %s: Application sent (recorded on the dashboard)." % day
    else:
        if status not in OPEN_SENT:
            raise Refused("%s is %s - follow up only after sending." % (info["company"], status or "empty"))
        n, last = followups(info["notes"])
        if n >= MAX_FOLLOWUPS:
            raise Refused("%s: already followed up %d times. Record the outcome now." % (info["company"], n))
        if last == day:
            raise Refused("%s: already recorded as followed up today." % info["company"])
        note = "followed up %s" % day
        line = "- %s: Follow-up sent (recorded on the dashboard)." % day
    try:
        outcome = approve_pending.find_outcome(root, info["company"], info["role"])
    except approve_pending.Refused as e:
        raise Refused(str(e))
    draft = followup_draft(info, root) if what == "followed-up" else None
    row[col["notes"]] = (row[col["notes"]] + " | " + note) if row[col["notes"]].strip() else note
    out = io.StringIO()
    csv.writer(out, lineterminator=eol).writerows(table)
    approve_pending._write(os.path.join(root, TRACKER), out.getvalue())
    _note_outcome(outcome, info, line)
    # The sent draft is filed as /outcome Step 2b does it.
    if draft and os.path.isfile(os.path.join(root, draft)):
        target = os.path.join(root, os.path.dirname(draft), "followup_%s.md" % day)
        if not os.path.exists(target):
            os.replace(os.path.join(root, draft), target)
    return "%s: recorded as %s." % (info["company"], WHAT[what])


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    root = ROOT
    if len(args) == 4 and args[2] == "--root":
        root = args.pop()
        args.pop()
    if len(args) != 2 or args[0] not in WHAT:
        print("\n".join(__doc__.strip().splitlines()[-2:]), file=sys.stderr)
        return 2
    try:
        print(mark(args[0], args[1], root))
    except Refused as e:
        print(str(e), file=sys.stderr)
        return REFUSED_EXIT
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileNotFoundError as exc:
        sys.exit("%s not found - record a first application with /apply or /outcome" % exc.filename)
