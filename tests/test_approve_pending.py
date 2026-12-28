"""The "Accept" button: tools/approve_pending.py records a tracker proposal of the mail
check without Claude, like /gmail-sync steps 7a and 8, and "Discuss" finds the Claude
session of the run that made it.

Everything happens in a throwaway folder; a real tracker is never touched.
"""
import importlib.util
import json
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


ap = _load("approve_pending")
log = _load("smart_update_log")
sd = _load("serve_dashboard")

HEAD = "date,company,sector,role,role_type,channel,status,contact_person,fit_rating,notes,cv_file,cover_letter_file,source,deadline,track\n"
LENSWERK = ('2026-10-05,LENSWERK,Books,Catalogue Intern,Summer internship,portal,feedback,'
         'Vera Lind,64,"Good fit. | applied 2026-10-05",cv/z.tex,cover_letters/z.tex,https://x,,summer\n')
OTHER = '2026-09-09,Cornershop,Retail,Bike Shop,Student job,,drafted,,,Next: send it,,,,2026-11-01,\n'
OUTCOME = """# Outcome: LENSWERK — Catalogue Intern

**Status:** in_progress

## Interview stages reached
- [x] Phone screen (2026-10-14)
- [ ] Technical interview

## Notes
- 2026-10-05: Applied.
"""


def proposal(**kw):
    p = {"company": "LENSWERK", "role": "Catalogue Intern", "signal": "Rejection",
         "from_status": "feedback", "to_status": "rejected", "message_id": "1a00000000000001",
         "thread_id": "1a00000000000001", "subject": "LENSWERK | Your application",
         "sender": "jobs@lenswerk.example", "date": "2026-10-23", "appointment": None}
    p.update(kw)
    return p


