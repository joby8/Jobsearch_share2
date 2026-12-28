"""tools/ad_identity.py: one job, one identity, across portals and URL spellings.

An ad listed on two boards must count as one job, or an application made through one
board leaves the other listing open on the dashboard. These pin the listing id, the ad
grouping and its two-requisitions guard, and the readers: rank_state's tracker
exclusion and the dashboard.
"""
import datetime as dt
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"


def load(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ai = load("ad_identity")
bd = load("build_dashboard")
bd.TODAY = dt.date(2026, 10, 10)


def entry(url, title="Data Assistants for Forecasting across Business Units",
          company="Acme", **over):
    base = {"title": title, "company": company, "url": url, "first_seen": "2026-10-01",
            "status": "new", "fit": "high", "portal": "linkedin-search"}
    base.update(over)
    return base


class ListingId(unittest.TestCase):
    def test_two_spellings_of_one_linkedin_listing_are_one_id(self):
        a = ai.listing_id("https://www.linkedin.com/jobs/view/4400000003")
        b = ai.listing_id("https://dk.linkedin.com/jobs/view/"
                          "data-assistants-for-forecasting-at-acme-4400000003")
        self.assertEqual(a, "linkedin:4400000003")
        self.assertEqual(a, b)

    def test_portal_ids(self):
        cases = {
            "https://jobbank.dk/job/3100001/acme-as/data-assistants-for-forecast": "jobbank:3100001",
            "https://jobbank.dk/job/3100009/": "jobbank:3100009",
            "https://www.jobindex.dk/jobannonce/h1000001": "jobindex:h1000001",
            "https://www.jobindex.dk/jobannonce/r10000001": "jobindex:r10000001",
            "https://englishjobs.dk/jobs/a000000000000001": "englishjobs:a000000000000001",
            "https://thehub.io/jobs/6a0000000000000000000002?utm_source=freehire.me":
                "thehub:6a0000000000000000000002",
        }
        for url, want in cases.items():
            self.assertEqual(ai.listing_id(url), want, url)

    def test_other_sites_drop_tracking_but_keep_identifying_parameters(self):
        self.assertEqual(
            ai.listing_id("https://careers.example.com/o/student-worker?utm_source=freehire.me"),
            ai.listing_id("https://careers.example.com/o/student-worker/"))
        a = ai.listing_id("https://candidate.hr-manager.net/ApplicationInit.aspx?ProjectId=1&utm_medium=x")
        b = ai.listing_id("https://candidate.hr-manager.net/ApplicationInit.aspx?ProjectId=2")
        self.assertIn("ProjectId=1", a)
        self.assertNotEqual(a, b)

    def test_no_url_no_id(self):
        self.assertEqual(ai.listing_id(""), "")
        self.assertEqual(ai.listing_id(None), "")


class Grouping(unittest.TestCase):
    def test_one_ad_on_several_portals_is_one_ad(self):
        seen = {
            "jb": entry("https://jobbank.dk/job/3100001/x", company="Acme A/S",
                        title="Data Assistants for Forecasting across Business "
                              "Units (Denmark - Odense)", first_seen="2026-09-28"),
            "li": entry("https://www.linkedin.com/jobs/view/4400000003"),
            "li2": entry("https://dk.linkedin.com/jobs/view/slug-4400000003"),
        }
        ads, ambiguous = ai.compute_ad_ids(seen)
        self.assertEqual(set(ads.values()), {"jobbank:3100001"})
        self.assertEqual(ambiguous, [])

    def test_two_requisitions_on_one_portal_are_never_merged(self):
        # Betalab, 2026-09-14: one title, two live reqs, two laboratories.
        title = "Student Assistant - R&D Test Laboratory"
        seen = {
            "r1": entry("https://www.linkedin.com/jobs/view/4400000001", title=title, company="Betalab"),
            "r2": entry("https://www.linkedin.com/jobs/view/4400000002", title=title, company="Betalab"),
            "jx": entry("https://www.jobindex.dk/jobannonce/h1690000", title=title, company="Betalab"),
        }
        ads, ambiguous = ai.compute_ad_ids(seen)
        self.assertEqual(len(set(ads.values())), 3)
        self.assertEqual(len(ambiguous), 1)

    def test_generic_titles_never_group(self):
        seen = {
            "a": entry("https://jobbank.dk/job/1/", title="Student Assistant", company="Hearco"),
            "b": entry("https://www.linkedin.com/jobs/view/12345678", title="Student assistant",
                       company="Hearco A/S"),
        }
        ads, _ = ai.compute_ad_ids(seen)
        self.assertNotEqual(ads["a"], ads["b"])

    def test_different_roles_at_one_company_stay_apart(self):
        seen = {
            "x": entry("https://jobbank.dk/job/1/"),
            "y": entry("https://www.linkedin.com/jobs/view/12345678",
                       title="Data Assistant supporting Budget Planning at Northwind Traders"),
        }
        ads, _ = ai.compute_ad_ids(seen)
        self.assertNotEqual(ads["x"], ads["y"])

    def test_manual_decisions_survive_a_resync(self):
        seen = {
            "a": entry("https://jobbank.dk/job/1/", title="Studentermedhjaelper til laboratorier i R&D",
                       company="Betalab"),
            "b": entry("https://www.linkedin.com/jobs/view/12345678", title="Student Assistant - R&D",
                       company="Betalab"),
        }
        for key in seen:
            seen[key]["listing_id"] = ai.listing_id(seen[key]["url"])
            seen[key]["ad_id"] = "jobbank:1"
            seen[key]["ad_id_source"] = "manual"
        ads, _ = ai.compute_ad_ids(seen)
        self.assertEqual(ads, {"a": "jobbank:1", "b": "jobbank:1"})


class Applied(unittest.TestCase):
    def test_tracker_source_covers_every_listing_of_the_ad(self):
        seen = {
            "jb": entry("https://jobbank.dk/job/3100001/acme-as/data-assistants-for-forecast"),
            "li": entry("https://www.linkedin.com/jobs/view/4400000003"),
            "other": entry("https://www.linkedin.com/jobs/view/4400000004",
                           title="Data Assistant for Vehicle Leasing at Northwind Traders"),
        }
        ads, _ = ai.compute_ad_ids(seen)
        for key, ad in ads.items():
            seen[key]["ad_id"] = ad
        # The tracker kept a truncated URL; the listing id is the same.
        rows = [{"company": "Acme", "role": "Data Assistant Forecasting",
                 "source": "https://jobbank.dk/job/3100001/acme-as/data-assistants-for-fore"}]
        covered = ai.applied_ids(seen, rows)
        self.assertTrue(ai.is_applied(seen["jb"], covered))
        self.assertTrue(ai.is_applied(seen["li"], covered))
        self.assertFalse(ai.is_applied(seen["other"], covered))

    def test_tracker_ref_covers_the_ad_when_source_is_a_careers_page(self):
        """The application went through the company's own site, so `source`
        matches no stored listing. `ref` names the ad; an outreach ref names none."""
        seen = {
            "jb": entry("https://jobbank.dk/job/3100001/x"),
            "li": entry("https://www.linkedin.com/jobs/view/4400000003"),
        }
        ads, _ = ai.compute_ad_ids(seen)
        for key, ad in ads.items():
            seen[key]["ad_id"] = ad
        careers = {"company": "Acme", "source": "https://careers.acme.example/job/123"}
        self.assertFalse(ai.is_applied(seen["li"], ai.applied_ids(seen, [careers])))
        covered = ai.applied_ids(seen, [dict(careers, ref=seen["jb"]["ad_id"])])
        self.assertTrue(ai.is_applied(seen["jb"], covered))
        self.assertTrue(ai.is_applied(seen["li"], covered))
        self.assertEqual(ai.applied_ids(seen, [dict(careers, ref="outreach:acme")]),
                         {"url:careers.acme.example/job/123"})
        # A ref stored as one listing (or before a regrouping) still covers the ad.
        covered = ai.applied_ids(seen, [dict(careers, ref="linkedin:4400000003")])
        self.assertTrue(ai.is_applied(seen["jb"], covered))


class Dashboard(unittest.TestCase):
    def test_applied_ad_skipped_entries_and_duplicate_listings_are_hidden(self):
        seen = {
            "jb": entry("https://jobbank.dk/job/3100001/x", status="ranked", rank_score=63),
            "li": entry("https://www.linkedin.com/jobs/view/4400000003", status="ranked", rank_score=63),
            "mech_li": entry("https://www.linkedin.com/jobs/view/4400000004", company="Acme A/S",
                             title="Data Assistant for Vehicle Leasing at Northwind Traders",
                             status="new", fit="medium"),
            "mech_jb": entry("https://jobbank.dk/job/3100002/x", company="Acme",
                             title="Data Assistant for Vehicle Leasing at Northwind Traders",
                             status="ranked", rank_score=50),
            "far": entry("https://jobs.example.com/job/Kolding-Student-worker/1300000009/",
                         company="Driveco", title="Student worker Test Bench Engineer",
                         status="skipped", fit="medium"),
        }
        ads, _ = ai.compute_ad_ids(seen)
        for key, ad in ads.items():
            seen[key]["ad_id"] = ad
        rows = [{"company": "Acme", "role": "Data Assistant Forecasting",
                 "source": "https://jobbank.dk/job/3100001/"}]
        shown = [j["url"] for j in bd.open_jobs(seen, rows)]
        # Applied ad: neither listing. Skipped: hidden. Mechanical: one row, the ranked one.
        self.assertEqual(shown, ["https://jobbank.dk/job/3100002/x"])


class RankState(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.state = self.dir / "seen_jobs.json"
        self.tracker = self.dir / "tracker.csv"
        self.tracker.write_text(
            "date,company,sector,role,role_type,channel,status,contact_person,fit_rating,notes,"
            "cv_file,cover_letter_file,source,deadline,track\n"
            "2026-10-01,Acme,,Data Assistant Forecasting,,portal,applied,,63,,,,"
            "https://jobbank.dk/job/3100001/,,\n", encoding="utf-8")

    def write(self, seen):
        ads, _ = ai.compute_ad_ids(seen)
        for key, ad in ads.items():
            seen[key]["ad_id"] = ad
        self.state.write_text(json.dumps({"seen": seen}), encoding="utf-8")

    def run_tool(self, *args):
        proc = subprocess.run([sys.executable, str(TOOLS / "rank_state.py"), *args,
                               "--state", str(self.state), "--today", "2026-10-10"],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_candidates_skip_applied_ads_and_listings_of_ranked_ads(self):
        mech = "Data Assistant for Vehicle Leasing at Northwind Traders"
        self.write({
            "jb": entry("https://jobbank.dk/job/3100001/x", status="ranked", rank_score=63),
            "li": entry("https://www.linkedin.com/jobs/view/4400000003"),
            "mech_jb": entry("https://jobbank.dk/job/3100002/x", title=mech, status="ranked", rank_score=50),
            "mech_li": entry("https://www.linkedin.com/jobs/view/4400000004", title=mech),
            "fresh": entry("https://www.jobindex.dk/jobannonce/h1000001",
                           title="Assistants for Library Data", company="Uni Physics"),
        })
        out = self.run_tool("candidates", "--tracker", str(self.tracker))
        self.assertEqual([r["key"] for r in out["selected"]], ["fresh"])
        self.assertEqual(out["excluded_by_tracker"], 1)
        self.assertEqual(out["duplicate_listings"], 1)

    def test_skip_retires_the_whole_ad_with_a_reason_and_unskip_restores_it(self):
        self.write({
            "jb": entry("https://jobbank.dk/job/3100001/x", status="ranked", rank_score=63),
            "li": entry("https://www.linkedin.com/jobs/view/4400000003"),
        })
        self.run_tool("skip", "https://www.linkedin.com/jobs/view/4400000003",
                      "--reason", "user: decided against")
        seen = json.loads(self.state.read_text())["seen"]
        self.assertEqual({e["status"] for e in seen.values()}, {"skipped"})
        self.assertEqual({e["skip_reason"] for e in seen.values()}, {"user: decided against"})
        self.run_tool("unskip", "jobbank:3100001")
        seen = json.loads(self.state.read_text())["seen"]
        self.assertEqual(seen["jb"]["status"], "ranked")
        self.assertEqual(seen["li"]["status"], "new")
        self.assertNotIn("skip_reason", seen["li"])


if __name__ == "__main__":
    unittest.main()
