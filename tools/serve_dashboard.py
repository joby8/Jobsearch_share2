#!/usr/bin/env python3
"""Local server for the dashboard, so that its buttons can do something.

A browser may not run anything from a file:// page. This server serves the project folder
on 127.0.0.1 only and accepts requests from there only. The POST routes:

  /__update     rebuilds the pages
  /__smart      starts tools/smart_update.sh in the background (Claude reads mail and
                calendar, skill smart-update); GET /__smart/status reports the state
  /__approve    records a tracker proposal of the mail check without Claude
                (tools/approve_pending.py)
  /__chat       opens a terminal with the Claude session that made the proposal
  /__agent      starts an AI run (tools/agent_job.py: score, draft, pitch, follow-up,
                prep, record ...); GET /__agent/status reports it
  /__agentchat  opens an AI run in a terminal (claude --resume)
  /__skip,      skip an ad or an outreach company, or bring it back
  /__unskip     (tools/rank_state.py, tools/outreach_state.py)
  /__todo       ticks a to-do in todos.json
  /__mark       "Sent" and "Followed up": records in the tracker and outcome.md without
                Claude (tools/tracker_actions.py)
  /__schedule   changes the schedule of a scrape (days, time, rhythm, on/off;
                tools/scrape_schedule.py, writes the launchd plist); GET reports it

None of these routes ever sends an application or an email. Python standard library only.

Usage:
  python3 tools/serve_dashboard.py [--port 8765] [--no-open]
"""

import argparse
import datetime as dt
import http.server
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import urllib.parse
import webbrowser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
sys.path.insert(0, TOOLS)
import agent_job  # noqa: E402
import approve_pending  # noqa: E402
import smart_update_log  # noqa: E402
import tracker_actions  # noqa: E402

OVERVIEW_PAGE = "Applications.html"
JOBS_PAGE = "Jobs.html"
_build_lock = threading.Lock()
# If one of these files changes, the pages are stale.
SOURCES = ["job_search_tracker.csv", "todos.json", "dashboard_config.json", os.path.join("job_scraper", "seen_jobs.json"),
           os.path.join("gmail_sync", "pending.json"), os.path.join("gmail_sync", "smart_state.json"),
           os.path.join("gmail_sync", "changes.jsonl"), os.path.join("gmail_sync", "runs.jsonl"),
           agent_job.RUNS, os.path.join("outreach", "companies.json")]
SCRAPES_PAGE = "Scrapes.html"
# Mail check: tools/smart_update.sh writes lock and status file itself, so a run from the
# terminal blocks the button too. Tests can point to another script.
SMART_LOCK = os.path.join("logs", "smart-update.lock")
SMART_STATUS = os.path.join("logs", "smart-update.status.json")
EFFORTS = ("low", "medium", "high")
_smart_start = threading.Lock()
_smart_proc = None


def is_stale(root=ROOT, today=None):
    """Stale if the page is from yesterday ("today"/"tomorrow" are wrong then) or a source
    is newer than the page. Without a page, always."""
    try:
        built = os.path.getmtime(os.path.join(root, OVERVIEW_PAGE))
    except OSError:
        return True
    if dt.date.fromtimestamp(built) < (today or dt.date.today()):
        return True
    for src in SOURCES:
        try:
            if os.path.getmtime(os.path.join(root, src)) > built:
                return True
        except OSError:
            continue
    return False


def rebuild():
    """Rebuild the pages. Returns (ok, message). Before that timing_sweep.py ticks off past
    appointments and moves held interviews to feedback."""
    steps = ["timing_sweep.py", "build_dashboard.py"]
    with _build_lock:
        for script in steps:
            r = subprocess.run([sys.executable, os.path.join(TOOLS, script)], cwd=ROOT,
                               capture_output=True, text=True)
            if r.returncode != 0:
                return False, (r.stderr or r.stdout).strip()[-600:] or script + " failed"
    return True, "ok"


