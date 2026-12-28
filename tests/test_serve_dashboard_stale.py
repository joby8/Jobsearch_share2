"""tools/serve_dashboard.py rebuilds the pages on opening when they are stale.

Stale means: from yesterday (then "today"/"tomorrow" are wrong), or a source (tracker,
todos.json, finds) changed after the last build.
"""
import datetime as dt
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("serve_dashboard", REPO / "tools" / "serve_dashboard.py")
sd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sd)


class IsStale(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.page = Path(self.root) / sd.OVERVIEW_PAGE

    def tearDown(self):
        self.tmp.cleanup()

    def touch(self, path, when):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
        os.utime(path, (when, when))

    def test_missing_page_is_stale(self):
        self.assertTrue(sd.is_stale(self.root))

    def test_page_from_today_without_newer_sources_is_fresh(self):
        now = time.time()
        self.touch(Path(self.root) / "job_search_tracker.csv", now - 60)
        self.touch(self.page, now)
        self.assertFalse(sd.is_stale(self.root))

    def test_page_from_yesterday_is_stale(self):
        self.touch(self.page, time.time())
        self.assertTrue(sd.is_stale(self.root, today=dt.date.today() + dt.timedelta(days=1)))

    def test_newer_todos_make_it_stale(self):
        now = time.time()
        self.touch(self.page, now - 60)
        self.touch(Path(self.root) / "todos.json", now)
        self.assertTrue(sd.is_stale(self.root))


if __name__ == "__main__":
    unittest.main()
