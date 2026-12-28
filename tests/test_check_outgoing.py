"""tools/check_outgoing.py: the automated half of docs/outgoing-content-policy.md.

The core case: a reference number printed in the
public job ad may go out (Acme "req. 1234567"), one that only exists in the
recruiting process (LENSWERK "REQ_1234567" from the portal) never does.
"""
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools import check_outgoing
from tools.check_outgoing import check, main


class CheckOutgoingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.posting = self.dir / "job_posting.md"
        self.posting.write_text(
            "Source: https://www.linkedin.com/jobs/view/4400000009 (reference ID 1234567)\n"
            "## Title\nData Scientist\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def errors(self, path, posting=None):
        return [f for f in check(path, posting) if f.level == "ERROR"]

    def test_public_reference_number_is_allowed(self):
        path = self.write("cover.tex", "Acme \\textperiodcentered\\ Data Scientist (req. 1234567)\n")
        self.assertEqual(self.errors(path, self.posting), [])

    def test_internal_reference_number_fails(self):
        path = self.write("mail.md", "**Subject:** Catalogue Intern (REQ_1234567)\n")
        found = self.errors(path, self.posting)
        self.assertEqual([f.category for f in found], ["reference-id"])

    def test_aggregator_number_in_posting_url_is_not_public(self):
        path = self.write("mail.md", "Re: listing 4400000009\n")
        self.assertEqual(len(self.errors(path, self.posting)), 1)

    def test_without_posting_any_reference_number_fails(self):
        path = self.write("email.md", "Regarding position 200000001-0001\n")
        self.assertTrue(self.errors(path, None))

    def test_phone_numbers_postcodes_and_years_pass(self):
        path = self.write(
            "cv.tex",
            "+45 12 34 56 78 \\quad Main Street 1, 1000 City \\quad +49 30 1234-567\n"
            "Exchange semester 2010 - 2011\n",
        )
        self.assertEqual(self.errors(path), [])

    def test_tex_comments_are_not_outgoing(self):
        path = self.write("cover.tex", "%% Target: LENSWERK, REQ_1234567\nDear Ms Lind,\n")
        self.assertEqual(self.errors(path), [])

    def test_outreach_presend_checklist_is_not_outgoing(self):
        path = self.write(
            "email.md",
            "Dear Ms X,\n\n---\n\n**Pre-send checklist:** tracker row flipped with /outcome\n\n## LinkedIn note\n\nHi\n",
        )
        self.assertEqual(self.errors(path), [])

    def test_internal_vocabulary_fails(self):
        path = self.write("mail.md", "My fit score for this role is 82.\nSee documents/applications.\n")
        self.assertEqual(len(self.errors(path)), 2)

    def test_known_traps_fail(self):
        """Your own traps come from outgoing_traps.json; the em-dash is a built-in rule."""
        traps = self.write("traps.json", '[{"pattern": "dozens of", "message": "about 12"}]')
        old, check_outgoing.TRAPS = check_outgoing.TRAPS, traps
        self.addCleanup(setattr, check_outgoing, "TRAPS", old)
        for text in ("Dozens of samples", "simulation — and design"):
            with self.subTest(text=text):
                self.assertTrue(self.errors(self.write("t.md", text + "\n")))
        self.assertEqual(self.errors(self.write("t.md", "about 12 samples\n")), [])

    def test_missing_traps_are_fine_and_broken_ones_are_reported(self):
        self.assertEqual(check_outgoing.load_traps(self.dir / "none.json"), [])
        with self.assertRaises(SystemExit):
            check_outgoing.load_traps(self.write("bad.json", '[{"pattern": "("}]'))

    def test_latex_em_dash_fails_but_en_dash_passes(self):
        self.assertTrue(self.errors(self.write("a.tex", "French --- native\n")))
        self.assertEqual(self.errors(self.write("b.tex", "2010--2014\n")), [])

    def test_salary_is_a_warning_not_an_error(self):
        findings = check(self.write("t.md", "My salary expectation is open.\n"), None)
        self.assertEqual([f.level for f in findings], ["WARN"])

    def tells(self, path):
        return [f for f in check(path, None) if f.category == "ai-tell"]

    def test_email_tells_are_warned(self):
        """Lines a recipient recognises as written by AI."""
        path = self.write("email.md", "This is an unsolicited approach. If that is of no use to you, "
                          "you can stop reading here.\nWhat I could bring:\n- Automation in Python: a pipeline\n"
                          "I would be the layer between people, process and data.\n"
                          "Would a 20-minute call be worth your time?\nI build my own tooling with Claude Code.\n")
        self.assertEqual(len(self.tells(path)), 7)
        self.assertEqual(self.errors(path), [], "style tells warn, they never block like the policy errors")

    def test_plain_email_has_no_tells(self):
        path = self.write("email.txt", "Hi Jane,\n\nI'm Jane, a test engineer from Aarhus. "
                          "Could your team use some help?\n\nBest, Jane\n")
        self.assertEqual(self.tells(path), [])

    def test_bullets_and_tool_names_are_fine_in_a_cv(self):
        path = self.write("main_x.tex", "\\item Built evaluation tooling with Claude Code\n")
        self.assertEqual(self.tells(path), [])

    def test_placeholder_fails(self):
        for text in ("[Me: one sentence in your own words]\n", "Dear [Name],\n", "TODO: hook\n", "Hi {{first_name}},\n"):
            path = self.write("email.md", text)
            self.assertEqual([f.category for f in self.errors(path)], ["placeholder"], text)

    def test_exit_code(self):
        good = self.write("good.md", "Dear Ms X,\n")
        bad = self.write("bad.md", "Ref REQ_1234567\n")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main([str(good)]), 0)
            self.assertEqual(main([str(good), str(bad)]), 1)


if __name__ == "__main__":
    unittest.main()
