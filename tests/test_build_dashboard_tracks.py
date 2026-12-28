"""Tests for the two-track dashboard in tools/build_dashboard.py.

The main search and the summer-internship search share one
tracker and one page. These pin how a row or a scraped job is assigned to a
track, that every filterable element carries its track, that the summer-only
signals (visa, pay, Summer Track Gate) show up, and that the deadline timeline
reads its hand-kept calendar defensively.
"""
import datetime as dt
import importlib.util
import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("build_dashboard", REPO / "tools" / "build_dashboard.py")
bd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bd)
bd.TODAY = dt.date(2026, 9, 25)
bd.VISA_FLAG_FOR = ["US", "CA", "UK"]
# A real todos.json must not fill the page tests.
bd.TODOS_PATH = str(REPO / "tests" / "no-such-todos.json")


def row(**over):
    base = {"date": "2026-09-10", "company": "Acme", "sector": "", "role": "Student Assistant",
            "role_type": "", "channel": "", "status": "applied", "contact_person": "", "fit_rating": "70",
            "notes": "", "cv_file": "", "cover_letter_file": "", "source": "", "deadline": ""}
    base.update(over)
    return base


def job(**over):
    base = {"title": "Hardware Intern", "company": "Bigco", "url": "https://example.com/j",
            "first_seen": "2026-09-25", "posted_date": "2026-09-20", "deadline": None,
            "fit": "high", "status": "new", "portal": "linkedin-search"}
    base.update(over)
    return base


class RowTrack(unittest.TestCase):
    def test_column_wins_and_empty_means_main(self):
        self.assertEqual(bd.row_track(row(track="summer"), set()), "summer")
        self.assertEqual(bd.row_track(row(track="main"), {"https://x"}), "main")
        self.assertEqual(bd.row_track(row(), set()), "main")

    def test_legacy_row_without_the_column_reads_as_main(self):
        legacy = row()
        legacy.pop("track", None)
        self.assertEqual(bd.row_track(legacy, set()), "main")

    def test_empty_column_falls_back_to_a_summer_posting_url(self):
        """A URL is an identity: a row applied to a /scrape summer posting is summer
        even when the row predates the column."""
        self.assertEqual(bd.row_track(row(source="https://x"), {"https://x"}), "summer")

    def test_unknown_value_is_never_guessed_into_summer(self):
        self.assertEqual(bd.row_track(row(track="internship"), set()), "main")


class Visa(unittest.TestCase):
    def test_us_canada_uk_need_a_visa(self):
        for loc in ("Santa Clara, CA", "United States (Mountain View)", "Ottawa, Ontario, Canada",
                    "Stevenage, England, United Kingdom"):
            self.assertTrue(bd.needs_visa(loc), loc)

    def test_eu_and_two_letter_country_codes_do_not(self):
        """freehire writes 'Helsinki, FI' - a bare ', XX' suffix is not a US state."""
        for loc in ("Helsinki, FI", "Lisbon, Portugal", "Basel, Switzerland", ""):
            self.assertFalse(bd.needs_visa(loc), loc)


class Page(unittest.TestCase):
    def build(self, rows, seen, calendar=None):
        return bd.build(rows, {}, seen, calendar)

    def test_every_filterable_element_carries_its_track(self):
        html = self.build(
            [row(company="Studco"), row(company="Summco", track="summer", status="drafted",
                                        deadline="2026-10-01")],
            {"a": job(company="StudJob"), "b": job(company="SumJob", track="summer", url="https://s")},
        )
        apps = re.findall(r'<article class=app id="[^"]+" data-group="\w+" data-track="(\w+)"', html)
        self.assertEqual(sorted(apps), ["main", "summer"])
        jobs = re.findall(r'<article class="app job" data-track="(\w+)"', html)
        self.assertEqual(sorted(jobs), ["main", "summer"])
        todos = set(re.findall(r'<div class="trow[^"]*" data-track="(\w+)"', html))
        self.assertEqual(todos, {"main", "summer"})
        for view in ("all", "main", "summer"):
            self.assertIn('data-view="%s"' % view, html)
        self.assertIn('id=tracks', html)
        self.assertIn('id=modes', html, "the status filter needs its own id, or its JS grabs the track buttons")

    def test_per_track_counts(self):
        html = self.build([row(), row(company="B"), row(company="C", track="summer")], {})
        summer_block = html.split('data-view="summer"')[1].split("<h2>")[0]
        self.assertIn("<b>1</b> open", summer_block)
        main_block = html.split('data-view="main"')[1].split("data-view=")[0]
        self.assertIn("<b>2</b> open", main_block)

    def test_summer_job_shows_visa_pay_and_gate(self):
        html = self.build([], {"b": job(track="summer", location="Santa Clara, CA", pay="unpaid",
                                        dates="12 weeks", summer_gate="FAIL",
                                        summer_note="no visa sponsorship")})
        card = html.split('<article class="app job" data-track="summer">')[1].split("</article>")[0]
        for needle in ("Visa needed", "unpaid", "12 weeks", "Summer check: failed",
                       'title="no visa sponsorship"', "Summer 2027"):
            self.assertIn(needle, card)

    def test_main_job_gets_no_summer_chips(self):
        html = self.build([], {"a": job(location="Santa Clara, CA", pay="unpaid")})
        card = html.split('<article class="app job" data-track="main">')[1].split("</article>")[0]
        self.assertNotIn("Visa", card)
        self.assertNotIn("Summer 2027", card)

    def test_summer_finds_do_not_crowd_out_main_actions(self):
        seen = {"s%d" % i: job(company="Sum%d" % i, url="https://s/%d" % i, track="summer") for i in range(9)}
        seen["stud"] = job(company="Mainco", url="https://stud")
        html = self.build([], seen)
        self.assertIn("Check: Mainco", html)
        self.assertEqual(len(re.findall(r'data-track="summer" data-due="[^"]*"><div class=rank>', html)), 6,
                         "six scraped finds per track, as before the split")