def smart_running(root=ROOT):
    """Is a mail check running? The lock of the script with its PID decides; an orphaned
    lock (crashed run) does not count."""
    try:
        with open(os.path.join(root, SMART_LOCK, "pid"), encoding="utf-8") as fh:
            pid = int(fh.read().strip())
    except (OSError, ValueError):
        pid = None
    if pid:
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except OSError:
            pass
    # A few milliseconds lie between Popen and the creation of the lock.
    return _smart_proc is not None and _smart_proc.poll() is None


def smart_status(root=ROOT):
    """State for the button: the status file of the script plus "running"."""
    try:
        with open(os.path.join(root, SMART_STATUS), encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data["running"] = smart_running(root)
    if data["running"] and data.get("finished"):
        # The new run is alive but has not overwritten the status file yet: it still shows
        # the previous, finished run, whose start time would make the clock show days.
        for stale in ("run", "started", "finished", "ok", "code", "summary", "step"):
            data.pop(stale, None)
    return data


def start_smart(effort="medium", root=ROOT):
    """Start tools/smart_update.sh in the background. Returns (http code, payload)."""
    global _smart_proc
    if effort not in EFFORTS:
        return 400, {"error": "effort must be low, medium or high"}
    script = os.environ.get("SMART_UPDATE_SCRIPT") or os.path.join(root, "tools", "smart_update.sh")
    with _smart_start:
        if smart_running(root):
            return 409, {"error": "the mail check is already running"}
        os.makedirs(os.path.join(root, "logs"), exist_ok=True)
        _smart_proc = subprocess.Popen(["/bin/bash", script, "--effort", effort], cwd=root,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, start_new_session=True)
    return 202, {"started": True, "effort": effort}


# Claude sessions end up in a terminal command: only this format.
MESSAGE_RE = approve_pending.MESSAGE_RE
SESSION_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
CLAUDE = os.environ.get("SMART_CLAUDE") or agent_job.find_claude()


_todo_lock = threading.Lock()


def set_todo_done(index, what, root=ROOT):
    """Tick in the agenda of Jobs.html: set exactly one to-do in todos.json to
    "done": true. Nothing is ever deleted (as in smart-update, Step 5c). `what` still has
    to match, otherwise the file changed since the page was built. While a mail check is
    running the tick has to wait: that run edits todos.json too."""
    if smart_running(root):
        return 409, {"error": "the mail check is running - try again in a moment"}
    try:
        index = int(index)
    except (TypeError, ValueError):
        return 400, {"error": "invalid to-do"}
    path = os.path.join(root, "todos.json")
    with _todo_lock:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            todos = data["todos"]
        except (OSError, ValueError, KeyError, TypeError):
            return 500, {"error": "todos.json is not readable"}
        if not (0 <= index < len(todos)) or todos[index].get("what") != what:
            return 409, {"error": "the to-do has changed - reload the page"}
        todos[index]["done"] = True
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, path)
    if root == ROOT:
        ok, err = rebuild()
        if not ok:
            return 500, {"error": "ticked, but the pages were not rebuilt: " + err}
    return 200, {"ok": True}


# Writing buttons run as their own process, like the build scripts: the server runs for
# days, and this way every click uses the current code without a restart. With this exit
# code approve_pending.py and tracker_actions.py report "not possible with a click".
APPROVE_SCRIPT = os.path.join(TOOLS, "approve_pending.py")
SCHEDULE_SCRIPT = os.path.join(TOOLS, "scrape_schedule.py")
MARK_SCRIPT = os.path.join(TOOLS, "tracker_actions.py")
REFUSED_EXIT = 3


