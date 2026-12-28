#!/usr/bin/env python3
"""Change log and undo for the mail check (tools/smart_update.sh).

todos.json is gitignored, so git does not show what a run changed. Hence a snapshot before
the run and a comparison after it - here in Python and deterministic, not from the report of
the model. Every change becomes one line in gmail_sync/changes.jsonl. Python standard
library only.

Usage:
  python3 tools/smart_update_log.py snapshot <run>    before the run
  python3 tools/smart_update_log.py record <run>      after the run: compare, log
  python3 tools/smart_update_log.py undo <run>        restore the state before this run
  python3 tools/smart_update_log.py list              the last runs with number of changes
  python3 tools/smart_update_log.py finish <run> ...  run into the history (runs.jsonl)
  python3 tools/smart_update_log.py status ...        status file for the dashboard button
"""

import argparse
import datetime as dt
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SYNC = os.path.join(ROOT, "gmail_sync")
SNAPSHOTS = os.path.join(SYNC, "snapshots")
CHANGES = os.path.join(SYNC, "changes.jsonl")
RUNS = os.path.join(SYNC, "runs.jsonl")
STATUS = os.path.join(ROOT, "logs", "smart-update.status.json")
# What a run may write and what is therefore backed up. smart_state.json is part of it, so
# that after an undo the next run reads the same emails again.
FILES = {"todos.json": os.path.join(ROOT, "todos.json"),
         "pending.json": os.path.join(SYNC, "pending.json"),
         "smart_state.json": os.path.join(SYNC, "smart_state.json")}
KEEP = 20
KEEP_RUNS = 50


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def snapshot(run, root=None):
    """Back up the writable files under snapshots/<run>/. A missing one is noted, so that
    undo can remove it again. Keeps the last KEEP runs."""
    files, snaps = _paths(root)
    target = os.path.join(snaps, run)
    os.makedirs(target, exist_ok=True)
    missing = []
    for name, path in files.items():
        if os.path.isfile(path):
            shutil.copy2(path, os.path.join(target, name))
        else:
            missing.append(name)
    with open(os.path.join(target, "_missing.json"), "w", encoding="utf-8") as fh:
        json.dump(missing, fh)
    for old in sorted(os.listdir(snaps))[:-KEEP]:
        shutil.rmtree(os.path.join(snaps, old), ignore_errors=True)
    return target


def _todo_key(item):
    return ("mail", item["mail"]) if item.get("mail") else ("what", item.get("what"))


def _todo_items(data):
    items = data.get("todos", []) if isinstance(data, dict) else (data or [])
    return [t for t in items if isinstance(t, dict)]


def diff_todos(old, new):
    """Compare two states of todos.json. The key is the email thread id, otherwise the
    title; duplicate keys are matched in order."""
    pool = {}
    for item in _todo_items(old):
        pool.setdefault(_todo_key(item), []).append(item)
    out = []
    for item in _todo_items(new):
        bucket = pool.get(_todo_key(item))
        before = bucket.pop(0) if bucket else None
        # Title changed without an email key: cannot be found under the old title and ends
        # up as add + removed. That is honest and good enough for the log.
        if before is None:
            out.append(_change("add", item, None, item))
        elif before != item:
            action = "done" if item.get("done") and not before.get("done") else "update"
            fields = sorted(k for k in set(before) | set(item) if before.get(k) != item.get(k))
            out.append(_change(action, item, {k: before.get(k) for k in fields},
                               {k: item.get(k) for k in fields}))
    for bucket in pool.values():
        for item in bucket:
            out.append(_change("removed", item, item, None))
    return out


def _change(action, item, before, after):
    return {"file": "todos.json", "action": action, "what": item.get("what"),
            "before": before, "after": after, "reason": item.get("why"),
            "mail": item.get("mail"), "source": item.get("source") or "hand"}


def _proposal_what(p):
    if p.get("from_status") == p.get("to_status") and p.get("appointment"):
        return "%s: appointment %s" % (p.get("company"), p.get("appointment"))
    return "%s: %s -> %s" % (p.get("company"), p.get("from_status"), p.get("to_status"))


