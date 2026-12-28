"""The AI buttons on an application: tools/agent_job.py followup, interview and outcome.

Pinned: exactly one tracker row, which statuses may do what, which model, and that the
permissions stay narrow (only the archive is written; only "Record" changes the tracker,
and only through Edit).
"""
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import agent_job  # noqa: E402


def row(**over):
    base = {"date": "2026-10-12", "company": "Heartwave", "role": "Student Assistant (speculative)",
            "channel": "speculative", "status": "applied", "contact_person": "Ada (ada@heartwave.example)",
            "notes": "Pitch", "cv_file": "cv/main_speculative_general.tex",
            "cover_letter_file": "documents/outreach/heartwave/email.md", "source": "", "ref": "outreach:heartwave"}
    base.update(over)
    return base


def plan(kind, rows, key="outreach:heartwave", note=""):
    return agent_job.plan(kind, [key], {}, rows=rows, note=note)


class TrackerKinds(unittest.TestCase):
    def test_followup_writes_a_file_with_opus_and_never_the_tracker(self):
        prompt, model, tools, label = plan("followup", [row()])
        self.assertEqual((model, label), ("opus", "Follow-up: Heartwave"))
        self.assertTrue(prompt.startswith("/outcome followup Heartwave\n"))
        self.assertIn("heartwave_student_assistant_speculative/followup_draft.md", prompt)
        self.assertIn("documents/outreach/heartwave/email.md", prompt, "a pitch's sent material is its email.md")
        self.assertIn("Skip the Logging part", prompt)
        self.assertIn(agent_job.HEADLESS, prompt)
        self.assertNotIn("Edit(job_search_tracker.csv)", tools)

    def test_followup_rules(self):
        for bad in (row(status="drafted"), row(status="rejected"), row(contact_person=""),
                    row(notes="followed up 2026-10-20 | followed up 2026-10-30")):
            with self.subTest(bad=bad):
                with self.assertRaises(agent_job.Refused):
                    plan("followup", [bad])
        self.assertEqual(plan("followup", [row(status="feedback", notes="followed up 2026-10-20")])[1], "opus")

    def test_interview_prep_with_opus_into_the_archive(self):
        prompt, model, tools, label = plan("interview", [row(status="interview", notes="Appointment: 2026-11-05 14:00")])
        self.assertEqual((model, label), ("opus", "Prep: Heartwave"))
        self.assertTrue(prompt.startswith("/interview Heartwave\n"))
        self.assertIn("interview_prep_<stage>.md", prompt)
        self.assertIn("Step 4 (mock interview) and Step 5 are dropped", prompt)
        with self.assertRaises(agent_job.Refused):
            plan("interview", [row(status="drafted")])

    def test_outcome_needs_own_sentence_and_edits_the_tracker_in_place(self):
        with self.assertRaises(agent_job.Refused):
            plan("outcome", [row()], note="   ")
        prompt, model, tools, label = plan("outcome", [row()], note='Rejected by email on 2 Nov, "sadly"')
        self.assertEqual((model, label), ("sonnet", "Record: Heartwave"))
        self.assertIn("Rejected by email on 2 Nov, 'sadly'", prompt)
        self.assertIn(agent_job.PARALLEL_NOTE, prompt)
        self.assertIn("Edit(job_search_tracker.csv)", tools)

    def test_exactly_one_open_row(self):
        with self.assertRaises(agent_job.Refused):
            plan("outcome", [row(), row()], note="x")
        with self.assertRaises(agent_job.Refused):
            plan("outcome", [row()], key="outreach:other", note="x")
        with self.assertRaises(agent_job.Refused):
            agent_job.plan("outcome", ["outreach:heartwave", "x"], {}, rows=[row()], note="x")
        with self.assertRaises(agent_job.Refused):
            plan("outcome", [row(status="no_response")], note="x")
        # Without a ref the row is named after company and role (tracker_actions.row_key).
        self.assertEqual(plan("outcome", [row(ref="")], key="row:heartwave_student_assistant_speculative",
                              note="x")[3], "Record: Heartwave")

    def test_rights_stay_narrow(self):
        for kind, tools in (("followup", agent_job.FOLLOWUP_TOOLS), ("interview", agent_job.INTERVIEW_TOOLS),
                            ("outcome", agent_job.OUTCOME_TOOLS)):
            with self.subTest(kind=kind):
                self.assertNotIn("Write", tools)
                self.assertNotIn("Edit", tools)
                self.assertFalse([t for t in tools if t.startswith("mcp__")], "no Gmail, no drafts there")
                writes = [t for t in tools if t.startswith(("Write(", "Edit("))]
                self.assertTrue(all(t.split("(")[1].startswith(("documents/applications/", "company_research/",
                                                                "job_search_tracker.csv")) for t in writes), writes)

    def test_fetching_runs_retry_through_fetch_page_not_curl(self):
        """Upstream moved the 403 retry from curl to tools/fetch_page.py (GET only,
        robots.txt enforced) and gates every fetched posting with posting_guard.py.
        A headless run that still had only curl would fail both steps unattended."""
        for name in ("DEADLINE_TOOLS", "SCRAPE_TOOLS", "RANK_TOOLS", "APPLY_TOOLS", "OUTREACH_TOOLS",
                     "INTERVIEW_TOOLS", "OUTCOME_TOOLS"):
            tools = getattr(agent_job, name)
            with self.subTest(name=name):
                self.assertIn("Bash(python3 tools/fetch_page.py:*)", tools)
                self.assertIn("Bash(python3 tools/posting_guard.py:*)", tools)
                self.assertFalse([t for t in tools if t.startswith("Bash(curl")], tools)
        self.assertIn("Bash(bun run .agents/skills/*)", agent_job.RANK_TOOLS, "portal CLI detail comes first")

    def test_cli_knows_the_kinds(self):
        src = (REPO / "tools" / "agent_job.py").read_text(encoding="utf-8")
        self.assertIn("OUTREACH_KINDS + TRACKER_KINDS", src)


if __name__ == "__main__":
    unittest.main()
