"""Tests for the scrape widget, Scrapes.html and the AI buttons behind them.

Pins: the widget bundles one ad across portals and company spellings, sorts the
newest posting first and links every skipped ad; the buttons follow the rules
(rank only unranked ads, documents only from score 60, skip/unskip the whole ad);
tools/agent_job.py refuses what the buttons must not start; rank_state's --key
narrows /rank to exactly the chosen entries.
"""
import datetime as dt
import importlib.util
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
SPEC = importlib.util.spec_from_file_location("build_dashboard", REPO / "tools" / "build_dashboard.py")
bd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bd)
bd.TODAY = dt.date(2026, 10, 26)
import agent_job  # noqa: E402


def job(**over):
    base = {"title": "Student Assistant", "company": "Acme", "url": "https://example.com/1",
            "first_seen": "2026-10-26", "posted_date": "2026-10-20", "deadline": None,
            "fit": "high", "status": "new", "portal": "linkedin-search"}
    base.update(over)
    return base


class GroupingTest(unittest.TestCase):
    def test_same_title_and_company_word_is_one_ad(self):
        a = job(company="Moller", url="https://a/1", ad_id="jobindex:1")
        b = job(company="Karl Moller A/S", url="https://b/2", ad_id="jobbank:2")
        self.assertEqual(len(bd.scrape_groups([a, b])), 1)

    def test_same_generic_title_at_two_companies_stays_two(self):
        a = job(company="Ørsted", url="https://a/1")
        b = job(company="Airbus", url="https://b/2")
        self.assertEqual(len(bd.scrape_groups([a, b])), 2)


class WidgetTest(unittest.TestCase):
    def setUp(self):
        self.seen = {
            "old": job(company="Oldco", title="Lab Helper", url="https://o/1", posted_date="2026-10-01"),
            "new": job(company="Newco", title="Embedded", url="https://n/1", posted_date="2026-10-25"),
            "nodate": job(company="Nodate", title="Tester", url="https://d/1", posted_date=None),
            "out": job(company="Skipco", title="HR", url="https://s/1", status="skipped",
                       skip_reason="low fit: HR"),
            "earlier": job(company="Earlier", title="X", url="https://e/1", first_seen="2026-10-19"),
        }
        self.html = bd.last_scrape(self.seen, bd.open_jobs(self.seen, []))

    def test_only_the_latest_run_newest_first(self):
        self.assertNotIn("Earlier", self.html)
        i = [self.html.index(n) for n in ("Newco", "Oldco", "Nodate")]
        self.assertEqual(i, sorted(i))

    def test_skipped_ad_has_reason_link_and_unskip(self):
        part = self.html[self.html.index("Skipco"):]
        self.assertIn("low fit: HR", part)
        self.assertIn('href="https://s/1"', part)
        self.assertIn('data-act=unskip data-keys="out"', part)

    def test_rank_buttons(self):
        self.assertIn('data-act=rank data-keys="new"', self.html)
        self.assertIn("Score all good (3)", self.html)


