#!/usr/bin/env python3
"""Approve one tracker proposal of the mail check, without Claude.

The button "Accept" on the dashboard (POST /__approve in tools/serve_dashboard.py) calls
this. The click is your yes; what gets written is exactly what /gmail-sync writes in Step 7a
and 8: status and note in job_search_tracker.csv, a notes line (and for a rejection or your
own withdrawal status and date resolved) in outcome.md, the email id in
gmail_sync/state.json, and the proposal disappears from gmail_sync/pending.json.

What is not clear is refused instead of guessed and belongs in the chat: offers, a
withdrawal from an offer or a final state, a row whose status changed since the proposal, no
or more than one matching tracker entry. Python standard library only.

Exit code 0: recorded, 3: refused (reason on stderr), anything else is an error.

Usage:
  python3 tools/approve_pending.py <message_id> [--root <folder>]
"""

import csv
import datetime as dt
import io
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRACKER = "job_search_tracker.csv"
PENDING = os.path.join("gmail_sync", "pending.json")
STATE = os.path.join("gmail_sync", "state.json")
APPS = os.path.join("documents", "applications")
# Gmail ids end up in buttons and terminal commands: only this format.
MESSAGE_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
DATE_RE = re.compile(r"^20\d\d-\d\d-\d\d$")
# The time may be missing: often only the day is fixed at first.
APPOINTMENT_RE = re.compile(r"^20\d\d-\d\d-\d\d(?: \d{1,2}:\d\d)?$")
# Only these targets work with a click. An offer needs your decision in the chat, and nobody
# proposes hired/offer_declined from an email. withdrawn you have already decided yourself
# (your email to the company), the click only records it.
ALLOWED = ("applied", "interview", "rejected", "withdrawn")
# withdrawn only from an open status before the offer: declining an offer is offer_declined
# (/outcome, in the chat), and no click overwrites a final state.
WITHDRAW_FROM = ("drafted", "applied", "waiting", "interview", "feedback")
SUMMARY = {"applied": "Application receipt confirmed by email",
           "interview": "Invited to the next step by email",
           "rejected": "Rejection received by email",
           "withdrawn": "Application withdrawn by the candidate (by email)"}
# Final states: outcome.md gets status and date resolved.
CLOSED = {"rejected": ("rejected", "❌ Rejected"), "withdrawn": ("withdrawn", "↩️ Withdrawn")}
# main(): "not possible with a click". tools/serve_dashboard.py answers 409 then.
REFUSED_EXIT = 3


class Refused(Exception):
    """The proposal cannot be approved with a click; the message says why."""


def _path(root, rel):
    return os.path.join(root, rel)


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _write_json(path, data):
    _write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _norm(s):
    return " ".join(str(s or "").lower().split())


def is_clickable(p):
    """May this proposal get an "Accept" button? The dashboard asks, so that offers do not
    show one in the first place."""
    if p.get("to_status") == "withdrawn" and p.get("from_status") not in WITHDRAW_FROM:
        return False
    appointment_only = p.get("from_status") == p.get("to_status") and p.get("appointment")
    return bool(appointment_only or p.get("to_status") in ALLOWED)


def slug(text):
    """Folder part as in documents/README.md: lower case, spaces to _, only letters, digits
    and _, runs of _ collapsed, edges trimmed."""
    s = "".join(c for c in str(text).lower().replace(" ", "_") if c.isalnum() or c == "_")
    return re.sub(r"_+", "_", s).strip("_")


def find_outcome(root, company, role):
    """outcome.md of the application: first the folder name by the rule, then the same name
    with hyphens instead of underscores (older folders), then the title line
    "# Outcome: <company> — <role>"."""
    apps = _path(root, APPS)
    name = "%s_%s" % (slug(company), slug(role))
    if slug(company) and slug(role) and os.path.isfile(os.path.join(apps, name, "outcome.md")):
        return os.path.join(apps, name, "outcome.md")
    try:
        folders = sorted(os.listdir(apps))
    except OSError:
        folders = []
    if slug(company) and slug(role):
        for f in folders:
            if re.sub(r"[-_]+", "_", f.lower()) == name and os.path.isfile(os.path.join(apps, f, "outcome.md")):
                return os.path.join(apps, f, "outcome.md")
    want = _norm("# Outcome: %s — %s" % (company, role))
    for f in folders:
        path = os.path.join(apps, f, "outcome.md")
        try:
            with open(path, encoding="utf-8") as fh:
                if _norm(fh.readline()) == want:
                    return path
        except OSError:
            continue
    if not (slug(company) and slug(role)):
        raise Refused("No folder name can be derived from company/role - please sort it out in the chat.")
    return os.path.join(apps, name, "outcome.md")


