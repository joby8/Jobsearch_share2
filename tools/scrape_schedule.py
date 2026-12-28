#!/usr/bin/env python3
"""Schedule of the automatic scrapes: when and in which rhythm, per track (macOS).

The truth is the active launchd file under ~/Library/LaunchAgents, no configuration of its
own next to it: what this tool shows is exactly what macOS runs.

  main    jobsearch.scrape         tools/scrape_routine.sh
  summer  jobsearch.scrape.summer  tools/scrape_routine.sh --track summer

A plan is: weekdays (launchd counting, 0 = Sunday ... 6 = Saturday), a time and a rhythm
(every week or every 2 weeks; with 2 the script only runs in even calendar weeks, launchd
itself knows no two-week rhythm). When switched off the file stays, with `Disabled`, so the
times are still there when it is switched on again.

  python3 tools/scrape_schedule.py show
  python3 tools/scrape_schedule.py set main --days 1,4 --time 08:07 [--every 2] [--off]

The dashboard calls it through tools/serve_dashboard.py (/__schedule). On other systems put
`bash tools/scrape_routine.sh` into cron yourself. Python standard library only. For tests:
SCRAPE_SCHEDULE_AGENTS (folder instead of ~/Library/LaunchAgents) and
SCRAPE_SCHEDULE_NO_LAUNCHCTL=1.
"""

