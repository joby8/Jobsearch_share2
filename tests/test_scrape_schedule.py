"""tools/scrape_schedule.py: the dashboard's scrape timetable reads and writes the launchd plist."""

import datetime as dt
import os
import plistlib
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import scrape_schedule as ss  # noqa: E402


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.env = {"SCRAPE_SCHEDULE_AGENTS": self.tmp.name, "SCRAPE_SCHEDULE_NO_LAUNCHCTL": "1"}
        self.old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def test_missing_plist_is_off(self):
        plan = ss.read("summer")
        self.assertEqual((plan["installed"], plan["on"], ss.describe(plan)), (False, False, "off"))
        self.assertIsNone(ss.next_run(plan))

    def test_round_trip_main_and_summer(self):
        plan = ss.apply("main", [4, 1], "8:07", 1, True, root="/r")
        self.assertEqual((plan["days"], plan["time"], plan["every"], plan["on"]), ([1, 4], "08:07", 1, True))
        self.assertEqual(plan["text"], "Mon, Thu · 08:07")
        with open(Path(self.tmp.name) / "jobsearch.scrape.plist", "rb") as fh:
            p = plistlib.load(fh)
        self.assertEqual(p["ProgramArguments"], ["/bin/bash", "/r/tools/scrape_routine.sh"])
        self.assertEqual(p["StartCalendarInterval"][0], {"Weekday": 1, "Hour": 8, "Minute": 7})
        summer = ss.apply("summer", [0], "19:30", 2, True, root="/r")
        self.assertEqual(summer["text"], "every 2 weeks Sun · 19:30")
        with open(Path(self.tmp.name) / "jobsearch.scrape.summer.plist", "rb") as fh:
            args = plistlib.load(fh)["ProgramArguments"]
        self.assertEqual(args[2:], ["--track", "summer", "--every", "2"])

    def test_off_keeps_times(self):
        ss.apply("main", [1, 2, 3, 4, 5], "07:15", 1, False, root="/r")
        plan = ss.read("main")
        self.assertEqual((plan["on"], plan["days"], plan["time"]), (False, [1, 2, 3, 4, 5], "07:15"))
        plan["on"] = True
        self.assertEqual(ss.describe(plan), "weekdays · 07:15")

    def test_rejects_bad_input(self):
        for args in (("x", [1], "08:00", 1), ("main", [], "08:00", 1), ("main", [1], "25:00", 1),
                     ("main", [1], "08:00", 3)):
            with self.assertRaises(ss.Refused):
                ss.apply(*args)

    def test_next_run_respects_days_time_and_every(self):
        now = dt.datetime(2026, 11, 15, 12, 0)  # Sunday, week 46
        plan = {"on": True, "days": [1], "time": "08:07", "every": 1}
        self.assertEqual(ss.next_run(plan, now), "2026-11-16T08:07")
        plan["every"] = 2  # week 47 is odd -> week 48
        self.assertEqual(ss.next_run(plan, now), "2026-11-23T08:07")
        self.assertEqual(ss.next_run({"on": True, "days": [0], "time": "13:00", "every": 1}, now),
                         "2026-11-15T13:00")

    def test_cli_refuses_with_exit_3(self):
        r = subprocess.run([sys.executable, str(REPO / "tools" / "scrape_schedule.py"), "set", "main",
                            "--days", "1", "--time", "nope"], capture_output=True, text=True,
                           env=dict(os.environ, **self.env))
        self.assertEqual(r.returncode, ss.REFUSED_EXIT)


class RoutineTrackTest(unittest.TestCase):
    def test_routine_record_carries_track(self):
        sys.path.insert(0, str(REPO / "tools"))
        import agent_job
        self.assertEqual(agent_job.routine_record("2026-11-16T08:07:00", 0, "", track="summer")["keys"], ["summer"])
        self.assertEqual(agent_job.routine_record("2026-11-16T08:07:00", 0, "", track="summer")["label"],
                         "Scrape (schedule, summer)")
        self.assertEqual(agent_job.routine_record("2026-11-16T08:07:00", 0, "")["keys"], [])

    def test_script_takes_track_and_every(self):
        script = (REPO / "tools" / "scrape_routine.sh").read_text(encoding="utf-8")
        for needle in ('--track)', '--every)', 'COMMAND="/scrape summer"', 'scrape-note --key "$TRACK"',
                       'routine --key "$TRACK"', "scrape-routine.lock"):
            self.assertIn(needle, script)
        r = subprocess.run(["/bin/bash", "-n", str(REPO / "tools" / "scrape_routine.sh")], capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