def new_outcome(company, role):
    return ("# Outcome: %s — %s\n\n**Status:** in_progress\n\n## Interview stages reached\n"
            "- [ ] Phone screen\n- [ ] Technical interview\n- [ ] Case interview\n"
            "- [ ] Final round\n- [ ] Offer received\n\n## Notes\n" % (company, role))


def _appointment_word(p):
    return "time" if " " in str(p["appointment"]) else "date"


def _set_key(head, key, value):
    """Set `key: value` in the front matter; a missing key goes to the end."""
    if re.search(r"(?m)^%s:" % key, head):
        return re.sub(r"(?m)^%s:.*$" % key, lambda m: "%s: %s" % (key, value), head, count=1)
    return head + "%s: %s\n" % (key, value)


def update_outcome(text, p):
    """For a rejection or withdrawal set status and date resolved, and append a notes line.
    Existing notes stay as they are."""
    date, to = p["date"], p.get("to_status")
    closed = CLOSED.get(to) if p.get("from_status") != to else None
    front = re.match(r"---\n(.*?)^---[ \t]*\n", text, re.S | re.M) if closed else None
    if front:
        # Older outcome files: front matter plus table instead of "**Status:**". If a key or
        # the date row is missing it is added: the status never gets lost silently.
        head, body = _set_key(front.group(1), "status", closed[0]), text[front.end():]
        head = _set_key(head, "result_date", '"%s"' % date)
        status_row = r"(?m)^\| \*\*Status\*\* \|.*\|$"
        if re.search(status_row, body):
            body = re.sub(status_row, lambda m: "| **Status** | %s |" % closed[1], body, count=1)
            date_row = "| **Result date** | %s |" % date
            if re.search(r"(?m)^\| \*\*Result date\*\* \|.*\|$", body):
                body = re.sub(r"(?m)^\| \*\*Result date\*\* \|.*\|$", lambda m: date_row, body, count=1)
            else:
                body = re.sub(r"(?m)^(\| \*\*Status\*\* \|.*\|)$", lambda m: m.group(1) + "\n" + date_row,
                              body, count=1)
        text = "---\n" + head + "---\n" + body
    elif closed:
        if not re.search(r"(?m)^\*\*Status:\*\*", text):
            # Without a status line: below the title line, otherwise at the start.
            m = re.match(r"# .*\n", text)
            at = m.end() if m else 0
            text = text[:at] + ("\n" if m else "") + "**Status:** in_progress\n" + ("" if m else "\n") + text[at:]
        text = re.sub(r"(?m)^\*\*Status:\*\*.*$", "**Status:** " + closed[0], text, count=1)
        if re.search(r"(?m)^\*\*Date resolved:\*\*", text):
            text = re.sub(r"(?m)^\*\*Date resolved:\*\*.*$", "**Date resolved:** " + date, text, count=1)
        else:
            text = re.sub(r"(?m)^(\*\*Status:\*\*.*)$", r"\1\n\n**Date resolved:** " + date, text, count=1)
    if p.get("from_status") == to:
        what = "Interview %s confirmed by email: %s" % (_appointment_word(p), p["appointment"])
    else:
        what = SUMMARY[to]
        if p.get("appointment"):
            what += ", %s confirmed: %s" % (_appointment_word(p), p["appointment"])
    line = '- %s (via /gmail-sync, approved on the dashboard): %s. Source: "%s" from %s, %s.\n' % (
        date, what, p.get("subject") or "", p.get("sender") or "", date)
    if "## Notes" not in text:
        text = text.rstrip("\n") + "\n\n## Notes\n"
    return text.rstrip("\n") + "\n" + line