class ActionsTest(unittest.TestCase):
    def view(self, **over):
        seen = {"k": job(**over)}
        jobs = bd.open_jobs(seen, [])
        return bd.ad_view([seen["k"]], {id(j) for j in jobs}, {id(seen["k"]): "k"})

    def test_documents_for_every_ranked_job_styled_by_fit(self):
        elite = bd.ad_actions(self.view(status="ranked", rank_score=80))
        top = bd.ad_actions(self.view(status="ranked", rank_score=76))
        weak = bd.ad_actions(self.view(status="ranked", rank_score=30))
        unranked = bd.ad_actions(self.view())
        self.assertIn("act apply elite", elite)
        self.assertIn("act apply top", top)
        self.assertIn("act apply low", weak)
        self.assertIn("Draft anyway", weak)
        self.assertNotIn("data-act=apply", unranked)
        self.assertNotIn("data-act=rank", top)

    def test_fit_detail_colours_dimensions_gates_and_maps(self):
        html = bd.fit_detail(job(status="ranked", rank_score=71, place="Springfield",
                                 rank_scores={"technical": 80, "career": 40},
                                 location_verdict="PASS", language_gate="FLAG", language_note="Danish"))
        self.assertIn("var(--s-top)", html)
        self.assertIn("var(--s-low)", html)
        self.assertIn('class="gate ok">✓ Location', html)
        self.assertIn('class="gate warn">⚠ Language', html)
        self.assertIn("google.com/maps/search/?api=1&amp;query=Acme%2C%20Springfield", html)

    def test_scrapes_page_is_a_pipeline(self):
        seen = {"a": job(), "b": job(company="Other", url="https://x/2", status="ranked", rank_score=70),
                "c": job(company="Gone", url="https://x/3", status="skipped", skip_reason="skipped by hand")}
        rows = [{"company": "Sent", "role": "R", "status": "applied", "date": "2026-10-20"},
                {"company": "Ready", "role": "R", "status": "drafted", "date": "2026-10-25"}]
        page = bd.scrapes_page(seen, bd.open_jobs(seen, []), runs=[], companies={}, rows=rows)
        stages = {st: re.search(r'<section class="card stage" data-stage=%s.*?</section>' % st, page, re.S).group(0)
                  for st in ("new", "scored", "drafted", "applied", "not")}
        self.assertIn("Acme", stages["new"])
        self.assertIn("data-act=apply", stages["scored"])
        self.assertIn("Ready", stages["drafted"])
        self.assertIn("Sent", stages["applied"])
        self.assertIn("data-act=unskip", stages["not"])
        for attr in ("data-stage=new", "data-fit=high", 'data-posted="2026-10-20"'):
            self.assertIn(attr, stages["new"])


class AgentJobTest(unittest.TestCase):
    seen = {"new": job(), "ranked": job(status="ranked", rank_score=72),
            "low": job(status="ranked", rank_score=50), "summer": job(track="summer")}

    def test_rank_uses_sonnet_and_keys(self):
        prompt, model, tools, _ = agent_job.plan("rank", ["new"], self.seen)
        self.assertEqual(model, "sonnet")
        self.assertTrue(prompt.startswith("/rank --key new --limit 0"))
        self.assertNotIn("Write", tools)

    def test_summer_rank_and_mixed_tracks(self):
        self.assertIn(" summer", agent_job.plan("rank", ["summer"], self.seen)[0].splitlines()[0])
        with self.assertRaises(agent_job.Refused):
            agent_job.plan("rank", ["new", "summer"], self.seen)

    def test_apply_needs_a_ranking_and_one_job(self):
        prompt, model, _, _ = agent_job.plan("apply", ["ranked"], self.seen)
        self.assertEqual(model, "opus")
        self.assertTrue(prompt.startswith("/apply https://example.com/1"))
        # The run may not call tracker_ref.py, so the ref comes with the prompt.
        self.assertIn("`ref` is url:example.com/1:", prompt)
        self.assertEqual(agent_job.plan("apply", ["low"], self.seen)[1], "opus")
        for keys in (["new"], ["ranked", "ranked"], ["missing"]):
            with self.assertRaises(agent_job.Refused):
                agent_job.plan("apply", keys, self.seen)

    def running(self, tmp, **meta):
        d = Path(tmp) / agent_job.RUNDIR / meta["run"]
        d.mkdir(parents=True)
        (d / "meta.json").write_text(json.dumps(dict(meta, pid=__import__("os").getpid())))

    def test_parallel_runs_but_not_on_the_same_job(self):
        with TemporaryDirectory() as tmp:
            self.running(tmp, run="r1", kind="rank", keys=["new"], label="Score: Acme")
            self.assertEqual(len(agent_job.active(tmp)), 1)
            self.assertIsNone(agent_job.conflict("rank", ["summer"], tmp))
            self.assertIsNotNone(agent_job.conflict("rank", ["new"], tmp))
            state = Path(tmp) / "seen.json"
            state.write_text(json.dumps({"seen": self.seen}))
            with self.assertRaises(agent_job.Refused):
                agent_job.run("rank", ["new"], root=tmp, state=str(state))

    def test_writers_run_in_parallel_but_scrape_waits_for_score(self):
        with TemporaryDirectory() as tmp:
            self.running(tmp, run="r1", kind="research", keys=["acme-optics-2"], label="Research: X")
            self.running(tmp, run="r2", kind="apply", keys=["ranked"], label="Draft: Acme")
            self.assertIsNone(agent_job.conflict("pitch", ["acme-optics"], tmp))
            self.running(tmp, run="r3", kind="rank", keys=["new"], label="Score: Acme")
            self.assertIsNotNone(agent_job.conflict("scrape", ["summer"], tmp))

    def test_scrape_plan(self):
        prompt, model, tools, label = agent_job.plan("scrape", ["summer"], {})
        self.assertTrue(prompt.startswith("/scrape summer"))
        self.assertEqual(label, "Scrape: Summer")
        with self.assertRaises(agent_job.Refused):
            agent_job.plan("scrape", ["winter"], {})

    def test_dead_runs_are_cleaned_up(self):
        with TemporaryDirectory() as tmp:
            d = Path(tmp) / agent_job.RUNDIR / "old"
            d.mkdir(parents=True)
            (d / "meta.json").write_text(json.dumps({"run": "old", "pid": 999999, "keys": ["new"]}))
            self.assertEqual(agent_job.active(tmp), [])
            self.assertFalse(d.exists())