def run_tool(argv, root=ROOT):
    """Start a writing tool with --root and return (http code, text): 200 with its message,
    409 with the reason of a refusal, 500 on a crash (also a syntax or import error) with
    the end of the error output."""
    try:
        # Fixed UTF-8: LANG is missing under launchd, and company names have accents.
        r = subprocess.run([sys.executable] + argv + ["--root", str(root)], cwd=str(root),
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
                           encoding="utf-8", errors="replace",
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    except (OSError, subprocess.TimeoutExpired) as e:
        return 500, "%s: %s" % (os.path.basename(argv[0]), e)
    if r.returncode == 0:
        return 200, r.stdout.strip()
    err = (r.stderr or r.stdout).strip()
    if r.returncode == REFUSED_EXIT:
        return 409, err
    return 500, err[-600:] or "%s failed" % os.path.basename(argv[0])


# One click after the other: two approvals at once would write tracker and pending.json
# from the same old state.
_approve_lock = threading.Lock()


def approve(message_id, root=ROOT):
    """ "Accept": record the proposal and rebuild the pages."""
    if not MESSAGE_RE.match(message_id or ""):
        return 400, {"error": "invalid email id"}
    with _approve_lock:
        code, msg = run_tool([APPROVE_SCRIPT, message_id], root)
    if code != 200:
        return code, {"error": msg if code == 409 else "not recorded: " + msg}
    if root == ROOT:
        ok, err = rebuild()
        if not ok:
            return 500, {"error": "recorded, but the pages were not rebuilt: " + err}
    return 200, {"ok": True, "message": msg}


def chat_command(message_id, root=ROOT):
    """The command for the terminal: continue the session of the run that made the
    proposal; if there is none (older run), a new /gmail-sync."""
    session = smart_update_log.session_for(message_id, None if root == ROOT else root)
    if session and SESSION_RE.match(session):
        tail = "--resume " + session
    else:
        session, tail = None, shlex.quote("/gmail-sync")
    return "cd %s && %s %s" % (shlex.quote(root), shlex.quote(CLAUDE), tail), session


def open_terminal(command):
    """Open a terminal window with the command. The first time macOS asks whether the
    service may control Terminal. Without macOS the page shows the command instead.
    SMART_TERMINAL replaces this for tests."""
    opener = os.environ.get("SMART_TERMINAL")
    if opener:
        argv = [opener, command]
    elif sys.platform != "darwin":
        return False, "only automatic on macOS"
    else:
        quoted = command.replace("\\", "\\\\").replace('"', '\\"')
        argv = ["/usr/bin/osascript", "-e",
                'tell application "Terminal"\n activate\n do script "%s"\nend tell' % quoted]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return r.returncode == 0, (r.stderr or r.stdout).strip()[-300:]


def chat(message_id, root=ROOT):
    if not MESSAGE_RE.match(message_id or ""):
        return 400, {"error": "invalid email id"}
    command, session = chat_command(message_id, root)
    ok, err = open_terminal(command)
    payload = {"opened": ok, "session": session, "command": command}
    if not ok:
        payload["error"] = "Terminal could not be opened (%s). Run it yourself: %s" % (err, command)
    return (200 if ok else 500), payload


_agent_start = threading.Lock()
# Started but not registered yet: prevents two runs for the same job on a double click in
# the first second.
_starting = {}


def start_agent(kind, keys, effort="medium", root=ROOT, note=""):
    """Start tools/agent_job.py in the background. Returns (http code, payload).

    The server assigns the run id, so the page can follow exactly this run and reload when
    it is done, even if it only registers a second later. The rules of the buttons and the
    parallelism are checked here once so that the click gets an answer right away; the
    binding check is made by the run itself under its lock."""
    try:
        _, model, _, label = agent_job.plan(kind, keys, agent_job.load_seen(), effort, note=note)
    except agent_job.Refused as e:
        return 400, {"error": str(e)}
    except (OSError, ValueError, KeyError):
        return 500, {"error": "seen_jobs.json is not readable"}
    with _agent_start:
        why = agent_job.conflict(kind, keys, root) or next(
            ("something is already running for this job" for r in _starting.values() if set(r["keys"]) & set(keys)), None)
        if why:
            return 409, {"error": why}
        run_id = agent_job.new_run_id()
        os.makedirs(os.path.join(root, "logs"), exist_ok=True)
        argv = [sys.executable, os.path.join(TOOLS, "agent_job.py"), kind, "--effort", effort, "--run", run_id]
        if note:
            argv += ["--note", note]
        for k in keys:
            argv += ["--key", k]
        proc = subprocess.Popen(argv, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        _starting[run_id] = {"kind": kind, "keys": list(keys), "label": label, "model": model,
                             "started": dt.datetime.now().isoformat(timespec="seconds")}
        threading.Thread(target=lambda: (proc.wait(), _starting.pop(run_id, None)), daemon=True).start()
    return 202, {"started": True, "run": run_id, "label": label, "model": model, "kind": kind, "keys": keys}


def agent_status(root=ROOT):
    """agent_job.status plus the runs that were started but not registered yet, otherwise
    the page sees "nothing is running" in the first second."""
    data = agent_job.status(root)
    ids = {r.get("run") for r in data["runs"]}
    for run_id, meta in list(_starting.items()):
        if run_id not in ids:
            data["runs"].append(dict(meta, run=run_id))
    data["running"] = bool(data["runs"])
    return data


def set_skipped(keys, skip, reason="", root=ROOT, kind="job"):
    """ "Not interested" and "Restore": a whole ad (or outreach company), reason in the log."""
    if not keys:
        return 400, {"error": "no job chosen"}
    reason = " ".join((reason or "").split())[:200]
    reason = "skipped by hand" + (": " + reason if reason else "")
    if kind == "outreach":
        if len(keys) != 1:
            return 400, {"error": "exactly one company"}
        argv = [sys.executable, os.path.join(TOOLS, "outreach_state.py"), "skip" if skip else "unskip", keys[0]]
        argv += ["--reason", reason] if skip else []
    else:
        argv = [sys.executable, os.path.join(TOOLS, "rank_state.py"), "skip" if skip else "unskip"]
        argv += list(keys) + (["--reason", reason] if skip else [])
    r = subprocess.run(argv, cwd=root, capture_output=True, text=True)
    if r.returncode != 0:
        return 400, {"error": (r.stderr or r.stdout).strip()[-300:]}
    if root == ROOT:
        ok, err = rebuild()
        if not ok:
            return 500, {"error": "saved, but the pages were not rebuilt: " + err}
    return 200, {"ok": True, "reason": reason if skip else None}


_mark_lock = threading.Lock()


def mark(what, keys, root=ROOT):
    """ "Sent" / "Followed up": exactly one tracker row, then rebuild. If an AI run is working
    on that row (follow-up, record), the click has to wait: both write it."""
    if what not in tracker_actions.WHAT or len(keys) != 1:
        return 400, {"error": "invalid"}
    if any(set(r.get("keys") or []) & set(keys) for r in agent_status(root)["runs"]):
        return 409, {"error": "an AI run is working on this job - try again in a moment"}
    with _mark_lock:
        code, msg = run_tool([MARK_SCRIPT, what, keys[0]], root)
    if code != 200:
        return code, {"error": msg if code == 409 else "not recorded: " + msg}
    if root == ROOT:
        ok, err = rebuild()
        if not ok:
            return 500, {"error": "recorded, but the pages were not rebuilt: " + err}
    return 200, {"ok": True, "message": msg}


_schedule_lock = threading.Lock()


def set_schedule(track, days, time, every="1", on="1", root=ROOT):
    """Change the schedule of a scrape track. scrape_schedule.py validates."""
    if not re.match(r"^[0-6](,[0-6])*$", days or ""):
        return 400, {"error": "at least one weekday"}
    argv = [SCHEDULE_SCRIPT, "set", track or "", "--days", days, "--time", time or "", "--every", every or "1"]
    if on != "1":
        argv.append("--off")
    with _schedule_lock:
        code, msg = run_tool(argv, root)
    if code != 200:
        return code, {"error": msg if code == 409 else "not changed: " + msg}
    try:
        return 200, {"ok": True, "plan": json.loads(msg)}
    except ValueError:
        return 500, {"error": "unexpected answer: " + msg[-200:]}


def schedule_status():
    r = subprocess.run([sys.executable, SCHEDULE_SCRIPT, "show"], cwd=ROOT, capture_output=True,
                       timeout=30, encoding="utf-8", errors="replace")
    try:
        return 200, json.loads(r.stdout)
    except ValueError:
        return 500, {"error": (r.stderr or r.stdout).strip()[-300:]}


def agent_chat(run_id, root=ROOT):
    session = agent_job.session_for(run_id, root)
    if not session or not SESSION_RE.match(session):
        return 404, {"error": "run without a session"}
    command = "cd %s && %s --resume %s" % (shlex.quote(root), shlex.quote(CLAUDE), session)
    ok, err = open_terminal(command)
    payload = {"opened": ok, "command": command}
    if not ok:
        payload["error"] = "Terminal could not be opened (%s). Run it yourself: %s" % (err, command)
    return (200 if ok else 500), payload


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    def _local_origin(self):
        # Against other websites that try to trigger the button routes.
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if host.split(":")[0] not in ("127.0.0.1", "localhost"):
            return False
        return origin is None or origin.split("://", 1)[-1] == host

    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        path, _, query = self.path.partition("?")
        if path not in ("/__update", "/__smart", "/__approve", "/__chat", "/__agent", "/__agentchat",
                        "/__skip", "/__unskip", "/__todo", "/__schedule", "/__mark") or not self._local_origin():
            return self._json(404, {"error": "unknown"})
        qs = urllib.parse.parse_qs(query)
        if path == "/__agent":
            return self._json(*start_agent(qs.get("kind", [""])[0], qs.get("key", []),
                                           qs.get("effort", ["medium"])[0], note=qs.get("note", [""])[0]))
        if path == "/__schedule":
            g = lambda k, d="": qs.get(k, [d])[0]  # noqa: E731
            return self._json(*set_schedule(g("track"), g("days"), g("time"), g("every", "1"), g("on", "1")))
        if path == "/__mark":
            return self._json(*mark(qs.get("what", [""])[0], qs.get("key", [])))
        if path == "/__todo":
            return self._json(*set_todo_done(qs.get("i", [""])[0], qs.get("what", [""])[0]))
        if path == "/__agentchat":
            return self._json(*agent_chat(qs.get("run", [""])[0]))
        if path in ("/__skip", "/__unskip"):
            return self._json(*set_skipped(qs.get("key", []), path == "/__skip",
                                           qs.get("reason", [""])[0], kind=qs.get("kind", ["job"])[0]))
        if path in ("/__approve", "/__chat"):
            mid = urllib.parse.parse_qs(query).get("id", [""])[0]
            return self._json(*(approve(mid) if path == "/__approve" else chat(mid)))
        if path == "/__smart":
            effort = urllib.parse.parse_qs(query).get("effort", ["medium"])[0]
            return self._json(*start_smart(effort))
        ok, msg = rebuild()
        self._json(200 if ok else 500, {"ok": ok, "error": None if ok else msg})

    def do_GET(self):
        if not self._local_origin() or any(p.startswith(".") for p in self.path.split("?")[0].split("/")):
            return self.send_error(404)
        if self.path.split("?")[0] == "/__smart/status":
            return self._json(200, smart_status())
        if self.path.split("?")[0] == "/__schedule":
            return self._json(*schedule_status())
        if self.path.split("?")[0] == "/__agent/status":
            return self._json(200, agent_status())
        # Build fresh when opened, if necessary: the page is right every morning without
        # anybody pressing "Update".
        if self.path.split("?")[0] in ("/", "/" + OVERVIEW_PAGE, "/Mail-Check.html", "/" + SCRAPES_PAGE,
                                       "/" + JOBS_PAGE) and is_stale():
            ok, msg = rebuild()
            if not ok:
                sys.stderr.write("Automatic rebuild failed: %s\n" % msg)
        if self.path.split("?")[0] == "/":
            self.path = "/" + JOBS_PAGE
        super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        if self.command == "POST":
            sys.stderr.write("Updated (%s)\n" % (fmt % args))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()
    ok, msg = rebuild()
    if not ok:
        print("The pages could not be built:\n" + msg, file=sys.stderr)
        sys.exit(1)
    http.server.ThreadingHTTPServer.allow_reuse_address = True
    try:
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError:
        # Already running (second double click): only open the page.
        print("Port %d is in use, opening the running dashboard." % args.port)
        if not args.no_open:
            webbrowser.open("http://127.0.0.1:%d/%s" % (args.port, JOBS_PAGE))
        return
    url = "http://127.0.0.1:%d/%s" % (args.port, JOBS_PAGE)
    print("Dashboard running at %s (closing the window stops it)" % url)
    if not args.no_open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