def approve(message_id, root=ROOT):
    """Write the proposal with this email id. Returns a short message, raises Refused if it
    does not work with a click. Check everything first, then write."""
    pending_path = _path(root, PENDING)
    pending = _load_json(pending_path, {})
    props = pending.get("proposals", []) if isinstance(pending, dict) else []
    p = next((x for x in props if isinstance(x, dict) and x.get("message_id") == message_id), None)
    if p is None:
        raise Refused("This proposal no longer exists - reload the page.")
    if not is_clickable(p):
        raise Refused("%s: %s -> %s does not work with a click - please discuss it in the chat."
                      % (p.get("company"), p.get("from_status"), p.get("to_status")))
    if not DATE_RE.match(str(p.get("date") or "")):
        raise Refused("Proposal without a valid email date - please sort it out in the chat.")
    if p.get("appointment") and not APPOINTMENT_RE.match(str(p["appointment"])):
        raise Refused("Appointment %r is not YYYY-MM-DD or YYYY-MM-DD HH:MM." % p["appointment"])

    tracker_path = _path(root, TRACKER)
    with open(tracker_path, encoding="utf-8", newline="") as fh:
        raw = fh.read()
    rows = list(csv.reader(io.StringIO(raw, newline="")))
    # The file keeps its line ending: a tracker with CRLF would otherwise have every row
    # changed because of one.
    eol = "\r\n" if "\r\n" in raw else "\n"
    head = rows[0]
    col = {k: head.index(k) for k in ("date", "company", "role", "status", "notes")}
    hits = [i for i, r in enumerate(rows[1:], 1)
            if len(r) > col["role"] and _norm(r[col["company"]]) == _norm(p.get("company"))
            and _norm(r[col["role"]]) == _norm(p.get("role"))]
    if len(hits) != 1:
        raise Refused("%d tracker entries match %s / %s - please sort it out in the chat."
                      % (len(hits), p.get("company"), p.get("role")))
    row = rows[hits[0]]
    row += [""] * (len(head) - len(row))
    if row[col["status"]] != p.get("from_status"):
        raise Refused("The tracker status is %r by now, not %r - please sort it out in the chat."
                      % (row[col["status"]], p.get("from_status")))
    outcome_path = find_outcome(root, p["company"], p["role"])

    # Tracker: only status, notes and (for drafted) date; all other fields stay.
    note = '%s gmail-sync: %s ("%s")' % (p["date"], p.get("signal") or p.get("to_status"),
                                        p.get("subject") or "")
    if p.get("appointment"):
        note += " | Appointment: " + p["appointment"]
    if row[col["status"]] == "drafted":
        row[col["date"]] = p["date"]
    row[col["status"]] = p["to_status"]
    row[col["notes"]] = (row[col["notes"]] + " | " + note) if row[col["notes"]] else note
    out = io.StringIO()
    csv.writer(out, lineterminator=eol).writerows(rows)
    _write(tracker_path, out.getvalue())

    try:
        with open(outcome_path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        os.makedirs(os.path.dirname(outcome_path), exist_ok=True)
        text = new_outcome(p["company"], p["role"])
    _write(outcome_path, update_outcome(text, p))

    state_path = _path(root, STATE)
    state = _load_json(state_path, {})
    if not isinstance(state, dict):
        state = {}
    ids = state.setdefault("processed_message_ids", [])
    if message_id not in ids:
        ids.append(message_id)
    _write_json(state_path, state)

    pending["proposals"] = [x for x in props if not (isinstance(x, dict) and x.get("message_id") in ids)]
    _write_json(pending_path, pending)

    if p.get("from_status") == p["to_status"]:
        return "%s: appointment %s recorded." % (p["company"], p["appointment"])
    return "%s: %s -> %s recorded." % (p["company"], p["from_status"], p["to_status"])


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    root = ROOT
    if len(args) == 3 and args[1] == "--root":
        root = args.pop()
        args.pop()
    if len(args) != 1:
        print(__doc__.strip().splitlines()[-1].strip(), file=sys.stderr)
        return 2
    try:
        print(approve(args[0], root))
    except Refused as e:
        print(str(e), file=sys.stderr)
        return REFUSED_EXIT
    return 0


if __name__ == "__main__":
    sys.exit(main())
