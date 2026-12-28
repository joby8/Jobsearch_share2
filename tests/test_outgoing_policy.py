"""Pins the outgoing-content policy and the pointers to it.

An employer's internal reference number never goes into outgoing text; only the number
printed in the public ad does. These tests fail if that wording gets lost, or if a
workflow loses its pointer to the policy.
"""
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
POLICY = REPO / "docs" / "outgoing-content-policy.md"
SKILL = REPO / ".claude" / "skills" / "job-application-assistant"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class PolicyContent(unittest.TestCase):
    def test_policy_exists_and_bans_reference_ids(self):
        text = read(POLICY)
        self.assertIn("Internal reference numbers", text)
        self.assertIn("outgoing_traps.json", text)
        self.assertIn("### Red: never goes out", text)
        self.assertIn("## 5. Pre-send check", text)

    def test_policy_forbids_sending(self):
        self.assertIn("**Never send.**", read(POLICY))


class PointersToPolicy(unittest.TestCase):
    FILES = [
        REPO / "AGENTS.md",
        REPO / "CLAUDE.md",
        REPO / ".claude" / "commands" / "apply.md",
        REPO / ".claude" / "commands" / "outcome.md",
        REPO / ".claude" / "skills" / "outreach" / "SKILL.md",
        SKILL / "03-writing-style.md",
        SKILL / "08-application-forms.md",
        SKILL / "09-web-research.md",
    ]

    def test_every_drafting_workflow_points_at_the_policy(self):
        for path in self.FILES:
            with self.subTest(path=path.relative_to(REPO)):
                self.assertIn("outgoing-content-policy.md", read(path))


class UpstreamWordingStaysOut(unittest.TestCase):
    def test_apply_does_not_ask_for_the_reference_id(self):
        self.assertNotIn(
            "the posting's reference/job ID where one exists",
            read(REPO / ".claude" / "commands" / "apply.md"),
        )

    def test_web_research_does_not_put_the_id_in_the_letter(self):
        self.assertNotIn("which belongs in the cover letter", read(SKILL / "09-web-research.md"))


if __name__ == "__main__":
    unittest.main()