def diff_pending(old, new):
    def by_id(data):
        props = (data or {}).get("proposals", []) if isinstance(data, dict) else []
        return {p.get("message_id"): p for p in props if isinstance(p, dict)}
    a, b = by_id(old), by_id(new)
    out = []
    for mid, p in b.items():
        if mid not in a:
            out.append({"file": "pending.json", "action": "add", "what": _proposal_what(p),
                        "before": None, "after": p, "reason": p.get("signal"), "mail": p.get("thread_id")})
    for mid, p in a.items():
        if mid not in b:
            out.append({"file": "pending.json", "action": "removed", "what": _proposal_what(p),
                        "before": p, "after": None, "reason": None, "mail": p.get("thread_id")})
    return out


def record(run, root=None):
    """Compare the snapshot of <run> with the current state and append the changes to
    changes.jsonl. Returns the list."""
    files, snaps = _paths(root)
    target = os.path.join(snaps, run)
    if not os.path.isdir(target):
        raise SystemExit("no snapshot for run %s" % run)
    changes = (diff_todos(_load(os.path.join(target, "todos.json")), _load(files["todos.json"]))
               + diff_pending(_load(os.path.join(target, "pending.json")), _load(files["pending.json"])))
    _append(changes, run, root)
    return changes


def _append(changes, run, root=None):
    path = _changes_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ts = _now()
    with open(path, "a", encoding="utf-8") as fh:
        for c in changes:
            fh.write(json.dumps(dict({"run": run, "ts": ts}, **c), ensure_ascii=False) + "\n")


def undo(run, root=None):
    """Restore the state before <run> and log that as a line of its own."""
    files, snaps = _paths(root)
    target = os.path.join(snaps, run)
    if not os.path.isdir(target):
        raise SystemExit("no snapshot for run %s" % run)
    missing = _load(os.path.join(target, "_missing.json")) or []
    for name, path in files.items():
        src = os.path.join(target, name)
        if os.path.isfile(src):
            shutil.copy2(src, path)
        elif name in missing and os.path.isfile(path):
            os.remove(path)
    _append([{"file": "*", "action": "undo", "what": "State before run %s restored" % run,
              "before": None, "after": None, "reason": None, "mail": None}], run, root)


def read_changes(path=None):
    """All lines from changes.jsonl; broken lines are skipped."""
    out = []
    try:
        with open(path or CHANGES, encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def _summary_from(summary_file):
    """The summary of the skill is at the end of the output; take it from "Mail check" on,
    otherwise the last lines (mostly an error message)."""
    if not summary_file:
        return ""
    try:
        with open(summary_file, encoding="utf-8", errors="replace") as fh:
            lines = [l.rstrip() for l in fh if l.strip() and not l.strip().startswith("```")]
    except OSError:
        return ""
    start = max((i for i, l in enumerate(lines) if l.startswith("Mail check")), default=None)
    return "\n".join(lines[start:] if start is not None else lines[-6:])[-1500:]


def finish(run, effort, code, summary_file=None, root=None, status_path=None, session=None):
    """Write the run as one line to runs.jsonl before the pages are built: report, number of
    changes and the mail report of the skill (smart_state.last_report) - the latter only if
    this run wrote it, i.e. if it differs from the snapshot. A second call for the same run
    replaces the line (code 4 if the build fails afterwards). session is the Claude session
    of the run; "Discuss" on the dashboard continues it."""
    files, snaps = _paths(root)
    started = (_load(status_path or (STATUS if root is None else
                                     os.path.join(root, "logs", "smart-update.status.json"))) or {})
    started = started.get("started") if started.get("run") == run else None
    before = (_load(os.path.join(snaps, run, "smart_state.json")) or {}).get("last_report")
    report = (_load(files["smart_state.json"]) or {}).get("last_report")
    changes = [c for c in read_changes(_changes_path(root))
               if c.get("run") == run and c.get("action") != "undo"]
    entry = {"run": run, "effort": effort, "started": started, "finished": _now(),
             "ok": code == 0, "code": code, "summary": _summary_from(summary_file),
             "changes": len(changes), "session": session,
             "report": report if isinstance(report, dict) and report != before else None}
    path = _runs_path(root)
    rows = [r for r in read_changes(path) if r.get("run") != run] + [entry]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for r in rows[-KEEP_RUNS:]:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, path)
    return entry


