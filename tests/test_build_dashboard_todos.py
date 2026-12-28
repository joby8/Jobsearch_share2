"""Tests for the hand-kept to-dos (todos.json) in tools/build_dashboard.py.

Derived to-dos come from the tracker; todos.json carries the ones the tracker
cannot know (write this email, attach that PDF). A missing or broken file must
never break the dashboard, `done` items disappear, and the due date sets the
priority the same way a deadline does.
"""
import datetime as dt
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("build_dashboard", REPO / "tools" / "build_dashboard.py")
bd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bd)
bd.TODAY = dt.date(2026, 10, 20)


class LoadManualTodos(unittest.TestCase):
    def test_missing_or_broken_file_gives_no_todos(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(bd.load_manual_todos(str(Path(tmp) / "nope.json")), [])
            broken = Path(tmp) / "todos.json"
            broken.write_text("{not json", encoding="utf-8")
            self.assertEqual(bd.load_manual_todos(str(broken)), [])

    def test_reads_dict_or_list_and_skips_items_without_what(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "todos.json"
            path.write_text(json.dumps({"todos": [{"what": "A"}, {"why": "no title"}, "x"]}),
                            encoding="utf-8")
            self.assertEqual([t["what"] for t in bd.load_manual_todos(str(path))], ["A"])
            path.write_text(json.dumps([{"what": "B"}]), encoding="utf-8")
            self.assertEqual([t["what"] for t in bd.load_manual_todos(str(path))], ["B"])


class ManualTodosInNextActions(unittest.TestCase):
    def test_done_items_are_hidden(self):
        todo = bd.next_actions([], [], [{"what": "A", "done": True}, {"what": "B"}])
        self.assertEqual([t["what"] for t in todo], ["B"])

    def test_manual_items_are_flagged_so_the_page_cap_skips_them(self):
        todo = bd.next_actions([], [], [{"what": "A"}])
        self.assertTrue(todo[0].get("manual"))

    def test_due_date_sets_priority_and_when(self):
        todo = bd.next_actions([], [], [
            {"what": "soon", "due": "2026-10-21"},
            {"what": "later", "due": "2026-10-23"},
            {"what": "far", "due": "2026-11-10"},
            {"what": "open"},
        ])
        by = {t["what"]: t for t in todo}
        self.assertEqual(by["soon"]["prio"], 0)
        self.assertEqual(by["soon"]["when"], "tomorrow")
        self.assertEqual(by["later"]["prio"], 1)
        self.assertEqual(by["far"]["prio"], 2)
        self.assertEqual(by["open"]["when"], "open")

    def test_unknown_track_falls_back_to_main(self):
        todo = bd.next_actions([], [], [{"what": "A", "track": "winter"},
                                        {"what": "B", "track": "summer"}])
        self.assertEqual({t["what"]: t["track"] for t in todo}, {"A": "main", "B": "summer"})


def interview(company, notes=""):
    return {"row": {"company": company, "notes": notes}, "info": {"preps": []}, "label": "Interview",
            "anchor": company.lower(), "track": "main", "group": "open", "status": "interview"}


class TimeOrder(unittest.TestCase):
    """The list must run in time order, so what is due tomorrow
    morning sits on top, and an interview moves up once its date is fixed."""

    def test_due_date_beats_priority(self):
        todo = bd.next_actions([], [], [{"what": "next week", "due": "2026-10-27"},
                                        {"what": "tomorrow", "due": "2026-10-21"},
                                        {"what": "today", "due": "2026-10-20"}])
        self.assertEqual([t["what"] for t in todo], ["today", "tomorrow", "next week"])

    def test_preparation_the_evening_before_interview_on_its_day(self):
        """Preparing belongs on the day before."""
        todo = bd.next_actions([interview("Gamma", "x | Appointment: 2026-10-21 12:15")], [],
                               [{"what": "A mail", "due": "2026-10-21"}])
        self.assertEqual([t["what"] for t in todo],
                         ["Prepare interview: Gamma", "Interview: Gamma", "A mail"])
        self.assertEqual([t["when"] for t in todo], ["today", "tomorrow 12:15", "tomorrow"])
        self.assertEqual(bd.todo_group(todo[1]), "Tomorrow")

    def test_interview_today_has_no_preparation_left(self):
        todo = bd.next_actions([interview("Gamma", "Appointment: 2026-10-20 12:15")], [], [])
        self.assertEqual([t["what"] for t in todo], ["Interview: Gamma"])

    def test_week_preview_shows_appointments_and_counts(self):
        todo = bd.next_actions([interview("Gamma", "Appointment: 2026-10-21 12:15")], [],
                               [{"what": "A", "due": "2026-10-21"}, {"what": "B", "due": "2026-10-21"}])
        html = bd.week_preview(todo)
        self.assertEqual(html.count('class="cday'), 7)
        tomorrow = html.split("Tomorrow")[1].split('<div class="cday')[0]
        self.assertIn("<b>12:15</b><span>Gamma</span>", tomorrow)
        self.assertIn('data-day="2026-10-21"', html)
        self.assertIn("2 To-dos", tomorrow)

    def test_interview_without_date_waits_behind_tomorrow(self):
        todo = bd.next_actions([interview("Deltalab")], [], [{"what": "tomorrow", "due": "2026-10-21"}])
        self.assertEqual([t["what"] for t in todo], ["tomorrow", "Prepare interview: Deltalab"])
        self.assertEqual(todo[1]["when"], "no date yet")

    def test_past_appointment_is_ignored(self):
        self.assertEqual(bd.next_appointment("Appointment: 2026-10-06 11:30 | Appointment: 2026-10-21 12:15"),
                         (dt.date(2026, 10, 21), "12:15"))
        self.assertEqual(bd.next_appointment("Appointment: 2026-10-06 11:30"), (None, None))

    def test_undated_findings_go_to_later(self):
        todo = bd.next_actions([], [], [{"what": "open"}])
        self.assertEqual(bd.todo_group(todo[0]), "Later and undated")
        self.assertFalse(bd.todo_soon(todo[0]))

    def test_manual_due_may_carry_a_time(self):
        todo = bd.next_actions([], [], [{"what": "A", "due": "2026-10-21 09:00"}])
        self.assertEqual(todo[0]["when"], "tomorrow 09:00")


if __name__ == "__main__":
    unittest.main()


class SmartUpdatePanel(unittest.TestCase):
    """The mail check card above "Next up" (pending.json, changes.jsonl)."""

    def test_missing_or_broken_pending_gives_no_proposals(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(bd.load_pending(str(Path(tmp) / "nope.json")), [])
            broken = Path(tmp) / "pending.json"
            broken.write_text("[broken", encoding="utf-8")
            self.assertEqual(bd.load_pending(str(broken)), [])

    def test_no_panel_without_anything_to_say(self):
        self.assertEqual(bd.smart_panel([], [{"what": "A"}], []), "")

    def test_banner_counts_proposals_and_open_replies(self):
        html = bd.smart_panel([{"company": "Acme"}, {"company": "BigCo"}],
                              [{"what": "r", "kind": "reply"}, {"what": "x", "kind": "reply", "done": True}],
                              [])
        self.assertIn("2 changes wait for approval", html)
        self.assertIn("Acme, BigCo", html)
        self.assertIn("1 email waits for your reply", html)

    def runs(self, tmp, runs=(), changes=(), status=None):
        root = Path(tmp)
        (root / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in runs), encoding="utf-8")
        (root / "changes.jsonl").write_text("".join(json.dumps(c) + "\n" for c in changes), encoding="utf-8")
        (root / "status.json").write_text(json.dumps(status or {}), encoding="utf-8")
        return bd.smart_runs(str(root / "runs.jsonl"), str(root / "changes.jsonl"), str(root / "status.json"))

    def test_card_shows_the_latest_run_even_without_changes(self):
        # A run without changes writes nothing to changes.jsonl; the card must still show
        # it as the latest.
        with tempfile.TemporaryDirectory() as tmp:
            runs = self.runs(tmp, changes=[{"run": "20261022-110000", "file": "todos.json", "action": "add",
                                            "what": "Old", "source": "smart-update"}],
                             status={"run": "20261022-120000", "effort": "medium", "ok": True,
                                     "started": "2026-10-22T12:00:00", "finished": "2026-10-22T12:01:18",
                                     "summary": "Mail check 2026-10-22: 30 new emails read."})
        self.assertEqual([r["run"] for r in runs], ["20261022-120000", "20261022-110000"])
        html = bd.smart_panel([], [], runs)
        self.assertIn("Thu 22 Oct, 12:00", html)
        self.assertIn("30 emails", html)
        self.assertIn("1:18 min", html)
        self.assertIn("No changes to to-dos or tracker.", html)
        self.assertNotIn("Old", html)
        self.assertIn('href="Mail-Check.html"', html)

    def test_card_lists_changes_with_before_and_after(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = self.runs(tmp, runs=[{"run": "20261023-0900", "ok": True, "summary": "x"}], changes=[
                {"run": "20261023-0900", "file": "todos.json", "action": "add", "what": "<b>New</b>",
                 "mail": "1a00000000000002", "source": "smart-update"},
                {"run": "20261023-0900", "file": "todos.json", "action": "update", "what": "Deltalab",
                 "before": {"due": "2026-10-23"}, "after": {"due": "2026-10-25"}, "source": "hand"},
                {"run": "20261023-0900", "file": "pending.json", "action": "add", "what": "Acme: appointment"}])
        html = bd.smart_panel([], [], runs)
        self.assertIn("To-dos: 1 new, 1 changed · Tracker: 1 proposal", html)
        self.assertIn("&lt;b&gt;New&lt;/b&gt;", html)
        self.assertIn("#all/1a00000000000002", html)
        self.assertIn("Due: <s>23 Oct</s> &rarr; <b>25 Oct</b>", html)
        self.assertIn("(by hand)", html)

    def test_appended_text_shows_only_what_was_added(self):
        html = bd.change_item({"file": "todos.json", "action": "update", "what": "A",
                               "before": {"why": "Long " * 30}, "after": {"why": "Long " * 30 + "Update: link is there."}},
                              True)
        self.assertIn("Why added: <b>Update: link is there.</b>", html)
        self.assertNotIn("<s>", html)

    def test_undone_and_failed_runs_say_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = self.runs(tmp, runs=[{"run": "20261023-0900", "ok": False, "summary": "Error: not logged in"}],
                             changes=[{"run": "20261023-0900", "file": "todos.json", "action": "add", "what": "A"},
                                      {"run": "20261023-0900", "file": "*", "action": "undo", "what": "u"}])
        self.assertTrue(runs[0]["undone"])
        self.assertEqual(len(runs[0]["changes"]), 1)
        html = bd.smart_panel([], [], runs)
        self.assertIn("undone", html)
        self.assertIn("Error: not logged in", html)
        page = bd.mailcheck_page(runs)
        self.assertNotIn("smart_update_log.py undo", page)

    def test_mail_report_is_escaped_grouped_and_links_only_hex_threads(self):
        report = {"mails": [
            {"date": "2026-10-22 14:12", "from": "Ana (Acme)", "subject": "<script>x</script>",
             "thread": "1a00000000000003", "decision": "todo", "note": "video link"},
            {"date": "2026-10-22", "from": "Evil", "subject": "s", "thread": "javascript:alert(1)",
             "decision": "weird"},
            {"from": "News", "subject": "a", "decision": "skip", "note": "newsletter"},
            {"from": "News2", "subject": "b", "decision": "skip", "note": "newsletter"},
            {"from": "Alert", "subject": "c", "decision": "skip", "note": "job alert"}]}
        html = bd.report_list(report)
        self.assertIn("Emails read (2 relevant &middot; 3 skipped)", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertIn("#all/1a00000000000003", html)
        self.assertNotIn("javascript:", html)
        self.assertIn("&rarr; To-do: video link", html)
        self.assertIn("&rarr; no action", html)
        self.assertIn("3 skipped &middot; newsletter 2, job alert 1", html)

    def test_mailcheck_page_opens_the_latest_and_folds_older_runs(self):
        runs = [{"run": "20261023-0900", "summary": "Mail check: a\nTo-dos: 0", "changes": [],
                 "undone": False, "report": None},
                {"run": "20261022-1758", "summary": "", "changes": [
                    {"file": "todos.json", "action": "add", "what": "X", "reason": "because",
                     "after": {"due": "2026-10-23"}}], "undone": False}]
        page = bd.mailcheck_page(runs, back="Applications.html")
        self.assertIn('href="Applications.html"', page)
        self.assertIn("<li>To-dos: 0</li>", page)
        self.assertIn('<details class="card mc mcold">', page)
        self.assertIn("because · due 23 Oct", page)
        self.assertIn("smart_update_log.py undo 20261022-1758", page)
        self.assertIn("No report stored", page)
        self.assertIn("no email list", page)

    def test_smart_update_fields_do_not_break_the_todo_list(self):
        todo = bd.next_actions([], [], [{"what": "A", "due": "2026-10-21", "source": "smart-update",
                                         "mail": "t1", "kind": "reply"}])
        self.assertEqual([t["what"] for t in todo], ["A"])
