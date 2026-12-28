"""tools/scrape_state.py: the one write path /scrape has in a headless run.

Once a dashboard-button /scrape found four postings, wrote a one-off
job_scraper/_add_<date>.py to store them and could not run it (not on the
allow list, nobody to approve). The finds were lost and would have come back as
new. These tests pin the sanctioned replacement: `add` and `gmail-mark`, and that
both headless entry points allow it while staying read-only against Gmail.
"""

import json
import re
import subprocess
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import agent_job  # noqa: E402

TOOL = REPO / "tools" / "scrape_state.py"


def run(*args):
    return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True)


class AddTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.state = self.dir / "seen_jobs.json"
        self.state.write_text(json.dumps({"seen": {
            "betalab_student-assistant-r-d": {
                "title": "Student Assistant - R&D", "company": "Betalab",
                "url": "https://www.linkedin.com/jobs/view/4400000001", "first_seen": "2026-09-14",
                "fit": "high", "status": "ranked", "rank_score": 80}}}))

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, entries, *extra):
        f = self.dir / "entries.json"
        f.write_text(json.dumps(entries))
        r = run("add", "--entries", f, "--state", self.state, "--today", "2026-11-02", *extra)
        return r, json.loads(r.stdout) if r.stdout.strip() else None

    def seen(self):
        return json.loads(self.state.read_text())["seen"]

    def test_adds_with_key_listing_id_first_seen_and_ad_id(self):
        r, out = self.add([{"title": "Warehouse Planner", "company": "Shelfco Nordic",
                            "url": "https://thehub.io/jobs/6a0000000000000000000001", "fit": "high",
                            "posted_date": "2026-10-30", "deadline": None, "portal": "thehub-search",
                            "source": "cli"}])
        self.assertEqual(r.returncode, 0, r.stderr)
        e = self.seen()["shelfco-nordic_warehouse-planner"]
        self.assertEqual((e["first_seen"], e["status"], e["listing_id"], e["ad_id"]),
                         ("2026-11-02", "new", "thehub:6a0000000000000000000001", "thehub:6a0000000000000000000001"))
        self.assertIsNone(e["deadline"])
        self.assertEqual(self.seen()["betalab_student-assistant-r-d"]["rank_score"], 80, "other entries kept")
        self.assertTrue(out["written"])

    def test_rerun_is_idempotent_also_for_another_url_spelling(self):
        entry = {"title": "Student Assistant, R&D", "company": "Paintco A/S",
                 "url": "https://jobbank.dk/job/3100008/", "fit": "medium"}
        self.add([entry])
        before = self.state.read_text()
        r, out = self.add([entry, dict(entry, url="https://jobbank.dk/job/3100008/paintco-as/student-assistant")])
        self.assertEqual(r.returncode, 0)
        self.assertEqual(out["added"], [])
        self.assertEqual(len(out["already_seen"]), 2)
        self.assertEqual(self.state.read_text(), before, "nothing rewritten")

    def test_same_title_other_requisition_gets_the_distinct_key(self):
        r, out = self.add([{"title": "Student Assistant - R&D", "company": "Betalab",
                            "url": "https://www.linkedin.com/jobs/view/4400000002", "fit": "high"}])
        self.assertEqual(r.returncode, 0)
        self.assertIn("betalab_student-assistant-r-d-4400000002", self.seen())
        self.assertEqual(self.seen()["betalab_student-assistant-r-d"]["status"], "ranked")

    def test_invalid_entries_are_reported_and_valid_ones_still_written(self):
        r, out = self.add([
            {"title": "A", "company": "X", "url": "https://jobbank.dk/job/1/", "fit": "great"},
            {"title": "B", "company": "X", "url": "https://jobbank.dk/job/2/", "fit": "low", "status": "skipped"},
            {"title": "C", "company": "X", "url": "https://jobbank.dk/job/3/", "fit": "low", "deadline": "soon"},
            {"title": "D", "company": "X", "url": "https://jobbank.dk/job/4/", "fit": "low", "status": "skipped",
             "skip_reason": "low fit: sales", "track": "summer", "pay": "paid", "rank_score": 99},
        ])
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(out["errors"]), 3)
        self.assertEqual([a["key"] for a in out["added"]], ["x_d"])
        d = self.seen()["x_d"]
        self.assertEqual((d["skip_reason"], d["track"], d["pay"]), ("low fit: sales", "summer", "paid"))
        self.assertNotIn("rank_score", d, "unknown fields are dropped, never stored")
        self.assertEqual(out["dropped_fields"][0]["fields"], ["rank_score"])

    def test_login_gated_posting_is_stored_with_its_note(self):
        url = "https://uni.jobteaser.com/da/job-offers/00000000-0000-4000-8000-000000000001-helio-student-assistant"
        r, out = self.add([
            {"title": "Student Assistant - Lab Department", "company": "Helio", "url": url, "fit": "high",
             "portal": "gmail-career-portal", "source": "gmail", "needs_login": True, "note": " University login needed "},
            {"title": "B", "company": "X", "url": "https://jobbank.dk/job/2/", "fit": "low", "needs_login": True},
            {"title": "C", "company": "X", "url": "https://jobbank.dk/job/3/", "fit": "low", "needs_login": "yes",
             "note": "n"},
            {"title": "D", "company": "X", "url": "https://jobbank.dk/job/4/", "fit": "low", "needs_login": False},
        ])
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(out["errors"]), 2, "needs_login without a note, or not a bool, is rejected")
        e = self.seen()["helio_student-assistant-lab-department"]
        self.assertEqual((e["needs_login"], e["note"], e["listing_id"]),
                         (True, "University login needed", "jobteaser:00000000-0000-4000-8000-000000000001"))
        self.assertNotIn("needs_login", self.seen()["x_d"], "false is not stored")

    def test_summer_school_kind_is_stored_and_other_kinds_rejected(self):
        r, out = self.add([
            {"title": "A", "company": "Summer Zagreb", "url": "https://www.example.org/event/details.jsp?activity=a",
             "fit": "medium", "track": "summer", "kind": "summer_school"},
            {"title": "B", "company": "X", "url": "https://jobbank.dk/job/2/", "fit": "low", "kind": "course"},
        ])
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(out["errors"]), 1)
        self.assertEqual(self.seen()["summer-zagreb_a"]["kind"], "summer_school")

    def test_dry_run_writes_nothing(self):
        before = self.state.read_text()
        r, out = self.add([{"title": "A", "company": "X", "url": "https://jobbank.dk/job/1/", "fit": "low"}],
                          "--dry-run")
        self.assertEqual(len(out["added"]), 1)
        self.assertFalse(out["written"])
        self.assertEqual(self.state.read_text(), before)

    def test_missing_state_file_is_created(self):
        self.state.unlink()
        r, out = self.add([{"title": "A", "company": "X", "url": "https://jobbank.dk/job/1/", "fit": "low"}])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("x_a", self.seen())


