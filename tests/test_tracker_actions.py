"""The buttons "Sent" and "Followed up" on Jobs.html: tools/tracker_actions.py records
without Claude what /outcome writes for them (Step 2b Logging, Step 4), and
POST /__mark in tools/serve_dashboard.py calls it.

Everything happens in a throwaway folder; a real tracker is never touched.
"""
import datetime as dt
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ta = _load("tracker_actions")
sd = _load("serve_dashboard")

DAY = dt.date(2026, 11, 3)
HEAD = "date,company,sector,role,role_type,channel,status,contact_person,fit_rating,notes,cv_file,cover_letter_file,source,deadline,track,ref\r\n"
DRAFTED = ('2026-10-28,Ledger ApS,,Data Scientist,,portal,drafted,Ada,68,"Draft | Deadline 2026-11-10",'
           'cv/main_ledger.tex,cover_letters/cover_ledger.tex,https://x,2026-11-10,,thehub:6a01\r\n')
PITCH = ('2026-10-14,Heartwave,,Student Assistant (speculative),,speculative,applied,Ada (ada@heartwave.example),,'
         'Pitch,cv/main_speculative_general.tex,documents/outreach/heartwave/email.md,https://c,,,outreach:heartwave\r\n')
NOREF = '2026-09-09,Cornershop,Retail,Bike Shop,Student job,,drafted,,,,,,,,,\r\n'


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        self.write(HEAD + DRAFTED + PITCH + NOREF)

    def write(self, text):
        with open(os.path.join(self.root, "job_search_tracker.csv"), "w", encoding="utf-8", newline="") as fh:
            fh.write(text)

    def tracker(self):
        with open(os.path.join(self.root, "job_search_tracker.csv"), encoding="utf-8", newline="") as fh:
            return fh.read()

    def rows(self):
        return {ta.row_key(r): r for r in ta.load_rows(self.root)}


class Keys(Base):
    def test_ref_names_the_row_and_without_ref_company_and_role(self):
        self.assertEqual(sorted(self.rows()), ["outreach:heartwave", "row:cornershop_bike_shop", "thehub:6a01"])

    def test_two_rows_with_the_same_key_are_refused(self):
        self.write(HEAD + DRAFTED + DRAFTED)
        with self.assertRaises(ta.Refused):
            ta.find_row(ta.load_rows(self.root), "thehub:6a01")
        with self.assertRaises(ta.Refused):
            ta.mark("sent", "thehub:6a01", self.root, DAY)

    def test_archive_dir_follows_the_folder_rule_or_the_files_of_the_row(self):
        rows = self.rows()
        self.assertEqual(ta.archive_dir(rows["outreach:heartwave"], self.root),
                         os.path.join("documents", "applications", "heartwave_student_assistant_speculative"))
        os.makedirs(os.path.join(self.root, "documents", "applications", "bike-shops"))
        row = dict(rows["row:cornershop_bike_shop"], cv_file="documents/applications/bike-shops/cv_draft.tex")
        self.assertEqual(ta.archive_dir(row, self.root), os.path.join("documents", "applications", "bike-shops"))
        self.assertEqual(ta.followup_draft(row, self.root),
                         os.path.join("documents", "applications", "bike-shops", "followup_draft.md"))