class RoutineRunTest(unittest.TestCase):
    """tools/scrape_routine.sh records every run, also failures and empty ones."""

    def test_failed_run_keeps_error_line_and_shows_as_failed_scrape(self):
        rec = agent_job.routine_record(
            "2026-11-02T09:00:00", 1,
            "API Error: Can't reach the API server — check your internet or DNS (ENOTFOUND)\n",
            seen_before=10, seen_after=10, finished="2026-11-02T09:10:00")
        self.assertEqual((rec["kind"], rec["label"], rec["code"]), ("scrape", "Scrape (schedule)", 1))
        self.assertTrue(rec["run"].startswith("20261102-090000-"))
        self.assertEqual((rec["started"], rec["finished"]), ("2026-11-02T09:00:00", "2026-11-02T09:10:00"))
        self.assertIn("ENOTFOUND", rec["headline"])
        self.assertTrue(rec["headline"].startswith("Error (code 1)"))
        # Only this run: real mail checks (gmail_sync/runs.jsonl) and real button runs must
        # not count, or a newer entry would come first.
        old = (bd.agent_runs, bd.smart_runs)
        bd.agent_runs, bd.smart_runs = (lambda limit=40: [rec]), (lambda *a, **k: [])
        try:
            entry = bd.run_log({}, [])[0]
        finally:
            bd.agent_runs, bd.smart_runs = old
        self.assertEqual((entry["t"], entry["title"], entry["ts"]), ("scrape", "Scrape (schedule)", "2026-11-02T09:00:00"))
        self.assertTrue(entry["fail"])
        self.assertIn("ENOTFOUND", entry["sub"])
        self.assertFalse(entry["chat"], "no session to resume")
        self.assertNotIn("dayonly", entry, "routine entries carry a clock time")

    def test_success_counts_new_ads_and_zero_finds_still_recorded(self):
        self.assertEqual(agent_job.routine_record("2026-11-09T08:07:00", 0, "## Report", 10, 13)["headline"],
                         "3 new ads saved")
        self.assertEqual(agent_job.routine_record("2026-11-09T08:07:00", 0, "", 10, 10)["headline"],
                         "no new ads")
        self.assertEqual(agent_job.routine_record("2026-11-09T08:07:00", 0, "x", None, 10)["headline"], "finished")

    def test_appended_line_is_read_back_and_log_offset_isolates_the_run(self):
        with TemporaryDirectory() as tmp:
            log = Path(tmp) / "scrape.log"
            log.write_text("[old] previous run\n")
            offset = log.stat().st_size
            with open(log, "a") as fh:
                fh.write("API Error: boom\n")
            self.assertEqual(agent_job.read_log_from(str(log), offset), "API Error: boom\n")
            self.assertEqual(agent_job.read_log_from(str(Path(tmp) / "missing"), 0), "")
            agent_job.append_run(agent_job.routine_record("2026-11-02T09:00:00", 1, "API Error: boom"), tmp)
            runs = agent_job.recent_runs(tmp)
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["summary"], "API Error: boom")
            self.assertFalse((Path(tmp) / agent_job.STATUS).exists(), "routine does not overwrite the button status")

    def test_routine_script_records_before_rebuild_and_never_aborts_on_it(self):
        script = (REPO / "tools" / "scrape_routine.sh").read_text(encoding="utf-8")
        rec = script.index("tools/agent_job.py routine")
        self.assertLess(script.index("STATUS=$?"), rec)
        self.assertLess(rec, script.index('"$PYTHON" tools/build_dashboard.py >>"$LOG" 2>&1 \\\n  && log "Dashboard rebuilt'))
        self.assertIn('|| log "ERROR: log entry', script)
        self.assertNotIn("set -e", script)


