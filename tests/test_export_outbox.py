"""tools/export_outbox.py with explicit --cv/--cover paths.

A CV-only application exported with
`--cv cv/<file>.pdf`: the copy succeeded, then relative_to() raised on the
unresolved relative path and the run exited non-zero on a good export.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "tools" / "export_outbox.py"


class ExplicitPaths(unittest.TestCase):
    def run_tool(self, *args, cwd=REPO):
        return subprocess.run([sys.executable, str(TOOL), *args], cwd=cwd, capture_output=True, text=True)

    def test_relative_cv_path_without_cover_exports_cleanly(self):
        with TemporaryDirectory(dir=REPO) as tmp:
            src = Path(tmp) / "cv.pdf"
            src.write_bytes(b"%PDF-1.4 test")
            outbox = Path(tmp) / "out"
            proc = self.run_tool("--cv", os.path.relpath(src, REPO), "--company", "Acme",
                                 "--outbox", str(outbox), "--name", "Jane Doe")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual((outbox / "Jane_Doe_CV_Acme.pdf").read_bytes(), b"%PDF-1.4 test")
            self.assertFalse(any("Cover_Letter" in p.name for p in outbox.iterdir()),
                             "a CV-only export must not invent a cover letter")

    def test_path_outside_the_repo_is_reported_not_crashed(self):
        with TemporaryDirectory() as tmp:
            proc = self.run_tool("--cv", str(Path(tmp) / "missing.pdf"), "--company", "Acme",
                                 "--outbox", str(Path(tmp) / "out"))
            self.assertIn("MISSING", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()
