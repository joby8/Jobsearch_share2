"""Tests for tools/tracker_ref.py - the tracker's `ref` column.

`ref` ties a tracker row to its posting (the ad_id in seen_jobs.json) or its
outreach company. These pin what may be filled automatically and what must
wait for a human: a source URL that is a stored listing, or an outreach name
that matches, is certain; a similar company and title is only a suggestion,
because one employer runs several requisitions with near-identical titles.
They also pin that writing the column never changes anything else in the file.
"""
import csv
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "tools" / "tracker_ref.py"
sys.path.insert(0, str(REPO / "tools"))
import tracker_ref as tr  # noqa: E402

HEAD = ("date,company,sector,role,role_type,channel,status,contact_person,fit_rating,notes,"
        "cv_file,cover_letter_file,source,deadline,track")
SEEN = {
    "acme_jb": {"title": "Data Assistants for Forecasting across Business Units",
               "company": "Acme", "url": "https://jobbank.dk/job/3100001/x", "first_seen": "2026-10-01",
               "listing_id": "jobbank:3100001", "ad_id": "jobbank:3100001"},
    "acme_li": {"title": "Data Assistants for Forecasting across Business Units",
               "company": "Acme A/S", "url": "https://www.linkedin.com/jobs/view/4400000003",
               "first_seen": "2026-10-02", "listing_id": "linkedin:4400000003", "ad_id": "jobbank:3100001"},
    "beta_a": {"title": "Student Assistant - R&D", "company": "Betalab", "url": "https://www.linkedin.com/jobs/view/4400000001",
              "first_seen": "2026-09-20", "listing_id": "linkedin:4400000001", "ad_id": "linkedin:4400000001"},
}
OUTREACH = {"companies": {
    "paper-lantern-plantern": {"name": "Paper Lantern / PLantern A/S"},
    "nkb-bread-group": {"name": "National Kitchen Board - Bread Group / Team-B (Lind)"},
    "uni-deltalab": {"name": "University History Deltalab (Archives)"},
    "uni-music": {"name": "University Music: Choir Project (Sam Poe)"},
}}


def row(company, role="Student Assistant", channel="portal", source="", **extra):
    values = {"date": "2026-10-01", "company": company, "role": role, "channel": channel,
              "status": "applied", "source": source}
    values.update(extra)
    return [values.get(c, "") for c in HEAD.split(",")]


