"""Tests for how tools/build_dashboard.py labels and orders scraped jobs.

The /scrape quick check (fit high/medium/low) looks at a title and a snippet;
/rank reads the whole posting and scores it. The dashboard used to show the
quick check only, so a posting /rank had scored 41 still read "Strong fit"
(two found jobs, 2026-10-01). These pin that the ranking wins wherever it
exists, that vetoes win over the score, and that unranked jobs say so.
"""
import datetime as dt
import importlib.util
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("build_dashboard", REPO / "tools" / "build_dashboard.py")
bd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bd)
bd.TODAY = dt.date(2026, 10, 1)


def job(**over):
    base = {"title": "Student Assistant", "company": "Bigco", "url": "https://example.com/j",
            "first_seen": "2026-09-25", "posted_date": "2026-09-20", "deadline": None,
            "fit": "high", "status": "new", "portal": "linkedin-search"}
    base.update(over)
    return base


class JobFit(unittest.TestCase):
    def test_ranking_overrides_quick_check(self):
        bucket, label, score = bd.job_fit(job(fit="high", status="ranked", rank_score=41))
        self.assertEqual((bucket, score), ("low", 41))
        self.assertIn("Weak fit", label)

    def test_bands_follow_the_framework(self):
        cases = {82: ("high", "Strong fit"), 68: ("high", "Good fit"), 47: ("medium", "Moderate fit"),
                 30: ("low", "Weak fit"), 12: ("low", "No fit")}
        for score, (bucket, word) in cases.items():
            b, label, _ = bd.job_fit(job(fit="low", status="ranked", rank_score=score))
            self.assertEqual(b, bucket, score)
            self.assertIn(word, label)
            self.assertIn(str(score), label)

    def test_veto_beats_a_high_score(self):
        for veto in ({"location_verdict": "FAIL"}, {"language_gate": "FAIL"}, {"location": "FAIL"}):
            bucket, label, _ = bd.job_fit(job(status="ranked", rank_score=80, **veto))
            self.assertEqual(bucket, "low", veto)
            self.assertIn("Ruled out", label)

    def test_flag_is_not_a_veto(self):
        bucket, _, _ = bd.job_fit(job(status="ranked", rank_score=70, language_gate="FLAG"))
        self.assertEqual(bucket, "high")

    def test_unranked_job_says_quick_check(self):
        bucket, label, score = bd.job_fit(job(fit="medium"))
        self.assertEqual((bucket, score), ("medium", None))
        self.assertTrue(label.startswith("Quick check"))

    def test_broken_score_counts_as_unranked(self):
        for bad in ("n/a", None, "", 140, -3):
            self.assertIsNone(bd.job_fit(job(rank_score=bad))[2], bad)


class OpenJobs(unittest.TestCase):
    def test_ranked_weak_job_disappears_and_order_follows_score(self):
        seen = {
            "weak": job(url="u1", title="A", status="ranked", rank_score=41),
            "good": job(url="u2", title="B", status="ranked", rank_score=71, fit="low"),
            "strong": job(url="u3", title="C", status="ranked", rank_score=82, fit="medium"),
            "quick": job(url="u4", title="D", fit="high"),
            "unranked_low": job(url="u5", title="E", fit="low"),
        }
        titles = [j["title"] for j in bd.open_jobs(seen, [])]
        self.assertNotIn("A", titles)
        # ranked strong, ranked good, then the unranked quick-check "high", then the unranked low
        self.assertEqual(titles, ["C", "B", "D", "E"])

    def test_unreachable_waits_for_the_next_rank_like_new(self):
        """/rank marks a posting it could not fetch `unreachable` and retries it
        (upstream #564). Until then it is unranked, not decided: a low quick
        check must not drop it, nor may the pipeline read it as applied."""
        seen = {"retry": job(url="u1", title="Retry", fit="low", status="unreachable",
                             fetch_attempts=1, last_fetch_error="403 after curl retry")}
        self.assertEqual([j["title"] for j in bd.open_jobs(seen, [])], ["Retry"])

    def test_ranked_weak_summer_school_stays(self):
        seen = {"school": job(url="u1", title="BEST Course", status="ranked", rank_score=19,
                              track="summer", kind="summer_school")}
        self.assertEqual([j["title"] for j in bd.open_jobs(seen, [])], ["BEST Course"])

    def test_actions_distinguish_ranked_from_quick_check(self):
        jobs = [job(url="u1", title="Ranked", company="Rco", status="ranked", rank_score=70),
                job(url="u2", title="Quick", company="Qco", fit="high")]
        todo = {t["what"]: t for t in bd.next_actions([], jobs)}
        self.assertIn("Apply: Rco — Ranked", todo)
        self.assertIn("Check: Qco — Quick", todo)
        self.assertIn("not ranked yet", todo["Check: Qco — Quick"]["why"])


class AlreadyApplied(unittest.TestCase):
    """A tracker row hides its own posting under any portal's wording, never a sibling role.

    The Acme "Data Assistant Forecasting" row carried the
    Jobbank URL; the same ad on LinkedIn, titled "Student Assistants for Forecasting
    across Engineering Disciplines ...", stayed on the dashboard as open because
    the plural and "for" broke the substring match.
    """
    ROWS = [
        {"company": "Acme", "role": "Data Assistant Forecasting",
         "source": "https://jobbank.dk/job/3100001/acme-as/data-assistants-for-forecast"},
        {"company": "Acme", "role": "Data Assistant Budget Planning", "source": "https://uni.jobteaser.com/x"},
    ]

    def visible(self, title, company="Acme", rows=None):
        seen = {"k": job(url="https://www.linkedin.com/jobs/view/1", title=title, company=company,
                         status="ranked", rank_score=71)}
        return bool(bd.open_jobs(seen, self.ROWS if rows is None else rows))

    def test_reworded_duplicate_of_applied_posting_is_hidden(self):
        self.assertFalse(self.visible(
            "Data Assistants for Forecasting across Business Units at Northwind Traders"))
        self.assertFalse(self.visible(
            "Data Assistant supporting Budget Planning at Northwind Traders", company="Acme A/S"))

    def test_other_roles_at_the_same_company_stay_visible(self):
        for title in ("Data Assistant (20 hours) in Payroll at Northwind Traders",
                      "Full-time Data Assistant for Office Support at Northwind Traders",
                      "Data Assistant for Vehicle Leasing at Northwind Traders",
                      "Data Assistant for Record Keeping at Northwind Traders"):
            self.assertTrue(self.visible(title), title)

    def test_forecasting_row_does_not_hide_the_planning_ad(self):
        self.assertTrue(self.visible("Data Assistant supporting Budget Planning at Northwind Traders",
                                     rows=self.ROWS[:1]))

    def test_one_distinctive_word_is_not_enough(self):
        # "Data Engineer" must not swallow "Data Platform Engineer": a single
        # non-generic word is too weak an identity for the word rule.
        rows = [{"company": "Bigco", "role": "Student Data Engineer", "source": ""}]
        self.assertTrue(self.visible("Student Data Platform Engineer", company="Bigco", rows=rows))

    def test_same_title_at_another_company_stays_visible(self):
        self.assertTrue(self.visible(
            "Data Assistants for Forecasting across Business Units", company="Ørsted"))


if __name__ == "__main__":
    unittest.main()