class CvOnly(unittest.TestCase):
    """Some forms take a CV and a transcript, no cover letter. /apply records such a
    row with an empty cover_letter_file once the CV exists, so the draft is ready to
    send - it must not sit in "Next up" as "Finish documents" forever."""

    def test_cv_only_draft_is_ready_to_send(self):
        html = bd.build([row(company="Zenith", status="drafted", cv_file="cv/main_zenith_x.tex",
                             track="summer")], {}, {}, [])
        self.assertIn("Send: Zenith", html)
        self.assertIn("no cover letter needed", html)
        self.assertNotIn("Finish documents: Zenith", html)

    def test_draft_without_a_cv_still_needs_documents(self):
        html = bd.build([row(company="Acme", status="drafted")], {}, {}, [])
        self.assertIn("Finish documents: Acme", html)

    def test_cv_and_letter_keep_the_old_wording(self):
        html = bd.build([row(company="Acme", status="drafted", cv_file="cv/a.tex",
                             cover_letter_file="cover_letters/a.tex")], {}, {}, [])
        self.assertIn("CV and cover letter are ready", html)

class FollowUp(unittest.TestCase):
    """"Follow up" waits per track. Big summer programmes answer in months,
    so the 14-day nudge of the main track would be noise there."""

    def sent(self, days_ago, **over):
        applied = (bd.TODAY - dt.timedelta(days=days_ago)).isoformat()
        return row(company="Bigco", status="applied", date=applied, **over)

    def test_main_rows_nudge_after_14_days(self):
        self.assertIn("Follow up: Bigco", bd.build([self.sent(14)], {}, {}, []))
        self.assertNotIn("Follow up: Bigco", bd.build([self.sent(13)], {}, {}, []))

    def test_summer_rows_wait_six_weeks(self):
        self.assertNotIn("Follow up: Bigco", bd.build([self.sent(41, track="summer")], {}, {}, []))
        self.assertIn("Follow up: Bigco", bd.build([self.sent(42, track="summer")], {}, {}, []))

    def test_portal_application_without_contact_gets_a_portal_hint(self):
        html = bd.build([self.sent(20)], {}, {}, [])
        self.assertIn("check the status in the portal", html)
        self.assertNotIn("the contact person", html)
        html = bd.build([self.sent(20, contact_person="hr@acme.dk")], {}, {}, [])
        self.assertIn("short email to hr@acme.dk", html)

class Timeline(unittest.TestCase):
    def test_windows_in_range_render_and_past_ones_do_not(self):
        calendar = [
            {"name": "ESA Student Internships", "opens": "2026-11", "closes": "2026-12", "note": "n"},
            {"name": "CERN Summer Student Programme", "opens": None, "closes": "2027-01-31"},
            {"name": "Old call", "opens": "2026-01", "closes": "2026-02"},
        ]
        html = bd.build([], {}, {}, calendar)
        section = html.split("<section class=tlsec")[1].split("</section>")[0]
        self.assertIn("ESA Student Internships", section)
        self.assertIn("Nov–Dec", section)
        self.assertIn("to 31 Jan", section)
        self.assertNotIn("Old call", section)

    def test_summer_deadlines_come_from_finds_and_tracker(self):
        html = bd.build([row(company="Tracked", track="summer", status="drafted", deadline="2026-11-15")], {},
                        {"g": job(company="Zenith", track="summer", deadline="2026-10-16")}, [])
        section = html.split("<section class=tlsec")[1].split("</section>")[0]
        self.assertIn("Zenith", section)
        self.assertIn("16 Oct", section)
        self.assertIn("Tracked", section)

    def test_main_deadlines_stay_out(self):
        html = bd.build([], {}, {"a": job(company="Mainco", deadline="2026-10-09")}, [])
        section = html.split("<section class=tlsec")[1].split("</section>")[0]
        self.assertNotIn("Mainco", section)

    def test_missing_or_broken_calendar_is_empty_not_fatal(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(bd.read_calendar(str(Path(tmp) / "nope.json")), [])
            bad = Path(tmp) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            self.assertEqual(bd.read_calendar(str(bad)), [])

    def test_shipped_calendar_is_an_empty_template(self):
        self.assertEqual(bd.read_calendar(str(REPO / "job_scraper" / "summer_calendar.json")), [])


if __name__ == "__main__":
    unittest.main()
