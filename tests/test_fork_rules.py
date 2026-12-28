"""Pins two rules of /apply: the letter follows the language rule and the active template."""
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
APPLY = REPO / ".claude" / "commands" / "apply.md"


class LetterRules(unittest.TestCase):
    def test_letter_language_follows_the_posting_and_the_languages_table(self):
        text = APPLY.read_text(encoding="utf-8")
        self.assertIn("**Match the language of the job posting** when it is one you work in", text)

    def test_apply_does_not_hardcode_cover_cls(self):
        self.assertNotIn("- Use the `cover.cls` template\n", APPLY.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