class CandidatesAndHistoryTest(unittest.TestCase):
    """Upstream #710 in the fork's shape: hits are filtered before any detail
    fetch, the history never enters the agent's context, and only a stored
    listing_id justifies a silent skip (company+title is not an identity)."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.state = self.dir / "seen_jobs.json"
        self.tracker = self.dir / "tracker.csv"
        self.state.write_text(json.dumps({"seen": {
            "betalab_student-assistant-r-d": {
                "title": "Student Assistant - R&D", "company": "Betalab",
                "url": "https://www.linkedin.com/jobs/view/4400000001", "status": "ranked",
                "portal": "linkedin-search"},
            "old_entry": {"title": "Engineer", "company": "Old", "url": "https://www.jobindex.dk/vis-job/h1500000"},
        }}))
        self.tracker.write_text("date,company,role\n2026-10-01,Novo Nordisk,Student Assistant\n")
        self.before = self.state.read_bytes()

    def tearDown(self):
        self.tmp.cleanup()

    def candidates(self, hits):
        f = self.dir / "hits.json"
        f.write_text(json.dumps(hits))
        r = run("candidates", "--results", f, "--state", self.state, "--tracker", self.tracker)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state.read_bytes(), self.before, "candidates must never write")
        return json.loads(r.stdout)

    def test_stored_listing_is_dropped_under_another_url_spelling(self):
        out = self.candidates([{"title": "Student Assistant - R&D", "company": "Betalab",
                                "url": "https://dk.linkedin.com/jobs/view/student-assistant-r-d-at-betalab-4400000001?utm_source=x"}])
        self.assertEqual(out["selected"], [])
        self.assertEqual(out["already_seen"][0]["key"], "betalab_student-assistant-r-d")

    def test_same_title_other_requisition_is_selected(self):
        out = self.candidates([{"title": "Student Assistant - R&D", "company": "Betalab",
                                "url": "https://www.linkedin.com/jobs/view/4400000002"}])
        self.assertEqual(len(out["selected"]), 1)
        self.assertEqual(out["selected"][0]["listing_id"], "linkedin:4400000002")

    def test_tracker_match_is_flagged_not_dropped(self):
        out = self.candidates([{"title": "Student Assistant", "company": "Novo Nordisk",
                                "url": "https://www.jobindex.dk/vis-job/h1700000"}])
        self.assertEqual(len(out["selected"]), 1)
        self.assertTrue(out["selected"][0]["tracker_match"])
        self.assertEqual(out["tracker_matches"], 1)

    def test_repeats_in_one_run_and_invalid_hits(self):
        hit = {"title": "Lab Intern", "company": "Acme", "url": "https://acme.example/jobs/1"}
        out = self.candidates([hit, dict(hit, url="https://acme.example/jobs/1?utm_medium=x"),
                               {"title": "No URL", "company": "Acme"}, "junk",
                               {"title": "T", "company": "C", "url": "ftp://x/1"}])
        self.assertEqual(len(out["selected"]), 1)
        self.assertEqual(out["repeated_in_batch"], 1)
        self.assertEqual(len(out["invalid"]), 3)

    def test_missing_state_selects_everything(self):
        self.state.unlink()
        f = self.dir / "hits.json"
        f.write_text(json.dumps([{"title": "T", "company": "C", "url": "https://c.example/1"}]))
        r = run("candidates", "--results", f, "--state", self.state, "--tracker", self.tracker)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(json.loads(r.stdout)["selected"]), 1)
        self.assertFalse(self.state.exists())

    def test_history_counts_by_portal_and_by_host_for_old_entries(self):
        r = run("history", "--portal", "linkedin-search", "--domain", "linkedin.com", "--state", self.state)
        self.assertEqual(json.loads(r.stdout)["prior_entries"], 1)
        r = run("history", "--portal", "jobindex-search", "--domain", "jobindex.dk", "--state", self.state)
        self.assertEqual(json.loads(r.stdout)["prior_entries"], 1)
        self.assertEqual(self.state.read_bytes(), self.before)


class GmailMarkTest(unittest.TestCase):
    def test_marks_once_and_creates_the_file(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp) / "gmail_state.json"
            r = run("gmail-mark", "a1", "b2", "a1", "--gmail-state", f)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(f.read_text()), {"processed_message_ids": ["a1", "b2"]})
            out = json.loads(run("gmail-mark", "b2", "c3", "--gmail-state", f).stdout)
            self.assertEqual((out["marked"], out["total"]), (1, 3))
            self.assertEqual(json.loads(f.read_text())["processed_message_ids"], ["a1", "b2", "c3"])


GMAIL_READ = {"mcp__claude_ai_Gmail__search_threads", "mcp__claude_ai_Gmail__get_thread"}


def routine_tools():
    script = (REPO / "tools" / "scrape_routine.sh").read_text(encoding="utf-8")
    block = script[script.index("--allowedTools"):script.index('>>"$LOG" 2>&1\nSTATUS=$?')]
    return set(re.findall(r'"([^"$]+)"', block))


class HeadlessPermissionsTest(unittest.TestCase):
    """Both headless entry points can persist, read Gmail and search the web - and no more."""

    def check(self, tools):
        tools = set(tools)
        self.assertIn("Bash(python3 tools/scrape_state.py:*)", tools)
        self.assertTrue(GMAIL_READ <= tools)
        self.assertTrue({"WebSearch", "WebFetch", "ToolSearch", "Edit(logs/agent/**)"} <= tools)
        gmail = {t for t in tools if "Gmail" in t}
        self.assertEqual(gmail, GMAIL_READ, "Gmail stays read-only: no draft, send, label")
        for t in tools:
            self.assertNotRegex(t, r"^Bash\(python3?(:\*| \*)?\)$|^Bash\(python3? job_scraper", "no blanket python")
            self.assertNotEqual(t, "Bash")
        self.assertNotIn("Edit(job_scraper/seen_jobs.json)", tools, "state goes through scrape_state.py")

    def test_button_run(self):
        prompt, model, tools, _ = agent_job.plan("scrape", ["main"], {})
        self.check(tools)
        for needle in ("ToolSearch", "mcp__claude_ai_Gmail__search_threads", "tools/scrape_state.py",
                       "Step 1b", "Step 1c", "Step 1d", "not even drafts", "no sampling", "needs_login"):
            self.assertIn(needle, prompt)

    def test_skill_reads_every_digest_and_keeps_login_gated_ads(self):
        skill = (REPO / ".claude" / "skills" / "job-scraper" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("no-reply@notification.prod.jobteaser.net", skill)
        self.assertIn("read **every** unprocessed one", skill)
        self.assertIn("A login wall is not a dead link", skill)
        self.assertIn("never stored as `new` from the search snippet alone", skill)

    def test_weekly_routine(self):
        self.check(routine_tools())
        script = (REPO / "tools" / "scrape_routine.sh").read_text(encoding="utf-8")
        self.assertIn("tools/agent_job.py scrape-note", script)
        call = script[script.index('"$CLAUDE" -p "$COMMAND'):script.index("STATUS=$?")]
        self.assertNotIn("--dangerously", call)
        self.assertNotIn("bypassPermissions", call)

    def test_skill_frontmatter_allows_the_writer_and_says_how(self):
        skill = (REPO / ".claude" / "skills" / "job-scraper" / "SKILL.md").read_text(encoding="utf-8")
        front = skill.split("---")[1]
        self.assertIn("Bash(python3 tools/scrape_state.py:*)", front)
        self.assertIn("ToolSearch", front)
        self.assertIn("python3 tools/scrape_state.py add --entries", skill)
        self.assertIn("python3 tools/scrape_state.py gmail-mark", skill)
        self.assertIn("## Headless runs", skill)
        self.assertIn("select:WebSearch,mcp__claude_ai_Gmail__search_threads,mcp__claude_ai_Gmail__get_thread",
                      skill)
        self.assertIn("targets: <block of the week>", skill)

    def test_target_block_rotates_weekly_and_summer_uses_its_own_list(self):
        blocks = ["Medtech", "Optics", "Energy"]
        notes = {agent_job.scrape_note(date(2026, 11, 2 + 7 * i), blocks=blocks) for i in range(3)}
        self.assertEqual(len(notes), 3)
        self.assertIn("calendar week 45", agent_job.scrape_note(date(2026, 11, 2), blocks=blocks))
        self.assertIn('"Medtech"', agent_job.scrape_note(date(2026, 11, 2), blocks=blocks))
        self.assertIn("search-queries-summer.md", agent_job.scrape_note(summer=True, blocks=blocks))
        self.assertIn("skip it", agent_job.scrape_note(blocks=[]))

    def test_target_blocks_come_from_the_headings_and_skip_placeholders(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "search-queries.md"
            path.write_text("## Target Companies (career pages)\n\n### Optics\n\n### [YOUR_SECTOR]\n\n### Energy\n\n"
                            "## Location Filter\n\n### Not a block\n", encoding="utf-8")
            self.assertEqual(agent_job.target_blocks(str(path)), ["Optics", "Energy"])
            self.assertEqual(agent_job.target_blocks(str(Path(tmp) / "missing.md")), [])
        self.assertEqual(agent_job.target_blocks(), [], "the shipped template holds placeholders only")


if __name__ == "__main__":
    unittest.main()