class RankStateKeyTest(unittest.TestCase):
    def test_key_narrows_candidates(self):
        with TemporaryDirectory() as tmp:
            state = Path(tmp) / "seen.json"
            state.write_text(json.dumps({"seen": {
                "a": job(url="https://a/1"), "b": job(company="Other", url="https://b/2")}}))
            out = subprocess.run([sys.executable, str(REPO / "tools" / "rank_state.py"), "candidates",
                                  "--state", str(state), "--tracker", str(Path(tmp) / "none.csv"),
                                  "--key", "b"], capture_output=True, text=True, check=True)
            self.assertEqual([c["key"] for c in json.loads(out.stdout)["selected"]], ["b"])


class OutreachTest(unittest.TestCase):
    companies = {
        "acme-optics": {"name": "Acme Optics", "verdict": "shortlisted", "pitchability": 80, "tier": "ideal",
                        "fit": "high", "contacts": [], "location": "Aarhus"},
        "gone": {"name": "Gone", "verdict": "rejected", "reason": "too far", "pitchability": 40},
    }

    def test_rows_labels_and_buttons(self):
        html = "".join(bd.outreach_row(k, c, stage="scored") for k, c in self.companies.items())
        self.assertIn("<span class=ini>Speculative</span>", html)
        self.assertIn('data-act=research data-keys="acme-optics"', html)
        self.assertIn('class="act apply top" data-act=pitch', html)
        self.assertIn('data-act=unskip data-kind=outreach data-keys="gone"', html)
        self.assertIn("data-track=main", html)
        self.assertIn("data-src=ini", html)

    def test_plan_pitch_and_research(self):
        prompt, model, tools, label = agent_job.plan("pitch", ["acme-optics"], {}, companies=self.companies,
                                                     note="I like optics")
        self.assertEqual(model, "opus")
        self.assertIn('"I like optics"', prompt)
        self.assertTrue(prompt.startswith("/outreach Only this one company"))
        self.assertEqual(agent_job.plan("research", ["acme-optics"], {}, companies=self.companies)[1], "sonnet")
        with self.assertRaises(agent_job.Refused):
            agent_job.plan("pitch", ["gone"], {}, companies=self.companies)

    def test_skip_and_unskip_restore_the_verdict(self):
        import outreach_state
        with TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "c.json")
            Path(path).write_text(json.dumps({"companies": json.loads(json.dumps(self.companies))}))
            outreach_state.skip("acme-optics", "skipped by hand: too big", path)
            self.assertEqual(outreach_state.load(path)["companies"]["acme-optics"]["verdict"], "rejected")
            outreach_state.unskip("acme-optics", path)
            c = outreach_state.load(path)["companies"]["acme-optics"]
            self.assertEqual(c["verdict"], "shortlisted")
            self.assertNotIn("skip_date", c)


