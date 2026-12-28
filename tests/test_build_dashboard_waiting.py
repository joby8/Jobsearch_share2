"""Tests for the `waiting` / `feedback` statuses and the pipeline widget in
tools/build_dashboard.py.

Both statuses mean the employer has the next move (`waiting`: a question is out,
`feedback`: an interview was held). They must never produce an "Prepare
interview" or "Send" to-do, and suggest "Follow up" only after
WAITING_FOLLOWUP_DAYS counted from the latest dated note. The pipeline puts
every open status in exactly one stage.
"""
import datetime as dt
import importlib.util
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("build_dashboard", REPO / "tools" / "build_dashboard.py")
bd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bd)
bd.TODAY = dt.date(2026, 10, 19)


def record(status, notes="", company="Acme", date="2026-09-04", deadline=""):
    label, group = bd.STATUS_META[status][:2]
    row = {"company": company, "date": date, "deadline": deadline, "notes": notes,
           "contact_person": "", "status": status}
    return {"row": row, "status": status, "info": {}, "label": label, "group": group,
            "anchor": "bew-" + company.lower(), "track": "main"}


class WaitingStatuses(unittest.TestCase):
    def test_statuses_are_known_and_open(self):
        for status in bd.WAITING_STATUSES:
            self.assertIn(status, bd.STATUS_META)
            self.assertNotEqual(bd.STATUS_META[status][1], "done")

    def test_no_todo_right_after_last_contact(self):
        for status in bd.WAITING_STATUSES:
            todo = bd.next_actions([record(status, "2026-10-19 interview held", deadline="2026-10-25")], [])
            self.assertEqual(todo, [], status)

    def test_follow_up_counts_from_latest_note_date(self):
        todo = bd.next_actions([record("feedback", "2026-09-04 applied | 2026-10-10 interview held")], [])
        self.assertEqual([t["what"] for t in todo], ["Follow up: Acme"])
        self.assertEqual(todo[0]["when"], "for 9 days")
        self.assertIn("for a decision", todo[0]["why"])


class Pipeline(unittest.TestCase):
    def test_every_open_status_sits_in_exactly_one_stage(self):
        staged = [s for *_, statuses in bd.PIPELINE for s in statuses]
        self.assertEqual(len(staged), len(set(staged)))
        open_statuses = {k for k, meta in bd.STATUS_META.items() if meta[1] != "done"}
        self.assertEqual(set(staged), open_statuses)

    def test_counts_and_closed_footer(self):
        recs = [record("applied", company="A"), record("waiting", company="B"),
                record("feedback", company="C"), record("rejected", company="D")]
        out = bd.pipeline(recs)
        self.assertIn("<b>3</b> open", out)
        self.assertIn("<b>1</b> closed", out)
        self.assertIn('href="#bew-c"', out)
        self.assertNotIn('href="#bew-d"', out)


if __name__ == "__main__":
    unittest.main()