import argparse
import datetime as dt
import json
import os
import plistlib
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LABELS = {"main": "jobsearch.scrape", "summer": "jobsearch.scrape.summer"}
DAY_WORDS = {1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat", 0: "Sun"}
DAY_ORDER = (1, 2, 3, 4, 5, 6, 0)
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
EVERY = (1, 2)
# Exit code for "not possible like this" (as in approve_pending.py / tracker_actions.py).
REFUSED_EXIT = 3


class Refused(Exception):
    pass


def agents_dir():
    return os.environ.get("SCRAPE_SCHEDULE_AGENTS") or os.path.expanduser("~/Library/LaunchAgents")


def plist_path(track):
    return os.path.join(agents_dir(), LABELS[track] + ".plist")


def domain():
    return "gui/%d" % os.getuid()


def read(track):
    """Plan of a track from its plist. Without a file: off."""
    try:
        with open(plist_path(track), "rb") as fh:
            p = plistlib.load(fh)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return {"track": track, "installed": False, "on": False, "days": [], "time": None, "every": 1}
    slots = p.get("StartCalendarInterval") or []
    if isinstance(slots, dict):
        slots = [slots]
    days = sorted({int(s["Weekday"]) % 7 for s in slots if "Weekday" in s}, key=DAY_ORDER.index)
    if slots and not days:
        days = list(DAY_ORDER)  # a slot without Weekday means daily
    first = slots[0] if slots else {}
    time = "%02d:%02d" % (int(first.get("Hour", 0)), int(first.get("Minute", 0))) if slots else None
    args = [str(a) for a in p.get("ProgramArguments") or []]
    every = int(args[args.index("--every") + 1]) if "--every" in args[:-1] else 1
    return {"track": track, "installed": True, "on": not p.get("Disabled", False) and bool(slots),
            "days": days, "time": time, "every": every if every in EVERY else 1}


def next_run(plan, now=None):
    """Next run as ISO time, or None (off, no days)."""
    if not plan.get("on") or not plan.get("days") or not plan.get("time"):
        return None
    now = now or dt.datetime.now()
    hh, mm = map(int, plan["time"].split(":"))
    for add in range(0, 22):
        day = (now + dt.timedelta(days=add)).date()
        at = dt.datetime.combine(day, dt.time(hh, mm))
        if at <= now or (day.weekday() + 1) % 7 not in plan["days"]:
            continue
        if plan.get("every", 1) == 2 and day.isocalendar()[1] % 2:
            continue
        return at.isoformat(timespec="minutes")
    return None


def describe(plan):
    """Short phrase for the tile, e.g. "Mon, Thu · 08:07" or "every 2 weeks Mon · 08:07"."""
    if not plan.get("on") or not plan.get("days"):
        return "off"
    days = plan["days"]
    if len(days) == 7:
        word = "daily"
    elif sorted(days) == [1, 2, 3, 4, 5]:
        word = "weekdays"
    else:
        word = ", ".join(DAY_WORDS[d] for d in sorted(days, key=DAY_ORDER.index))
    return ("every 2 weeks " if plan.get("every") == 2 else "") + word + " · " + plan["time"]


def no_launchctl():
    return bool(os.environ.get("SCRAPE_SCHEDULE_NO_LAUNCHCTL")) or sys.platform != "darwin"


def loaded(track):
    """Does launchd know the job? None if that cannot be checked (tests, not macOS)."""
    if no_launchctl():
        return None
    r = subprocess.run(["/bin/launchctl", "print", "%s/%s" % (domain(), LABELS[track])],
                       capture_output=True, text=True)
    return r.returncode == 0


def show(check_loaded=True, now=None):
    out = {}
    for track in LABELS:
        plan = read(track)
        plan["next"] = next_run(plan, now)
        plan["text"] = describe(plan)
        if check_loaded:
            plan["loaded"] = loaded(track)
        out[track] = plan
    return out


def build_plist(track, days, time, every, on, root=ROOT):
    hh, mm = map(int, time.split(":"))
    args = ["/bin/bash", os.path.join(root, "tools", "scrape_routine.sh")]
    if track != "main":
        args += ["--track", track]
    if every != 1:
        args += ["--every", str(every)]
    p = {
        "Label": LABELS[track],
        "ProgramArguments": args,
        "WorkingDirectory": root,
        "StartCalendarInterval": [{"Weekday": d, "Hour": hh, "Minute": mm}
                                  for d in sorted(days, key=DAY_ORDER.index)],
        "RunAtLoad": False,
        "StandardOutPath": os.path.join(root, "logs", "launchd.out.log"),
        "StandardErrorPath": os.path.join(root, "logs", "launchd.err.log"),
    }
    if not on:
        p["Disabled"] = True
    return p


def validate(track, days, time, every):
    if track not in LABELS:
        raise Refused("track must be main or summer")
    if not TIME_RE.match(time or ""):
        raise Refused("time as HH:MM, e.g. 08:07")
    if every not in EVERY:
        raise Refused("rhythm: every week (1) or every 2 weeks (2)")
    if not days or any(d not in DAY_WORDS for d in days):
        raise Refused("at least one weekday (0 = Sun ... 6 = Sat)")


def apply(track, days, time, every=1, on=True, root=ROOT):
    """Write the plist and reload launchd. Returns the new plan."""
    validate(track, days, time, every)
    if sys.platform != "darwin" and not os.environ.get("SCRAPE_SCHEDULE_NO_LAUNCHCTL"):
        raise Refused("the schedule needs macOS (launchd); use cron with tools/scrape_routine.sh instead")
    time = "%02d:%s" % (int(time.split(":")[0]), time.split(":")[1])
    path = plist_path(track)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.environ.get("SCRAPE_SCHEDULE_NO_LAUNCHCTL"):
        # bootout also ends a scrape that is running. Better to refuse then.
        if running(track):
            raise Refused("the scrape is running - try again after the run")
        subprocess.run(["/bin/launchctl", "bootout", "%s/%s" % (domain(), LABELS[track])],
                       capture_output=True, text=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        plistlib.dump(build_plist(track, days, time, every, on, root), fh)
    os.replace(tmp, path)
    if on and not os.environ.get("SCRAPE_SCHEDULE_NO_LAUNCHCTL"):
        r = subprocess.run(["/bin/launchctl", "bootstrap", domain(), path], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("launchctl bootstrap: %s" % (r.stderr or r.stdout).strip()[-300:])
    plan = read(track)
    plan["next"] = next_run(plan)
    plan["text"] = describe(plan)
    return plan


def running(track):
    """Is the launchd job running (state = running)?"""
    r = subprocess.run(["/bin/launchctl", "print", "%s/%s" % (domain(), LABELS[track])],
                       capture_output=True, text=True)
    return r.returncode == 0 and re.search(r"^\s*state = running", r.stdout, re.M) is not None


def parse_days(text):
    try:
        return sorted({int(x) % 7 for x in re.split(r"[,\s]+", text.strip()) if x}, key=DAY_ORDER.index)
    except ValueError:
        raise Refused("weekdays as numbers, e.g. 1,4")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("show", "set"))
    ap.add_argument("track", nargs="?")
    ap.add_argument("--days", default="")
    ap.add_argument("--time", default="")
    ap.add_argument("--every", type=int, default=1)
    ap.add_argument("--off", action="store_true")
    ap.add_argument("--root", default=ROOT)
    args = ap.parse_args()
    if args.cmd == "show":
        print(json.dumps(show(), ensure_ascii=False, indent=2))
        return 0
    try:
        plan = apply(args.track, parse_days(args.days), args.time, args.every, not args.off,
                     os.path.abspath(args.root))
    except Refused as e:
        print(str(e), file=sys.stderr)
        return REFUSED_EXIT
    print(json.dumps(plan, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