def read_runs(root=None):
    """The logged runs, oldest first; broken lines skipped."""
    return read_changes(_runs_path(root))


def session_for(message_id, root=None):
    """The Claude session of the run that made the proposal for this email, or None (run
    without a session id, or a proposal made by hand)."""
    runs = [c.get("run") for c in read_changes(_changes_path(root))
            if c.get("file") == "pending.json" and c.get("action") == "add"
            and (c.get("after") or {}).get("message_id") == message_id]
    sessions = {r.get("run"): r.get("session") for r in read_runs(root)}
    for run in reversed(runs):
        if sessions.get(run):
            return sessions[run]
    return None


def write_status(state, run, effort, code=None, summary_file=None, path=None):
    """Status file for GET /__smart/status. Replaced atomically, so the server never reads
    half a file."""
    path = path or STATUS
    data = _load(path) or {}
    if state == "running":
        data = {"run": run, "effort": effort, "started": _now(), "finished": None,
                "ok": None, "summary": ""}
    else:
        data.update({"run": run, "effort": effort, "finished": _now(), "ok": code == 0,
                     "code": code, "summary": _summary_from(summary_file)})
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)
    return data


def _paths(root):
    if root is None:
        return FILES, SNAPSHOTS
    return ({"todos.json": os.path.join(root, "todos.json"),
             "pending.json": os.path.join(root, "gmail_sync", "pending.json"),
             "smart_state.json": os.path.join(root, "gmail_sync", "smart_state.json")},
            os.path.join(root, "gmail_sync", "snapshots"))


def _changes_path(root):
    return CHANGES if root is None else os.path.join(root, "gmail_sync", "changes.jsonl")


def _runs_path(root):
    return RUNS if root is None else os.path.join(root, "gmail_sync", "runs.jsonl")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("snapshot", "record", "undo"):
        sub.add_parser(name).add_argument("run")
    sub.add_parser("list")
    st = sub.add_parser("status")
    st.add_argument("state", choices=("running", "done"))
    st.add_argument("run")
    st.add_argument("--effort", default="medium")
    st.add_argument("--code", type=int)
    st.add_argument("--summary-file")
    fin = sub.add_parser("finish")
    fin.add_argument("run")
    fin.add_argument("--effort", default="medium")
    fin.add_argument("--code", type=int, default=0)
    fin.add_argument("--summary-file")
    fin.add_argument("--session")
    args = ap.parse_args(argv)

    if args.cmd == "snapshot":
        print("Snapshot: %s" % os.path.relpath(snapshot(args.run), ROOT))
    elif args.cmd == "record":
        changes = record(args.run)
        counts = {}
        for c in changes:
            counts[c["action"]] = counts.get(c["action"], 0) + 1
        print("Log %s: %s" % (args.run, ", ".join("%d %s" % (n, a) for a, n in sorted(counts.items()))
                                    or "no changes"))
        for c in changes:
            print("  %-8s %-12s %s" % (c["action"], c["file"], c["what"]))
    elif args.cmd == "undo":
        undo(args.run)
        print("State before run %s restored. Rebuild the pages: python3 tools/build_dashboard.py"
              % args.run)
    elif args.cmd == "list":
        runs = {}
        for c in read_changes():
            runs.setdefault(c.get("run"), []).append(c)
        snaps = sorted(os.listdir(SNAPSHOTS)) if os.path.isdir(SNAPSHOTS) else []
        for run in snaps:
            print("%s  %d changes" % (run, len(runs.get(run, []))))
        if not snaps:
            print("no runs yet")
    elif args.cmd == "finish":
        entry = finish(args.run, args.effort, args.code, args.summary_file, session=args.session)
        print("History %s: %d changes, mail report %s"
              % (args.run, entry["changes"], "yes" if entry["report"] else "no"))
    elif args.cmd == "status":
        write_status(args.state, args.run, args.effort, args.code, args.summary_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