class Fixture(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.tracker, self.seen, self.outreach = d / "t.csv", d / "seen.json", d / "o.json"
        self.seen.write_text(json.dumps({"seen": SEEN}), encoding="utf-8")
        self.outreach.write_text(json.dumps(OUTREACH), encoding="utf-8")
        self.rows = [
            row("Acme", "Data Assistant Forecasting", source="https://www.linkedin.com/jobs/view/student-x-4400000003"),
            row("Paper Lantern (PLantern)", channel="speculative"),
            row("NKB Bread Group (Team-B)", channel="speculative"),
            row("University History Deltalab", channel="speculative"),
            row("Betalab", "Student Assistant, R&D Laboratories"),
            row("Cornershop"),
        ]
        self.write_csv(HEAD.split(","), self.rows)

    def write_csv(self, head, rows, eol="\r\n"):
        with open(self.tracker, "w", encoding="utf-8", newline="") as fh:
            csv.writer(fh, lineterminator=eol).writerows([head] + rows)

    def run_tool(self, *args, ok=True):
        proc = subprocess.run([sys.executable, str(TOOL), "--tracker", str(self.tracker), "--seen", str(self.seen),
                               "--outreach", str(self.outreach), *args], capture_output=True, text=True)
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc

    def refs(self):
        with open(self.tracker, encoding="utf-8", newline="") as fh:
            return [r["ref"] for r in csv.DictReader(fh)]

    def proposals(self):
        return json.loads(self.run_tool("propose", "--json").stdout)


class Propose(Fixture):
    def test_kinds(self):
        got = {p["company"]: (p["kind"], p["proposal"]) for p in self.proposals()}
        # Another portal's listing of the applied ad still names the ad, not the listing.
        self.assertEqual(got["Acme"], ("certain", "jobbank:3100001"))
        self.assertEqual(got["Paper Lantern (PLantern)"], ("certain", "outreach:paper-lantern-plantern"))
        self.assertEqual(got["University History Deltalab"], ("certain", "outreach:uni-deltalab"))
        # NKB vs "National Kitchen Board": similar, never written without a human.
        self.assertEqual(got["NKB Bread Group (Team-B)"][0], "uncertain")
        # Same company and a shared title word is a suggestion only (Betalab runs two reqs).
        self.assertEqual(got["Betalab"][0], "uncertain")
        self.assertEqual(got["Cornershop"], ("none", ""))

    def test_a_shared_weak_word_is_no_match(self):
        """The two share only "university" - two different labs."""
        sure, maybe = tr.outreach_candidates("University History Deltalab", OUTREACH["companies"])
        self.assertEqual(sure, ["uni-deltalab"])
        self.assertNotIn("uni-music", maybe)


class Fill(Fixture):
    def test_dry_run_writes_nothing(self):
        before = self.tracker.read_bytes()
        out = json.loads(self.run_tool("fill").stdout)
        self.assertEqual((out["filled"], out["written"]), (3, False))
        self.assertEqual(self.tracker.read_bytes(), before)

    def test_write_appends_the_column_and_fills_only_certain_rows(self):
        before = self.tracker.read_bytes().decode("utf-8").split("\r\n")
        self.run_tool("fill", "--write")
        after = self.tracker.read_bytes().decode("utf-8").split("\r\n")
        self.assertEqual(after[0], before[0] + ",ref")
        # Line ending and every other field are unchanged.
        for old, new in zip(before[1:], after[1:]):
            if old:
                self.assertTrue(new.startswith(old + ","), new)
        refs = self.refs()
        self.assertEqual(refs, ["jobbank:3100001", "outreach:paper-lantern-plantern", "", "outreach:uni-deltalab", "", ""])

    def test_rerun_keeps_existing_refs(self):
        self.run_tool("fill", "--write")
        self.run_tool("fill", "--write")
        kinds = [p["kind"] for p in self.proposals()]
        self.assertEqual(kinds.count("set"), 3)


class SetAndCheck(Fixture):
    def test_set_validates_and_writes_one_row(self):
        self.run_tool("set", "3", "outreach:nkb-bread-group")
        bad = self.run_tool("set", "5", "linkedin:999", ok=False)
        self.assertEqual(bad.returncode, 1)
        refs = self.refs()
        self.assertEqual(refs[2], "outreach:nkb-bread-group")
        self.assertEqual(refs[4], "")

    def test_check_reports_dangling_refs(self):
        self.write_csv(HEAD.split(",") + ["ref"], [r + [""] for r in self.rows[:1]] + [row("Gone") + ["linkedin:1"]])
        proc = self.run_tool("check", ok=False)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["dangling"][0]["company"], "Gone")

    def test_set_stores_the_ad_not_the_listing(self):
        self.run_tool("set", "1", "linkedin:4400000003")
        self.assertEqual(self.refs()[0], "jobbank:3100001")

    def test_check_reports_stale_and_shared_refs(self):
        self.write_csv(HEAD.split(",") + ["ref"], [r + ["linkedin:4400000003"] for r in self.rows[:2]])
        out = json.loads(self.run_tool("check").stdout)
        self.assertEqual(out["not_canonical"][0]["now"], "jobbank:3100001")
        self.assertEqual(out["shared"], {"linkedin:4400000003": [1, 2]})

    def test_write_is_refused_when_the_file_changed_meanwhile(self):
        before = tr.snapshot(self.tracker)
        head, rows = tr.read_tracker(self.tracker)
        with open(self.tracker, "a", encoding="utf-8", newline="") as fh:
            fh.write("2026-10-02,Parallel,,x,,,applied,,,,,,,,\r\n")
        with self.assertRaises(tr.Changed):
            tr.write_tracker(self.tracker, head, rows, expect=before)
        self.assertIn("Parallel", self.tracker.read_text(encoding="utf-8"))

    def test_id_prints_the_ad_for_any_listing_of_it(self):
        out = self.run_tool("id", "https://www.linkedin.com/jobs/view/4400000003").stdout.strip()
        self.assertEqual(out, "jobbank:3100001")
        self.assertEqual(self.run_tool("id", "https://example.com/job/1").stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
