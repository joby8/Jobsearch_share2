"""Tests for sync_outbox() in tools/build_dashboard.py.

Every speculative application points at the same cv/main_speculative_general.pdf.
The dashboard must link a copy named after the company instead, create it for
drafts, and never overwrite the copy of an application that was already sent.
"""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("build_dashboard", REPO / "tools" / "build_dashboard.py")
bd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bd)


class SyncOutbox(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.outbox = os.path.join(self.root, "outbox")
        os.makedirs(os.path.join(self.root, "cv"))
        os.makedirs(self.outbox)
        self.old_root, bd.ROOT = bd.ROOT, self.root
        self.old_name, bd.DEFAULT_NAME = bd.DEFAULT_NAME, "Jane Doe"
        self.write("cv/main_speculative_general.pdf", b"general v2")

    def tearDown(self):
        bd.ROOT, bd.DEFAULT_NAME = self.old_root, self.old_name
        self.tmp.cleanup()

    def write(self, rel, data):
        with open(os.path.join(self.root, rel), "wb") as fh:
            fh.write(data)

    def read(self, rel):
        with open(os.path.join(self.root, rel), "rb") as fh:
            return fh.read()

    def row(self, company, status):
        return {"company": company, "status": status, "role": "Student Assistant (speculative)",
                "cv_file": "cv/main_speculative_general.tex",
                "cover_letter_file": "documents/outreach/x/email.md"}

    def test_draft_gets_company_named_copy(self):
        res = bd.sync_outbox([self.row("Heartwave", "drafted")], self.outbox)
        self.assertEqual(res, {0: {"cv_file": "outbox/Jane_Doe_CV_Heartwave.pdf"}})
        self.assertEqual(self.read("outbox/Jane_Doe_CV_Heartwave.pdf"), b"general v2")

    def test_two_drafts_sharing_a_source_get_two_names(self):
        res = bd.sync_outbox([self.row("Heartwave", "drafted"), self.row("Gamma One", "drafted")],
                             self.outbox)
        self.assertNotEqual(res[0]["cv_file"], res[1]["cv_file"])
        self.assertTrue(res[1]["cv_file"].endswith("_CV_Gamma_One.pdf"))

    def test_stale_draft_copy_is_refreshed(self):
        self.write("outbox/Jane_Doe_CV_Heartwave.pdf", b"general v1")
        bd.sync_outbox([self.row("Heartwave", "drafted")], self.outbox)
        self.assertEqual(self.read("outbox/Jane_Doe_CV_Heartwave.pdf"), b"general v2")

    def test_sent_copy_is_linked_never_overwritten(self):
        self.write("outbox/Jane_Doe_CV_Heartwave.pdf", b"general v1")
        res = bd.sync_outbox([self.row("Heartwave", "applied")], self.outbox)
        self.assertEqual(res[0]["cv_file"], "outbox/Jane_Doe_CV_Heartwave.pdf")
        self.assertEqual(self.read("outbox/Jane_Doe_CV_Heartwave.pdf"), b"general v1")

    def test_sent_without_copy_is_not_created(self):
        res = bd.sync_outbox([self.row("Heartwave", "applied")], self.outbox)
        self.assertEqual(res, {})
        self.assertEqual(os.listdir(self.outbox), [])

    def test_shorter_hand_given_name_matches(self):
        self.write("outbox/Jane_Doe_CV_Delta_Health_Services.pdf", b"general v2")
        res = bd.sync_outbox([self.row("Delta Health Services (Labs)", "drafted")], self.outbox)
        self.assertEqual(res[0]["cv_file"], "outbox/Jane_Doe_CV_Delta_Health_Services.pdf")
        self.assertEqual(len(os.listdir(self.outbox)), 1)

    def test_one_word_prefix_is_not_another_companys_copy(self):
        # CV_Uni must not pass as the copy for "Uni Chemistry".
        self.write("outbox/Jane_Doe_CV_Uni.pdf", b"general v2")
        res = bd.sync_outbox([self.row("Uni Chemistry", "drafted")], self.outbox)
        self.assertEqual(res[0]["cv_file"], "outbox/Jane_Doe_CV_Uni_Chemistry.pdf")


if __name__ == "__main__":
    unittest.main()
