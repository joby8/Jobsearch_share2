"""The parts that make the kit work for anyone: config, name for file copies, empty start."""
import datetime as dt
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import ad_identity  # noqa: E402
import agent_job  # noqa: E402
import check_outgoing  # noqa: E402
import dashboard_config  # noqa: E402
import export_outbox  # noqa: E402

SPEC = importlib.util.spec_from_file_location("build_dashboard", REPO / "tools" / "build_dashboard.py")
bd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bd)


class Config(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dashboard_config.json"
            if text is not None:
                path.write_text(text, encoding="utf-8")
            return dashboard_config.load(str(path))

    def test_missing_or_broken_file_gives_the_defaults(self):
        self.assertEqual(self.load(None), dashboard_config.DEFAULTS)
        self.assertEqual(self.load("{not json"), dashboard_config.DEFAULTS)

    def test_own_values_win_and_the_rest_keeps_its_default(self):
        cfg = self.load(json.dumps({"track_labels": {"main": "Part-time jobs"}, "weekly_goal": 3}))
        self.assertEqual((cfg["track_labels"]["main"], cfg["track_labels"]["summer"], cfg["weekly_goal"]),
                         ("Part-time jobs", "Summer", 3))
        self.assertEqual(cfg["followup_days"], dashboard_config.DEFAULTS["followup_days"])

    def test_example_file_matches_the_defaults(self):
        example = json.loads((REPO / "dashboard_config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(example, dashboard_config.DEFAULTS)


class CandidateName(unittest.TestCase):
    def name(self, line):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "CLAUDE.md").write_text("# x\n" + line + "\n", encoding="utf-8")
            return export_outbox.candidate_name(Path(tmp) / "CLAUDE.md")

    def test_name_from_the_profile(self):
        self.assertEqual(self.name("- **Name:** Jane Doe"), "Jane Doe")

    def test_placeholder_never_reaches_a_file_name(self):
        self.assertEqual(self.name("- **Name:** [YOUR_NAME]"), "Candidate")


class EmptyStart(unittest.TestCase):
    """Right after cloning there is no tracker, no find, no to-do: the pages still build."""

    def test_pages_build_without_any_data(self):
        old, bd.CSV_PATH = bd.CSV_PATH, str(REPO / "tests" / "no-such.csv")
        self.addCleanup(setattr, bd, "CSV_PATH", old)
        self.assertEqual(bd.read_rows(), [])
        self.assertIn("<html", bd.build([], {}, {}, []))
        self.assertIn("<html", bd.jobs_page([], {}, {}))
        self.assertIn("<html", bd.scrapes_page({}, [], runs=[], companies={}))
        self.assertIn("<html", bd.mailcheck_page([]))


class AnyCountry(unittest.TestCase):
    """Found by reviewing the kit as a nurse in Spain and an accountant in Canada."""

    def test_accented_names_stay_readable_in_file_names(self):
        for name, want in (("José García", "Jose_Garcia"), ("Hospital Clínic", "Hospital_Clinic"),
                           ("Łukasz Müller", "Lukasz_Mueller"), ("Jose\u0301", "Jose"),
                           ("Μαρία Παππά", "Μαρία_Παππά")):
            self.assertEqual(export_outbox.slugify(name), want)

    def test_search_now_works_before_the_first_scrape(self):
        self.assertEqual(agent_job.load_seen(str(REPO / "tests" / "no-such.json")), {})

    def test_phone_licence_year_range_and_salary_are_no_reference_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "profile.md"
            profile.write_text("- Phone: 612 345 678\n- Nursing licence no. 284512\n", encoding="utf-8")
            old, check_outgoing.PROFILE = check_outgoing.PROFILE, profile
            self.addCleanup(setattr, check_outgoing, "PROFILE", old)
            for text, errors in (("+34 612345678", 0), ("612345678", 0), ("(416) 5550123", 0),
                                 ("licence no. 284512", 0), ("budget of 1500000 CAD", 0),
                                 ("position 2018-2022", 0), ("role 24-hour care", 0),
                                 ("licence no. 999512", 1), ("Ref REQ_1234567", 1), ("position 20001813", 1)):
                path = Path(tmp) / "mail.md"
                path.write_text(text + "\n", encoding="utf-8")
                found = [f for f in check_outgoing.check(path, None) if f.category == "reference-id"]
                self.assertEqual(len(found), errors, text)

    def test_country_suffix_does_not_split_one_ad(self):
        for title in ("Payroll Accountant (Canada - Toronto)", "Payroll Accountant (Spain)", "Payroll Accountant (m/f/d)"):
            self.assertEqual(ad_identity.title_norm(title), "payroll accountant")
        self.assertIn("night", ad_identity.title_norm("Nurse (Night shift - ICU)"))

    def test_overview_restarts_the_wait_after_a_follow_up(self):
        old = bd.TODAY
        self.addCleanup(setattr, bd, "TODAY", old)
        bd.TODAY = dt.date(2030, 6, 30)
        row = {"company": "Acme", "role": "Nurse", "status": "applied", "date": "2030-05-01"}
        page = lambda notes: bd.build([dict(row, notes=notes)], {}, {}, [])  # noqa: E731
        self.assertIn("Follow up: Acme", page(""))
        self.assertNotIn("Follow up: Acme", page("followed up 2030-06-25"))
        self.assertIn("Record the outcome: Acme", page("followed up 2030-05-20 | followed up 2030-06-05"))

    def test_regional_portals_ship_disabled(self):
        for name in ("jobindex", "jobbank", "jobdanmark", "jobnet", "englishjobs", "thehub"):
            text = (REPO / ".agents" / "skills" / (name + "-search") / "SKILL.md").read_text(encoding="utf-8")
            self.assertRegex(text, r"(?m)^enabled: false", name)

    def test_missing_state_files_give_one_line_not_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(REPO / "tools", Path(tmp) / "tools", ignore=shutil.ignore_patterns("__pycache__"))
            for args in (["tracker_ref.py", "propose"], ["ad_identity.py", "sync"], ["outreach_state.py", "skip", "x"]):
                proc = subprocess.run([sys.executable, str(Path(tmp) / "tools" / args[0]), *args[1:]],
                                      capture_output=True, text=True, cwd=tmp)
                self.assertNotIn("Traceback", proc.stderr, args)
                self.assertNotEqual(proc.returncode, 0, args)


if __name__ == "__main__":
    unittest.main()