class StaleTest(unittest.TestCase):
    def test_older_than_30_days_hidden_unless_deadline_open(self):
        seen = {"fresh": job(company="Fresh", url="https://f/1", posted_date="2026-10-20"),
                "old": job(company="Oldco", url="https://o/1", posted_date="2026-09-01"),
                "oldopen": job(company="Openco", url="https://p/1", posted_date="2026-09-01",
                               deadline="2026-11-10")}
        html = bd.last_scrape(seen, bd.open_jobs(seen, []))
        widget_open = html.split("older than 30 days")[0]
        self.assertIn("Fresh", widget_open)
        self.assertIn("Openco", widget_open)
        self.assertNotIn("Oldco", widget_open)
        self.assertIn("1 open, but older than 30 days", html)
        summer = {"s": job(track="summer", posted_date="2026-09-01")}
        self.assertNotIn("older than", bd.last_scrape(summer, bd.open_jobs(summer, [])))
        self.assertIn("Score all good (2)", html)
        page = bd.scrapes_page(seen, bd.open_jobs(seen, []), runs=[], companies={})
        self.assertIn("data-stale=1", page)
        self.assertIn("⏳ 55 days old", page)


class DeadlineTest(unittest.TestCase):
    def test_plan_uses_haiku_without_effort(self):
        seen = {"a": job(track="summer"), "b": job(company="B", url="https://b/1", track="summer"), "c": job()}
        prompt, model, tools, label = agent_job.plan("deadlines", ["a", "b"], seen)
        self.assertEqual(model, "haiku")
        self.assertIn("a | Acme | Student Assistant | https://example.com/1", prompt)
        self.assertNotIn("--effort", agent_job.argv_for(prompt, model, tools, "medium", "s"))
        with self.assertRaises(agent_job.Refused):
            agent_job.plan("deadlines", ["a", "c"], seen)

    def test_write_back(self):
        with TemporaryDirectory() as tmp:
            state = Path(tmp) / "seen.json"
            state.write_text(json.dumps({"seen": {"open": job(), "closed": job(url="https://c/1"),
                                                  "none": job(url="https://n/1")}}))
            res = Path(tmp) / "r.json"
            res.write_text(json.dumps([
                {"key": "open", "status": "open", "deadline": "2027-01-15", "source": "https://acme/jobs/1"},
                {"key": "closed", "status": "closed", "deadline": None, "source": "https://c/1"},
                {"key": "none", "status": "unknown", "deadline": None}]))
            subprocess.run([sys.executable, str(REPO / "tools" / "rank_state.py"), "deadlines", "--state",
                            str(state), "--results", str(res), "--today", "2026-10-26"], check=True,
                           capture_output=True)
            seen = json.loads(state.read_text())["seen"]
            self.assertEqual(seen["open"]["deadline"], "2027-01-15")
            self.assertEqual(seen["closed"]["status"], "expired")
            self.assertEqual(seen["none"]["status"], "new")
            self.assertEqual(seen["none"]["deadline_checked"], "2026-10-26")

    def test_button_skips_recently_checked(self):
        seen = {"a": job(track="summer"), "b": job(company="B", url="https://b/1", track="summer",
                                                   deadline_checked="2026-10-20")}
        page = bd.scrapes_page(seen, bd.open_jobs(seen, []), runs=[], companies={})
        self.assertIn('data-act=deadlines data-track=summer data-keys="a"', page)
        self.assertIn("no deadline &middot; checked", page)


if __name__ == "__main__":
    unittest.main()
