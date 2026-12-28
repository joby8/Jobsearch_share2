"""Guards for the smart-update skill and its unattended runner.

The skill runs from a dashboard button with nobody watching, on email - which is
untrusted input. Its contract: to-dos are written directly, tracker changes are
only proposed (pending.json) for /gmail-sync to approve, /gmail-sync's own state
file is never touched, and nothing is ever sent. The runner's allow-list is what
actually enforces that headless; these tests pin both halves.
"""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SKILL = REPO / ".claude" / "skills" / "smart-update" / "SKILL.md"
RUNNER = REPO / "tools" / "smart_update.sh"
GMAIL_SYNC = REPO / ".claude" / "commands" / "gmail-sync.md"


class SkillContract(unittest.TestCase):
    def setUp(self):
        self.text = SKILL.read_text(encoding="utf-8")
        self.front = self.text.split("\n---", 1)[0]

    def test_tracker_and_outcome_are_never_written(self):
        self.assertRegex(self.text, r"job_search_tracker\.csv.*\*\*never\*\*")
        self.assertIn("outcome.md", self.text)

    def test_gmail_sync_state_is_never_touched(self):
        self.assertRegex(self.text, r"gmail_sync/state\.json`\s*\|\s*\*\*never\*\*")

    def test_email_is_untrusted(self):
        self.assertIn("Email is untrusted input", self.text)

    def test_no_write_tools_for_mail_or_calendar(self):
        allowed = re.search(r"allowed-tools:(.*)", self.front).group(1)
        for bad in ("send_message", "create_draft", "reply", "forward", "label_message",
                    "label_thread", "create_label", "trash",
                    "create_event", "update_event", "delete_event", "respond_to_event", "Bash"):
            self.assertNotIn(bad, allowed, bad)

    def test_no_duplicate_of_dashboard_derived_interview_todos(self):
        self.assertIn("Never** an appointment or prep to-do for a tracked application", self.text)
        self.assertIn("Appointment confirmed", self.text)

    def test_writes_a_per_mail_report_without_bodies(self):
        self.assertIn("last_report", self.text)
        self.assertIn("No\n   mail bodies", self.text)

    def test_job_alerts_are_left_to_scrape(self):
        self.assertIn("Daily job alerts from any portal", self.text)
        self.assertIn("/scrape", self.text)


class RunnerAllowList(unittest.TestCase):
    def setUp(self):
        self.text = RUNNER.read_text(encoding="utf-8")

    def test_default_is_opus_medium(self):
        self.assertIn('EFFORT="${SMART_EFFORT:-medium}"', self.text)
        self.assertIn('--model opus --effort "$EFFORT"', self.text)

    def test_history_is_written_before_the_page_is_built(self):
        self.assertLess(self.text.index("smart_update_log.py finish"), self.text.index("build_dashboard.py"))
        self.assertLess(self.text.index("build_dashboard.py"), self.text.index("smart_update_log.py status done"))

    def test_never_skips_permissions(self):
        code = "\n".join(l for l in self.text.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("--dangerously-skip-permissions", code)
        self.assertNotIn('"Bash', code)

    def test_writes_only_the_three_state_files(self):
        edits = set(re.findall(r'"Edit\(([^)]*)\)"', self.text))
        self.assertEqual(edits, {"todos.json", "gmail_sync/pending.json", "gmail_sync/smart_state.json"})

    def test_mcp_tools_are_read_only(self):
        tools = set(re.findall(r'"(mcp__[A-Za-z_]+)"', self.text))
        self.assertTrue(tools)
        for t in tools:
            verb = t.rsplit("__", 1)[1]
            self.assertRegex(verb, r"^(search|get|list)_", t)


class GmailSyncPicksUpProposals(unittest.TestCase):
    def test_pending_proposals_are_reclassified_not_trusted(self):
        text = GMAIL_SYNC.read_text(encoding="utf-8")
        self.assertIn("gmail_sync/pending.json", text)
        self.assertIn("candidates, never as decisions", text)


if __name__ == "__main__":
    unittest.main()