class Approve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "gmail_sync").mkdir()
        (self.root / "job_search_tracker.csv").write_text(HEAD + LENSWERK + OTHER, encoding="utf-8")
        folder = self.root / "documents" / "applications" / "lenswerk_catalogue_intern"
        folder.mkdir(parents=True)
        (folder / "outcome.md").write_text(OUTCOME, encoding="utf-8")
        (self.root / "gmail_sync" / "state.json").write_text(
            json.dumps({"last_sync": "2026-10-21", "processed_message_ids": ["old"]}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def pending(self, *props):
        (self.root / "gmail_sync" / "pending.json").write_text(
            json.dumps({"generated": "2026-10-25T22:30:00", "proposals": list(props)}), encoding="utf-8")

    def tracker(self):
        return (self.root / "job_search_tracker.csv").read_text(encoding="utf-8")

    def outcome(self):
        return (self.root / "documents" / "applications" / "lenswerk_catalogue_intern"
                / "outcome.md").read_text(encoding="utf-8")

    def test_rejection_writes_tracker_outcome_state_and_clears_pending(self):
        keep = proposal(message_id="other123", company="Cornershop")
        self.pending(proposal(), keep)
        msg = ap.approve("1a00000000000001", str(self.root))
        self.assertIn("feedback -> rejected", msg)
        lines = self.tracker().splitlines(keepends=True)
        self.assertEqual(lines[0], HEAD)
        self.assertIn(',rejected,', lines[1])
        self.assertIn('| 2026-10-23 gmail-sync: Rejection (""LENSWERK | Your application"")"', lines[1])
        self.assertTrue(lines[1].endswith(",cv/z.tex,cover_letters/z.tex,https://x,,summer\n"))
        self.assertEqual(lines[2], OTHER, "other rows stay byte for byte the same")
        text = self.outcome()
        self.assertIn("**Status:** rejected\n\n**Date resolved:** 2026-10-23", text)
        self.assertIn("- 2026-10-05: Applied.\n- 2026-10-23 (via /gmail-sync", text)
        self.assertIn('Source: "LENSWERK | Your application" from jobs@lenswerk.example', text)
        state = json.loads((self.root / "gmail_sync" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["processed_message_ids"], ["old", "1a00000000000001"])
        self.assertEqual(state["last_sync"], "2026-10-21", "no scan, so last_sync stays")
        left = json.loads((self.root / "gmail_sync" / "pending.json").read_text(encoding="utf-8"))
        self.assertEqual(left["proposals"], [keep])

    def test_crlf_tracker_stays_crlf(self):
        path = self.root / "job_search_tracker.csv"
        path.write_bytes((HEAD + LENSWERK + OTHER).replace("\n", "\r\n").encode("utf-8"))
        self.pending(proposal())
        ap.approve("1a00000000000001", str(self.root))
        raw = path.read_bytes().decode("utf-8")
        self.assertEqual(raw.count("\r\n"), 3)
        self.assertNotIn("\n", raw.replace("\r\n", ""))
        self.assertTrue(raw.endswith(OTHER.replace("\n", "\r\n")), "other rows unchanged")

    def test_appointment_only_adds_note_and_keeps_status(self):
        self.pending(proposal(signal="Appointment confirmed", to_status="feedback", appointment="2026-11-03 10:00"))
        ap.approve("1a00000000000001", str(self.root))
        row = self.tracker().splitlines()[1]
        self.assertIn(",feedback,", row)
        self.assertIn("| Appointment: 2026-11-03 10:00", row)
        self.assertIn("**Status:** in_progress", self.outcome())
        self.assertIn("Interview time confirmed by email: 2026-11-03 10:00", self.outcome())

    def test_appointment_without_time_is_accepted(self):
        self.pending(proposal(signal="Appointment confirmed", to_status="feedback", appointment="2026-11-03"))
        ap.approve("1a00000000000001", str(self.root))
        self.assertIn("| Appointment: 2026-11-03", self.tracker().splitlines()[1])
        self.assertIn("Interview date confirmed by email: 2026-11-03", self.outcome())

    def test_old_hyphen_folder_with_frontmatter_outcome_is_updated_not_duplicated(self):
        apps = self.root / "documents" / "applications"
        old = apps / "terraco_student-assistant-mapping"
        old.mkdir()
        (old / "outcome.md").write_text(
            '---\ncompany: "Terraco (Survey)"\nrole: "Student Assistant in Mapping (MAPS)"\n'
            'status: no_response\nresult_date: "2026-10-26"\n---\n\n# Outcome — Terraco\n\n| | |\n|---|---|\n'
            '| **Status** | 🔇 No response |\n| **Result date** | 2026-10-26 |\n\n## Notes & lessons\n\n_empty_\n',
            encoding="utf-8")
        row = ('2026-09-08,Terraco,Mapping,Student Assistant Mapping,Student job,portal,no_response,,,Note,,,,,\n')
        (self.root / "job_search_tracker.csv").write_text(HEAD + LENSWERK + row, encoding="utf-8")
        self.pending(proposal(company="Terraco", role="Student Assistant Mapping", signal="Rejection",
                              from_status="no_response", to_status="rejected", date="2026-11-03"))
        ap.approve("1a00000000000001", str(self.root))
        text = (old / "outcome.md").read_text(encoding="utf-8")
        self.assertIn("status: rejected", text)
        self.assertIn('result_date: "2026-11-03"', text)
        self.assertIn("| **Status** | ❌ Rejected |", text)
        self.assertIn("| **Result date** | 2026-11-03 |", text)
        self.assertIn("Rejection received by email", text)
        self.assertFalse((apps / "terraco_student_assistant_mapping").exists(), "no duplicate folder")

    def test_malformed_appointment_is_refused(self):
        self.pending(proposal(signal="Appointment confirmed", to_status="feedback", appointment="Monday"))
        with self.assertRaises(ap.Refused):
            ap.approve("1a00000000000001", str(self.root))

    def test_drafted_row_takes_mail_date_and_gets_new_outcome(self):
        self.pending(proposal(company="Cornershop", role="Bike Shop", signal="Application ack",
                              from_status="drafted", to_status="applied", date="2026-10-20"))
        ap.approve("1a00000000000001", str(self.root))
        row = self.tracker().splitlines()[2]
        self.assertTrue(row.startswith("2026-10-20,Cornershop,"))
        self.assertIn(",applied,", row)
        self.assertTrue(row.endswith(",2026-11-01,"), "deadline stays")
        new = (self.root / "documents" / "applications" / "cornershop_bike_shop" / "outcome.md")
        self.assertTrue(new.read_text(encoding="utf-8").startswith("# Outcome: Cornershop — Bike Shop"))

    def test_refuses_without_writing(self):
        before = self.tracker()
        cases = [
            (proposal(to_status="offer", signal="Offer extended"), "chat"),
            (proposal(from_status="offer", to_status="withdrawn", signal="Withdrawn"), "chat"),
            (proposal(from_status="applied"), "by now"),
            (proposal(role="Some other role"), "0 tracker entries"),
            (proposal(date="24 Oct"), "email date"),
        ]
        for p, why in cases:
            with self.subTest(why=why):
                self.pending(p)
                with self.assertRaises(ap.Refused) as cm:
                    ap.approve("1a00000000000001", str(self.root))
                self.assertIn(why, str(cm.exception))
                self.assertEqual(self.tracker(), before)
                self.assertEqual(self.outcome(), OUTCOME)
        with self.assertRaises(ap.Refused):
            ap.approve("nosuchid", str(self.root))

    def test_withdrawn_closes_outcome(self):
        text = ap.new_outcome("Acme", "Role")
        out = ap.update_outcome(text, {"date": "2026-11-06", "from_status": "interview",
                                       "to_status": "withdrawn", "subject": "S", "sender": "x@y"})
        self.assertIn("**Status:** withdrawn", out)
        self.assertIn("**Date resolved:** 2026-11-06", out)
        self.assertIn("Application withdrawn", out)

    def test_withdrawn_from_interview_is_written_everywhere(self):
        keep = proposal(message_id="other123", company="Cornershop")
        self.pending(proposal(signal="Withdrawn (another job)", to_status="withdrawn",
                              subject="RE: Second interview", date="2026-11-06"), keep)
        msg = ap.approve("1a00000000000001", str(self.root))
        self.assertIn("feedback -> withdrawn", msg)
        lines = self.tracker().splitlines(keepends=True)
        self.assertIn(",withdrawn,", lines[1])
        self.assertIn('| 2026-11-06 gmail-sync: Withdrawn (another job) (""RE: Second interview"")"',
                      lines[1])
        self.assertEqual(lines[2], OTHER)
        text = self.outcome()
        self.assertIn("**Status:** withdrawn\n\n**Date resolved:** 2026-11-06", text)
        self.assertIn("Application withdrawn by the candidate (by email)", text)
        state = json.loads((self.root / "gmail_sync" / "state.json").read_text(encoding="utf-8"))
        self.assertIn("1a00000000000001", state["processed_message_ids"])
        left = json.loads((self.root / "gmail_sync" / "pending.json").read_text(encoding="utf-8"))
        self.assertEqual(left["proposals"], [keep])

    def test_old_table_outcome_without_status_keys_still_records_the_close(self):
        # Frontmatter without status:/result_date:, table without a "Result date" row.
        text = ('---\ncompany: "Terraco"\n---\n\n# Outcome — Terraco\n\n| | |\n|---|---|\n'
                '| **Status** | 🔇 No response |\n| **Role** | X |\n\n## Notes & lessons\n\n_empty_\n')
        out = ap.update_outcome(text, {"date": "2026-11-06", "from_status": "interview",
                                       "to_status": "withdrawn", "subject": "S", "sender": "x@y"})
        self.assertTrue(out.startswith('---\ncompany: "Terraco"\nstatus: withdrawn\nresult_date: "2026-11-06"\n---\n'))
        self.assertIn("| **Status** | ↩️ Withdrawn |\n| **Result date** | 2026-11-06 |\n| **Role** | X |", out)
        self.assertIn("_empty_", out)
        self.assertIn("Application withdrawn by the candidate", out)
        # Without a table the frontmatter carries the status.
        out = ap.update_outcome('---\ncompany: "Terraco"\n---\n\n# Outcome — Terraco\n',
                                {"date": "2026-11-06", "from_status": "applied", "to_status": "rejected",
                                 "subject": "S", "sender": "x@y"})
        self.assertIn('status: rejected\nresult_date: "2026-11-06"\n---\n', out)

    def test_outcome_without_status_line_gets_one(self):
        out = ap.update_outcome("# Outcome: Acme — Role\n\n## Notes\n- 2026-10-05: Applied.\n",
                                {"date": "2026-11-06", "from_status": "applied", "to_status": "withdrawn",
                                 "subject": "S", "sender": "x@y"})
        self.assertTrue(out.startswith("# Outcome: Acme — Role\n\n**Status:** withdrawn\n\n"
                                       "**Date resolved:** 2026-11-06\n\n## Notes\n- 2026-10-05: Applied.\n"))

    def test_offers_get_no_button(self):
        self.assertFalse(ap.is_clickable(proposal(to_status="offer")))
        self.assertTrue(ap.is_clickable(proposal()))
        self.assertTrue(ap.is_clickable(proposal(to_status="withdrawn")))
        self.assertTrue(ap.is_clickable(proposal(to_status="feedback", appointment="2026-11-03 10:00")))

    def test_withdrawn_only_from_an_open_status_before_the_offer(self):
        for st in ("drafted", "applied", "waiting", "interview", "feedback"):
            self.assertTrue(ap.is_clickable(proposal(from_status=st, to_status="withdrawn")), st)
        # Declining an offer is offer_declined, in the chat; final states stay closed.
        for st in ("offer", "hired", "rejected", "no_response", "offer_declined", "withdrawn", None):
            self.assertFalse(ap.is_clickable(proposal(from_status=st, to_status="withdrawn")), st)
        self.assertFalse(ap.is_clickable(proposal(from_status="withdrawn", to_status="withdrawn",
                                                  appointment="2026-11-03")))


class Server(unittest.TestCase):
    """POST /__approve starts approve_pending.py as its own process: fresh code on every
    click, and every answer is JSON."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "gmail_sync").mkdir()
        (self.root / "job_search_tracker.csv").write_text(HEAD + LENSWERK + OTHER, encoding="utf-8")

    def pending(self, *props):
        (self.root / "gmail_sync" / "pending.json").write_text(
            json.dumps({"proposals": list(props)}), encoding="utf-8")

    def test_written_refused_and_broken_tool(self):
        self.pending(proposal(from_status="offer", to_status="withdrawn"), proposal(message_id="good12345"))
        code, payload = sd.approve("1a00000000000001", str(self.root))
        self.assertEqual(code, 409)
        self.assertIn("offer -> withdrawn", payload["error"])
        code, payload = sd.approve("good12345", str(self.root))
        self.assertEqual((code, payload["ok"]), (200, True))
        self.assertIn(",rejected,", (self.root / "job_search_tracker.csv").read_text(encoding="utf-8"))
        broken = self.root / "broken.py"
        broken.write_text("def oops(:\n", encoding="utf-8")
        old, sd.APPROVE_SCRIPT = sd.APPROVE_SCRIPT, str(broken)
        self.addCleanup(setattr, sd, "APPROVE_SCRIPT", old)
        code, payload = sd.approve("1a00000000000001", str(self.root))
        self.assertEqual(code, 500)
        self.assertIn("SyntaxError", payload["error"])

    def test_the_server_no_longer_reloads_modules(self):
        src = (REPO / "tools" / "serve_dashboard.py").read_text(encoding="utf-8")
        self.assertNotIn("importlib.reload", src)


class Session(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        sync = self.root / "gmail_sync"
        sync.mkdir()
        sid = "0b8f8a52-3c1e-4c55-9d1e-5f6a7b8c9d0e"
        (sync / "changes.jsonl").write_text(json.dumps(
            {"run": "20261025-120000", "file": "pending.json", "action": "add",
             "after": proposal()}) + "\n", encoding="utf-8")
        (sync / "runs.jsonl").write_text(
            json.dumps({"run": "20261025-120000", "session": sid}) + "\n", encoding="utf-8")
        self.sid = sid
        self.called = self.root / "terminal.txt"
        opener = self.root / "term.sh"
        opener.write_text('#!/bin/sh\necho "$1" > "%s"\n' % self.called, encoding="utf-8")
        opener.chmod(0o755)
        os.environ["SMART_TERMINAL"] = str(opener)

    def tearDown(self):
        os.environ.pop("SMART_TERMINAL", None)
        self.tmp.cleanup()

    def test_session_for_finds_the_run_that_made_the_proposal(self):
        self.assertEqual(log.session_for("1a00000000000001", str(self.root)), self.sid)
        self.assertIsNone(log.session_for("unknown", str(self.root)))

    def test_chat_resumes_that_session(self):
        code, payload = sd.chat("1a00000000000001", str(self.root))
        self.assertEqual(code, 200)
        self.assertEqual(payload["session"], self.sid)
        self.assertTrue(self.called.read_text(encoding="utf-8").strip().endswith("--resume " + self.sid))

    def test_chat_without_session_falls_back_to_gmail_sync(self):
        code, payload = sd.chat("nosession12", str(self.root))
        self.assertEqual(code, 200)
        self.assertIsNone(payload["session"])
        self.assertTrue(payload["command"].endswith("/gmail-sync"))

    def test_bad_ids_never_reach_a_shell(self):
        for bad in ("", "x; rm -rf ~", "a" * 80, "$(id)"):
            self.assertEqual(sd.chat(bad, str(self.root))[0], 400)
            self.assertEqual(sd.approve(bad, str(self.root))[0], 400)
        self.assertFalse(self.called.exists())


if __name__ == "__main__":
    unittest.main()