class Sent(Base):
    def test_drafted_becomes_applied_today_and_nothing_else_changes(self):
        msg = ta.mark("sent", "thehub:6a01", self.root, DAY)
        self.assertIn("Ledger ApS", msg)
        text = self.tracker()
        self.assertEqual(text.count("\r\n"), 4, "CRLF stays, no line added")
        self.assertIn(PITCH, text)
        self.assertIn(NOREF, text)
        row = self.rows()["thehub:6a01"]
        self.assertEqual((row["date"], row["status"], row["deadline"], row["fit_rating"]),
                         ("2026-11-03", "applied", "2026-11-10", "68"))
        self.assertEqual(row["notes"], "Draft | Deadline 2026-11-10 | 2026-11-03 applied: sent by the candidate (Jobs.html)")
        outcome = Path(self.root, "documents/applications/ledger_aps_data_scientist/outcome.md")
        text = outcome.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Outcome: Ledger ApS — Data Scientist"))
        self.assertIn("**Status:** in_progress", text)
        self.assertTrue(text.endswith("- 2026-11-03: Application sent (recorded on the dashboard).\n"))

    def test_only_a_draft_can_be_sent(self):
        with self.assertRaises(ta.Refused):
            ta.mark("sent", "outreach:heartwave", self.root, DAY)
        ta.mark("sent", "thehub:6a01", self.root, DAY)
        with self.assertRaises(ta.Refused):
            ta.mark("sent", "thehub:6a01", self.root, DAY)

    def test_existing_outcome_keeps_its_notes(self):
        folder = Path(self.root, "documents/applications/cornershop_bike_shop")
        folder.mkdir(parents=True)
        (folder / "outcome.md").write_text("# Outcome: Cornershop — Bike Shop\n\n**Status:** in_progress\n\n"
                                           "## Notes\n- 2026-09-09: old\n", encoding="utf-8")
        ta.mark("sent", "row:cornershop_bike_shop", self.root, DAY)
        self.assertEqual((folder / "outcome.md").read_text(encoding="utf-8").split("## Notes\n")[1],
                         "- 2026-09-09: old\n- 2026-11-03: Application sent (recorded on the dashboard).\n")


class FollowedUp(Base):
    def test_marker_note_and_the_draft_becomes_the_filed_copy(self):
        folder = Path(self.root, "documents/applications/heartwave_student_assistant_speculative")
        folder.mkdir(parents=True)
        (folder / "followup_draft.md").write_text("**To:** ada@heartwave.example\n**Subject:** Hi\n\nText\n", encoding="utf-8")
        ta.mark("followed-up", "outreach:heartwave", self.root, DAY)
        row = self.rows()["outreach:heartwave"]
        self.assertEqual((row["status"], row["date"], row["notes"]), ("applied", "2026-10-14", "Pitch | followed up 2026-11-03"))
        self.assertEqual(ta.followups(row["notes"]), (1, "2026-11-03"))
        self.assertFalse((folder / "followup_draft.md").exists())
        self.assertTrue((folder / "followup_2026-11-03.md").read_text(encoding="utf-8").startswith("**To:**"))
        self.assertIn("Follow-up sent", (folder / "outcome.md").read_text(encoding="utf-8"))

    def test_not_twice_a_day_never_a_third_time_never_before_sending(self):
        ta.mark("followed-up", "outreach:heartwave", self.root, DAY)
        with self.assertRaises(ta.Refused):
            ta.mark("followed-up", "outreach:heartwave", self.root, DAY)
        ta.mark("followed-up", "outreach:heartwave", self.root, DAY + dt.timedelta(days=14))
        with self.assertRaises(ta.Refused):
            ta.mark("followed-up", "outreach:heartwave", self.root, DAY + dt.timedelta(days=30))
        with self.assertRaises(ta.Refused):
            ta.mark("followed-up", "thehub:6a01", self.root, DAY)

    def test_unknown_action(self):
        with self.assertRaises(ta.Refused):
            ta.mark("rejected", "thehub:6a01", self.root, DAY)


class Endpoint(Base):
    def test_mark_answers_and_refuses_while_a_run_holds_the_row(self):
        code, payload = sd.mark("sent", ["thehub:6a01"], root=self.root)
        self.assertEqual((code, payload["ok"]), (200, True))
        self.assertEqual(sd.mark("sent", ["thehub:6a01"], root=self.root)[0], 409)
        self.assertEqual(sd.mark("sent", [], root=self.root)[0], 400)
        self.assertEqual(sd.mark("delete", ["thehub:6a01"], root=self.root)[0], 400)
        sd._starting["r1"] = {"kind": "followup", "keys": ["outreach:heartwave"], "label": "x", "model": "opus",
                              "started": "2026-11-03T10:00:00"}
        self.addCleanup(sd._starting.pop, "r1", None)
        code, payload = sd.mark("followed-up", ["outreach:heartwave"], root=self.root)
        self.assertEqual(code, 409)
        self.assertIn("AI run", payload["error"])

    def test_the_route_exists_and_keeps_the_origin_check(self):
        src = (REPO / "tools" / "serve_dashboard.py").read_text(encoding="utf-8")
        route = src[src.index("def do_POST"):src.index("def do_GET")]
        self.assertIn('"/__mark") or not self._local_origin()', route)


if __name__ == "__main__":
    unittest.main()
