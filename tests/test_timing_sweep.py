"""Tests for tools/timing_sweep.py: past appointments ticked, held interviews moved on.

The clock decides only what it can: an appointment whose time is over, a prep
whose evening has passed, an interview whose slot is two hours gone. Tasks
without a time (a reply, a form, a calendar clean-up) stay open and visibly
overdue. Nothing is deleted, the tracker keeps its other fields and line
ending, and a running smart update makes the sweep wait.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import timing_sweep as ts  # noqa: E402

HEAD = ("date,company,sector,role,role_type,channel,status,contact_person,fit_rating,notes,"
        "cv_file,cover_letter_file,source,deadline,track,ref")
NOW = dt.datetime(2026, 10, 27, 14, 0)


class Sweep(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.todos = [
            {"what": "Acme: meeting with Sam 26 Oct 09:00", "due": "2026-10-26"},     # time in the text
            {"what": "Site visit", "due": "2026-10-27 13:00", "kind": "appointment"},            # over at 15:00
            {"what": "Prepare the site visit", "due": "2026-10-26 20:00", "kind": "prep"},
            {"what": "Calendar: delete the entry of 26 Oct", "due": "2026-10-25"},             # a task
            {"what": "Reply to Ada by 12:00", "due": "2026-10-20", "kind": "reply"},       # a task in spite of the time
            {"what": "Event", "due": "2026-10-26", "kind": "appointment"},                     # all day, yesterday
            {"what": "Old", "due": "2026-10-01 10:00", "done": True},
        ]
        (self.root / "todos.json").write_text(
            json.dumps({"_info": "x", "todos": self.todos}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rows = [
            ["2026-10-12", "Clinico", "", "Student Worker", "", "portal", "interview", "", "61",
             "2026-10-20 gmail-sync: Invitation | Appointment: 2026-10-27 11:00", "", "", "", "", "", ""],
            ["2026-10-12", "Later", "", "Intern", "", "portal", "interview", "", "70",
             "Appointment: 2026-10-20 10:00 | Appointment: 2026-11-05 09:00", "", "", "", "", "", ""],
            ["2026-10-12", "NoDate", "", "Intern", "", "portal", "interview", "", "70", "Invitation", "", "", "", "", "", ""],
            ["2026-10-12", "Done", "", "Intern", "", "portal", "feedback", "", "70", "Appointment: 2026-10-01 10:00",
             "", "", "", "", "", ""],
        ]
        lines = [HEAD] + [",".join(r) for r in rows]
        (self.root / "job_search_tracker.csv").write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
        folder = self.root / "documents" / "applications" / "clinico_student_worker"
        folder.mkdir(parents=True)
        (folder / "outcome.md").write_text("# Outcome: Clinico — Student Worker\n\n**Status:** interview\n\n"
                                           "## Notes\n- 2026-10-12: Applied.\n", encoding="utf-8")

    def todo_state(self):
        data = json.loads((self.root / "todos.json").read_text(encoding="utf-8"))
        return [bool(t.get("done")) for t in data["todos"]], data

    def test_only_appointments_whose_time_is_over_are_ticked(self):
        out = ts.run(str(self.root), NOW)
        done, data = self.todo_state()
        self.assertEqual(done, [True, False, True, False, False, True, True])
        self.assertEqual(len(out["todos_done"]), 3)
        self.assertTrue(data["todos"][0]["why"].endswith("(done automatically: appointment over)"))
        self.assertEqual(data["_info"], "x")
        self.assertEqual(len(data["todos"]), 7, "nothing is deleted")
        ts.run(str(self.root), dt.datetime(2026, 10, 27, 15, 1))
        self.assertTrue(self.todo_state()[0][1], "the 13:00 site visit counts as over two hours later")

    def test_held_interview_moves_to_feedback_with_note_and_outcome(self):
        out = ts.run(str(self.root), NOW)
        self.assertEqual(out["interviews_to_feedback"], ["Clinico"])
        raw = (self.root / "job_search_tracker.csv").read_bytes().decode("utf-8")
        lines = raw.split("\r\n")
        self.assertIn(",feedback,", lines[1])
        self.assertIn("| 2026-10-27 interview held (appointment over, moved to feedback automatically)", lines[1])
        self.assertIn(",interview,", lines[2], "a later slot is still ahead")
        self.assertIn(",interview,", lines[3], "no date, no move")
        self.assertNotIn("\n", raw.replace("\r\n", ""), "line ending kept")
        outcome = (self.root / "documents" / "applications" / "clinico_student_worker" / "outcome.md").read_text(encoding="utf-8")
        self.assertIn("**Status:** feedback", outcome)
        self.assertIn("- 2026-10-27: Interview held", outcome)

    def test_dry_run_writes_nothing(self):
        before = [(p, p.read_bytes()) for p in self.root.rglob("*") if p.is_file()]
        out = ts.run(str(self.root), NOW, dry=True)
        self.assertEqual(out["interviews_to_feedback"], ["Clinico"])
        for p, b in before:
            self.assertEqual(p.read_bytes(), b, p.name)

    def test_waits_while_smart_update_runs(self):
        lock = self.root / "logs" / "smart-update.lock"
        lock.mkdir(parents=True)
        (lock / "pid").write_text(str(os.getpid()), encoding="utf-8")
        self.assertEqual(ts.run(str(self.root), NOW), {"skipped": "mail check running"})
        self.assertEqual(self.todo_state()[0][0], False)

    def test_cli(self):
        proc = subprocess.run([sys.executable, str(REPO / "tools" / "timing_sweep.py"), "--root", str(self.root),
                               "--now", "2026-10-27 14:00", "--dry-run"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["interviews_to_feedback"], ["Clinico"])


if __name__ == "__main__":
    unittest.main()
