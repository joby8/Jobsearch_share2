"""Tests for the interview-prep pages in tools/build_dashboard.py.

/interview writes interview_prep_<stage>.md into the application archive. The
dashboard build renders each one as a standalone HTML page next to it and links
that page from the application card and from the "Next up" interview item,
so the prep is one click away on the day. These pin that contract.
"""
import datetime as dt
import importlib.util
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("build_dashboard", REPO / "tools" / "build_dashboard.py")
bd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bd)
bd.TODAY = dt.date(2026, 9, 27)

PACK = """# Interview Prep — Acme

**Role:** Student Assistant
**Date:** Tuesday

## 1. Likely questions

- A list item that wraps
  onto a second line.
- Second item

## 2. Questions to ask

Plain prose that is hard-wrapped
across two lines.
"""


class PrepPages(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        root = Path(self.tmp.name)
        self.folder = root / "documents" / "applications" / "acme_student_assistant"
        self.folder.mkdir(parents=True)
        (self.folder / "interview_prep_first_interview.md").write_text(PACK, encoding="utf-8")
        self._saved = (bd.ROOT, bd.APPS_DIR, bd.OUTDIR, bd.DEFAULT_OUT)
        bd.ROOT = bd.OUTDIR = str(root)
        bd.APPS_DIR = str(root / "documents" / "applications")
        bd.DEFAULT_OUT = str(root / "Applications.html")

    def tearDown(self):
        bd.ROOT, bd.APPS_DIR, bd.OUTDIR, bd.DEFAULT_OUT = self._saved
        self.tmp.cleanup()

    def row(self, status="interview"):
        return {"date": "2026-09-17", "company": "Acme", "role": "Student Assistant",
                "status": status, "cv_file": "documents/applications/acme_student_assistant/cv_draft.tex"}

    def test_scan_renders_a_standalone_page_next_to_the_markdown(self):
        folders = bd.scan_folders()
        page = self.folder / "interview_prep_first_interview.html"
        self.assertTrue(page.exists())
        self.assertEqual(folders["acme_student_assistant"]["preps"],
                         [("Interview prep (first interview)",
                           os.path.join("documents", "applications", "acme_student_assistant",
                                         "interview_prep_first_interview.html"))])
        html = page.read_text(encoding="utf-8")
        self.assertIn("<title>Interview Prep — Acme</title>", html)
        self.assertIn('href="#1-likely-questions"', html)
        self.assertIn('href="../../../Applications.html"', html)

    def test_wrapped_list_items_and_prose_are_joined(self):
        bd.scan_folders()
        html = (self.folder / "interview_prep_first_interview.html").read_text(encoding="utf-8")
        self.assertIn("<li>A list item that wraps onto a second line.</li>", html)
        self.assertIn("<p>Plain prose that is hard-wrapped across two lines.</p>", html)
        # The bold-label header block keeps one fact per line.
        self.assertIn("Student Assistant<br><strong>Date:</strong>", html)

    def test_dashboard_links_the_page_on_the_card_and_in_next_actions(self):
        out = bd.build([self.row()], bd.scan_folders(), {})
        target = "documents/applications/acme_student_assistant/interview_prep_first_interview.html"
        self.assertIn('class="doc prep" href="%s"' % target, out)
        self.assertIn('<a href="%s" target="_blank" rel="noopener">Interview: Acme' % target, out)

    def test_interview_without_a_pack_still_asks_for_prep(self):
        (self.folder / "interview_prep_first_interview.md").unlink()
        out = bd.build([self.row()], bd.scan_folders(), {})
        self.assertIn("Prepare interview: Acme", out)
        self.assertNotIn('class="doc prep"', out)


class DashboardPreviewsUnchanged(unittest.TestCase):
    def test_default_render_keeps_line_breaks_and_shifts_headings(self):
        out = bd.md_to_html("# T\n\nSource: x\nLocation: y")
        self.assertIn("<h2>T</h2>", out)
        self.assertIn("Source: x<br>Location: y", out)


class PostingLinksAreInert(unittest.TestCase):
    """job_posting.md carries the employer's text (untrusted third-party data).
    A markdown link in it may become a web, mail or relative link, never a
    javascript: or data: one in a page that can reach serve_dashboard."""

    def test_only_safe_schemes_become_links(self):
        self.assertIn('<a href="https://x.dk/j"', bd.md_inline("[a](https://x.dk/j)"))
        self.assertIn('<a href="mailto:a@b.dk"', bd.md_inline("[m](mailto:a@b.dk)"))
        self.assertIn('<a href="../job_posting.md"', bd.md_inline("[r](../job_posting.md)"))
        for bad in ("[b](javascript:alert(1))", "[c](JavaScript:x)", "[d](data:text/html,x)"):
            self.assertNotIn("<a ", bd.md_inline(bad), bad)


if __name__ == "__main__":
    unittest.main()
