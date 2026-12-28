"""tools/smart_update_log.py: the change log of the mail check.

todos.json is gitignored, so the comparison before/after has to record what a run
changed - deterministically, not from the model's own report - and undo has to bring
back exactly the state before.
"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("smart_update_log", REPO / "tools" / "smart_update_log.py")
sul = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sul)


def todos(*items):
    return {"_info": "x", "todos": list(items)}


class DiffTodos(unittest.TestCase):
    def test_add_update_done_removed(self):
        old = todos({"what": "A", "due": "2026-10-23"},
                    {"what": "B"},
                    {"what": "C", "mail": "t1", "source": "smart-update", "due": "2026-10-24"},
                    {"what": "D"})
        new = todos({"what": "A", "due": "2026-10-23", "done": True},
                    {"what": "B"},
                    {"what": "C new", "mail": "t1", "source": "smart-update", "due": "2026-10-25"},
                    {"what": "E", "mail": "t2", "source": "smart-update", "kind": "reply"})
        by = {c["what"]: c for c in sul.diff_todos(old, new)}
        self.assertEqual(by["A"]["action"], "done")
        self.assertEqual(by["A"]["source"], "hand")
        self.assertNotIn("B", by)
        # same mail key: a changed title is an update, not add+removed
        self.assertEqual(by["C new"]["action"], "update")
        self.assertEqual(by["C new"]["before"], {"due": "2026-10-24", "what": "C"})
        self.assertEqual(by["E"]["action"], "add")
        self.assertEqual(by["D"]["action"], "removed")

    def test_missing_files_count_as_empty(self):
        self.assertEqual(sul.diff_todos(None, None), [])
        self.assertEqual([c["action"] for c in sul.diff_todos(None, todos({"what": "A"}))], ["add"])

    def test_pending_proposals_by_message_id(self):
        old = {"proposals": [{"message_id": "m1", "company": "Acme"}]}
        new = {"proposals": [{"message_id": "m1", "company": "Acme"},
                             {"message_id": "m2", "company": "BigCo", "from_status": "applied",
                              "to_status": "interview"}]}
        changes = sul.diff_pending(old, new)
        self.assertEqual([(c["action"], c["what"]) for c in changes],
                         [("add", "BigCo: applied -> interview")])


class ProposalLabel(unittest.TestCase):
    def test_appointment_only_proposal_names_the_time(self):
        changes = sul.diff_pending(None, {"proposals": [
            {"message_id": "m", "company": "Acme", "from_status": "interview",
             "to_status": "interview", "appointment": "2026-11-05 09:00"}]})
        self.assertEqual(changes[0]["what"], "Acme: appointment 2026-11-05 09:00")


class SnapshotRecordUndo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.todos = self.root / "todos.json"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_round_trip(self):
        self.write(self.todos, todos({"what": "A"}))
        sul.snapshot("r1", root=str(self.root))
        self.write(self.todos, todos({"what": "A", "done": True}, {"what": "B", "mail": "t"}))
        self.write(self.root / "gmail_sync" / "pending.json",
                   {"proposals": [{"message_id": "m", "company": "Acme"}]})
        changes = sul.record("r1", root=str(self.root))
        self.assertEqual(sorted(c["action"] for c in changes), ["add", "add", "done"])
        lines = sul.read_changes(str(self.root / "gmail_sync" / "changes.jsonl"))
        self.assertEqual({l["run"] for l in lines}, {"r1"})

        sul.undo("r1", root=str(self.root))
        self.assertEqual(json.loads(self.todos.read_text(encoding="utf-8")), todos({"what": "A"}))
        # there was no pending.json before the run - so none after undo
        self.assertFalse((self.root / "gmail_sync" / "pending.json").exists())
        lines = sul.read_changes(str(self.root / "gmail_sync" / "changes.jsonl"))
        self.assertEqual(lines[-1]["action"], "undo")

    def test_undo_restores_smart_state_so_the_mails_are_read_again(self):
        state = self.root / "gmail_sync" / "smart_state.json"
        self.write(self.todos, todos())
        self.write(state, {"last_run": "2026-10-21", "seen_message_ids": ["a"]})
        sul.snapshot("r1", root=str(self.root))
        self.write(state, {"last_run": "2026-10-22", "seen_message_ids": ["a", "b"]})
        sul.undo("r1", root=str(self.root))
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["last_run"], "2026-10-21")

    def test_keeps_only_the_newest_snapshots(self):
        self.write(self.todos, todos())
        for i in range(sul.KEEP + 3):
            sul.snapshot("r%03d" % i, root=str(self.root))
        kept = sorted(p.name for p in (self.root / "gmail_sync" / "snapshots").iterdir())
        self.assertEqual(len(kept), sul.KEEP)
        self.assertEqual(kept[0], "r003")

    def test_broken_changes_lines_are_skipped(self):
        path = self.root / "changes.jsonl"
        path.write_text('{"run":"a"}\nbroken\n{"run":"b"}\n', encoding="utf-8")
        self.assertEqual([l["run"] for l in sul.read_changes(str(path))], ["a", "b"])


class RunHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "gmail_sync" / "smart_state.json"
        self.state.parent.mkdir(parents=True)
        self.out = self.root / "out.txt"
        self.out.write_text("Mail check 2026-10-23: 3 emails.\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_finish_records_summary_changes_and_this_runs_report(self):
        self.state.write_text(json.dumps({"last_report": {"mails": [{"subject": "old"}]}}), encoding="utf-8")
        sul.snapshot("r1", root=str(self.root))
        report = {"mails": [{"subject": "new", "decision": "todo"}]}
        self.state.write_text(json.dumps({"last_report": report}), encoding="utf-8")
        (self.root / "todos.json").write_text(json.dumps(todos({"what": "A"})), encoding="utf-8")
        sul.record("r1", root=str(self.root))
        entry = sul.finish("r1", "medium", 0, str(self.out), root=str(self.root))
        self.assertEqual(entry["summary"], "Mail check 2026-10-23: 3 emails.")
        self.assertEqual(entry["changes"], 1)
        self.assertEqual(entry["report"], report)
        self.assertEqual([r["run"] for r in sul.read_runs(root=str(self.root))], ["r1"])

    def test_a_report_left_over_from_an_earlier_run_is_not_reused(self):
        self.state.write_text(json.dumps({"last_report": {"mails": [{"subject": "old"}]}}), encoding="utf-8")
        sul.snapshot("r2", root=str(self.root))
        entry = sul.finish("r2", "medium", 1, str(self.out), root=str(self.root))
        self.assertIsNone(entry["report"])
        self.assertFalse(entry["ok"])

    def test_second_finish_replaces_the_line_and_history_is_trimmed(self):
        for i in range(sul.KEEP_RUNS + 2):
            sul.finish("r%03d" % i, "medium", 0, root=str(self.root))
        sul.finish("r%03d" % (sul.KEEP_RUNS + 1), "medium", 4, root=str(self.root))
        runs = sul.read_runs(root=str(self.root))
        self.assertEqual(len(runs), sul.KEEP_RUNS)
        self.assertEqual(runs[-1]["code"], 4)
        self.assertEqual(len({r["run"] for r in runs}), sul.KEEP_RUNS)


class StatusFile(unittest.TestCase):
    def test_summary_starts_at_the_skill_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.txt"
            out.write_text("Thinking...\n```\nMail check 2026-10-22: 3 emails.\nTo-dos: 1 new.\n```\n",
                           encoding="utf-8")
            status = Path(tmp) / "status.json"
            sul.write_status("running", "r1", "medium", path=str(status))
            data = sul.write_status("done", "r1", "medium", code=0, summary_file=str(out), path=str(status))
            self.assertTrue(data["ok"])
            self.assertEqual(data["summary"], "Mail check 2026-10-22: 3 emails.\nTo-dos: 1 new.")
            self.assertIsNotNone(data["started"])

    def test_failed_run_keeps_the_last_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.txt"
            out.write_text("Error: not logged in\n", encoding="utf-8")
            data = sul.write_status("done", "r1", "medium", code=1, summary_file=str(out),
                                    path=str(Path(tmp) / "s.json"))
            self.assertFalse(data["ok"])
            self.assertEqual(data["summary"], "Error: not logged in")


if __name__ == "__main__":
    unittest.main()
