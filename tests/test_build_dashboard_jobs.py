"""Tests for all_jobs() and Jobs.html in tools/build_dashboard.py.

One entity, "job", per application, open find or shortlisted outreach company -
never two for the same thing. These pin the merge rules: a tracker row absorbs
the postings of its ad through `ref` (or its `source` URL), never through a
name; an outreach company with a tracker row is not shown twice; only finds
deselected by hand reach the archive, once per ad; and every tracker status
lands in one of the seven phases.
"""
import datetime as dt
import importlib.util
import json
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("build_dashboard", REPO / "tools" / "build_dashboard.py")
bd = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bd)
bd.TODAY = dt.date(2026, 10, 27)
# A real outreach/companies.json must not fill the tests.
bd.OUTREACH_PATH = str(REPO / "tests" / "no-such-outreach.json")
bd.PENDING_PATH = str(REPO / "tests" / "no-such-pending.json")
bd.TODOS_PATH = str(REPO / "tests" / "no-such-todos.json")
bd.smart_runs = lambda *a, **k: []
bd.agent_runs = lambda *a, **k: []


def row(**over):
    base = {"date": "2026-10-01", "company": "Acme", "sector": "", "role": "Student Assistant",
            "role_type": "", "channel": "portal", "status": "applied", "contact_person": "", "fit_rating": "70",
            "notes": "", "cv_file": "", "cover_letter_file": "", "source": "", "deadline": "", "track": "", "ref": ""}
    base.update(over)
    return base


def job(url, **over):
    base = {"title": "Optical Test Engineer Student", "company": "Nordlys", "url": url, "first_seen": "2026-10-20",
            "posted_date": None, "deadline": None, "fit": "high", "status": "ranked", "rank_score": 74,
            "rank_date": "2026-10-21", "portal": "linkedin-search"}
    base.update(over)
    return base


def by_co(items):
    out = {}
    for s in items:
        out.setdefault(s["co"], []).append(s)
    return out


class Merge(unittest.TestCase):
    def seen(self):
        return {
            "nordlys_li": job("https://www.linkedin.com/jobs/view/4400000003"),
            "nordlys_jb": job("https://jobbank.dk/job/3100001/x", portal="jobbank-search", first_seen="2026-10-19"),
            "fresh": job("https://www.jobindex.dk/jobannonce/h1000001", company="Helix", title="Laser Lab Assistant",
                         status="new", rank_score=None, fit="medium", first_seen="2026-10-10"),
            "gone": job("https://jobbank.dk/job/1/x", company="Grenaa", title="IT Support Student",
                        status="skipped", skip_reason="skipped by hand: too far", skip_date="2026-10-19"),
            "gone_auto": job("https://jobbank.dk/job/2/x", company="Auto", title="Senior Engineer Role",
                             status="skipped", skip_reason="full-time senior role"),
        }

    def test_a_row_with_ref_absorbs_every_listing_of_its_ad(self):
        seen = self.seen()
        careers = row(company="Nordlys", source="https://careers.nordlys.dk/1", ref="jobbank:3100001")
        out = by_co(bd.all_jobs([careers], seen, outreach={}))
        self.assertEqual(len(out["Nordlys"]), 1, "applied ad must not reappear as a find")
        s = out["Nordlys"][0]
        self.assertEqual(s["stage"], "sent")
        # Both portal listings of the ad show up in its history, not as jobs.
        self.assertEqual([e[2] for e in s["ev"] if e[1] == "Found"], ["Scrape Jobbank", "Scrape LinkedIn"])
        self.assertIn("Scored: 74", [e[1] for e in s["ev"]])

    def test_without_ref_the_find_stays_open(self):
        out = by_co(bd.all_jobs([row(company="Other")], self.seen(), outreach={}))
        self.assertEqual([s["stage"] for s in out["Nordlys"]], ["scored"], "one ad, two listings, one job")
        self.assertEqual(out["Helix"][0]["stage"], "new")
        self.assertEqual(out["Helix"][0]["act"]["kind"], "rank")

    def test_login_gated_find_shows_its_note(self):
        seen = {"helio": job("https://uni.jobteaser.com/da/job-offers/00000000-x", company="Helio",
                                status="new", rank_score=None, portal="gmail-career-portal",
                                needs_login=True, note="Only with a login <readable>")}
        s = by_co(bd.all_jobs([], seen, outreach={}))["Helio"][0]
        self.assertEqual(s["why"], "Check by hand: Only with a login &lt;readable&gt;")
        self.assertEqual(s["src"], "Ad · Career portal email")

    def test_only_hand_skipped_finds_reach_the_archive(self):
        out = by_co(bd.all_jobs([], self.seen(), outreach={}))
        self.assertEqual((out["Grenaa"][0]["stage"], out["Grenaa"][0]["sub"]), ("archive", "Not interested"))
        self.assertEqual(out["Grenaa"][0]["unskip"], {"kind": "job", "keys": ["gone"]})
        self.assertNotIn("Auto", out)

    def test_outreach_with_a_tracker_row_is_shown_once(self):
        outreach = {"paper-lantern": {"name": "Paper Lantern / PLantern A/S", "verdict": "drafted"},
                    "soilsense": {"name": "Soilsense", "verdict": "shortlisted", "pitchability": 80},
                    "nope": {"name": "Nope", "verdict": "rejected"}}
        rows = [row(company="Paper Lantern (PLantern)", channel="speculative", ref="outreach:paper-lantern")]
        out = by_co(bd.all_jobs(rows, {}, outreach=outreach))
        self.assertEqual(len(out["Paper Lantern (PLantern)"]), 1)
        self.assertNotIn("Paper Lantern / PLantern A/S", out)
        self.assertEqual((out["Soilsense"][0]["stage"], out["Soilsense"][0]["fit"]), ("scored", 80))
        self.assertEqual(out["Soilsense"][0]["act"]["kind"], "pitch")
        self.assertNotIn("Nope", out)

    def test_every_status_has_a_phase_and_ids_are_unique(self):
        statuses = {"drafted": "draft", "applied": "sent", "waiting": "sent",
                    "interview": "interview", "feedback": "interview", "offer": "offer",
                    "rejected": "archive", "no_response": "archive", "no response": "archive",
                    "withdrawn": "archive", "offer_declined": "archive", "on_hold": "archive", "hired": "archive"}
        rows = [row(company="Same", status=st) for st in statuses]
        out = bd.all_jobs(rows, {}, outreach={})
        self.assertEqual([s["stage"] for s in out], list(statuses.values()))
        self.assertEqual(len({s["id"] for s in out}), len(out))
        self.assertEqual(out[-1]["sub"], "Hired")

    def test_a_withdrawal_note_is_not_read_as_its_mail_subject(self):
        # This is how approve_pending.py writes the note: signal, then the subject of the mail.
        for note in ('2026-11-06 gmail-sync: Withdrawn (candidate) ("RE: Second interview")',
                     '2026-11-06 gmail-sync: withdrawn ("Rejection after the interview")'):
            with self.subTest(note=note):
                self.assertEqual(bd.note_event(note), "Withdrawn")
        self.assertEqual(bd.note_event('2026-10-23 gmail-sync: Rejection ("Your application")'), "Rejected")


class GmailCompose(unittest.TestCase):
    def test_pitch_without_address_still_opens_gmail(self):
        url = bd.gmail_compose("**To:** form on https://x.dk/jobs\n**Subject:** Hi\n\nText\n\n---\nChecklist")
        self.assertIn("to=&", url)
        self.assertIn("su=Hi", url)
        self.assertIn("body=Text", url)
        self.assertNotIn("Checklist", url)

    def test_address_is_prefilled(self):
        self.assertIn("to=a%40x.dk", bd.gmail_compose("**To:** a@x.dk\n**Subject:** Hi\n\nText"))

    def test_text_without_header_gets_no_button(self):
        self.assertIsNone(bd.gmail_compose("Only text"))


class Actions(unittest.TestCase):
    """Every button does what it says: "mark" records, "agent" starts an AI run, "link"
    opens something. None only copies a command to the clipboard."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.saved = bd.ROOT, bd.OUTDIR, bd.OUTREACH_DOCS
        bd.ROOT = bd.OUTDIR = self.tmp.name
        bd.OUTREACH_DOCS = str(Path(self.tmp.name) / "documents" / "outreach")
        self.addCleanup(self.restore)

    def restore(self):
        bd.ROOT, bd.OUTDIR, bd.OUTREACH_DOCS = self.saved

    def put(self, rel, text):
        path = Path(self.tmp.name) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_no_button_copies_a_command(self):
        statuses = ("drafted", "applied", "waiting", "interview", "feedback", "offer", "rejected")
        rows = [row(company="C%d" % i, status=st, date="2026-09-01", contact_person="x@y.dk")
                for i, st in enumerate(statuses)]
        seen = {"n": job("https://jobbank.dk/job/5/x", status="new", rank_score=None), "r": job("https://jobbank.dk/job/6/x")}
        acts = [a for s in bd.all_jobs(rows, seen, outreach={"o": {"name": "O", "verdict": "shortlisted"}})
                for a in bd.job_acts(s)]
        self.assertTrue(acts)
        self.assertEqual({a["t"] for a in acts} - {"link", "mark", "agent"}, set())
        import agent_job
        kinds = {a["kind"] for a in acts if a["t"] == "agent"}
        self.assertLessEqual(kinds, {"rank", "apply", "pitch", "research", "deadlines"} | set(agent_job.TRACKER_KINDS))

    def test_a_draft_is_marked_sent_and_a_pitch_opens_gmail_first(self):
        s = bd.all_jobs([row(company="Draft", status="drafted", ref="jobbank:1")], {}, outreach={})[0]
        self.assertEqual(s["row"], "jobbank:1")
        self.assertEqual((s["act"]["t"], s["act"]["what"], s["act"]["keys"], s["act"]["label"]),
                         ("mark", "sent", ["jobbank:1"], "Sent"))
        self.assertNotIn("act2", s)
        self.put("documents/outreach/acmelens/email.md", "**To:** a@acmelens.dk\n**Subject:** Hi\n\nText\n---\nCheck")
        pitch = row(company="Acmelens", status="drafted", channel="speculative", ref="outreach:acmelens",
                    cover_letter_file="documents/outreach/acmelens/email.md")
        s = bd.all_jobs([pitch], {}, outreach={})[0]
        self.assertEqual((s["act"]["t"], s["act"]["label"]), ("link", "Open in Gmail"))
        self.assertIn("to=a%40acmelens.dk", s["act"]["href"])
        self.assertEqual((s["act2"]["what"], s["act2"]["keys"]), ("sent", ["outreach:acmelens"]))
        self.assertEqual(s["more"][0]["kind"], "outcome")
        self.assertTrue(s["more"][0]["note"]["req"])

    def test_follow_up_drafts_with_ai_then_gmail_then_mark(self):
        quiet = row(company="Quiet", date="2026-10-01", contact_person="Ana (ana@quiet.dk)")
        fresh = row(company="Fresh", date="2026-10-20")
        out = by_co(bd.all_jobs([quiet, fresh], {}, outreach={}))
        s = out["Quiet"][0]
        self.assertEqual(s["next"][0], "Follow up")
        self.assertEqual((s["act"]["t"], s["act"]["kind"], s["act"]["keys"], s["act"]["confirm"]),
                         ("agent", "followup", ["row:quiet_student_assistant"], True))
        self.assertEqual(out["Fresh"][0]["next"][0], "Wait")
        self.assertEqual(out["Fresh"][0]["followAt"], "2026-11-03")
        self.put("documents/applications/quiet_student_assistant/followup_draft.md",
                 "**To:** ana@quiet.dk\n**Subject:** Re: Student Assistant\n\nHej Ana\n---\nok")
        s = bd.all_jobs([quiet], {}, outreach={})[0]
        self.assertEqual((s["act"]["t"], s["act"]["label"]), ("link", "Open in Gmail"))
        self.assertIn("to=ana%40quiet.dk", s["act"]["href"])
        self.assertEqual((s["act2"]["t"], s["act2"]["what"]), ("mark", "followed-up"))
        self.assertEqual(s["docs"][0]["label"], "Follow-up email")

    def test_without_a_contact_the_portal_is_checked(self):
        s = bd.all_jobs([row(company="Portal", date="2026-10-01", source="https://jobs.portal.dk/1")], {}, outreach={})[0]
        self.assertEqual((s["act"]["label"], s["act"]["href"]), ("Open portal", "https://jobs.portal.dk/1"))
        self.assertEqual(s["act2"]["what"], "followed-up")
        self.assertIn("no contact", s["next"][1])

    def test_a_follow_up_restarts_the_clock_and_two_are_the_limit(self):
        once = row(company="Once", date="2026-10-01", notes="followed up 2026-10-20", contact_person="x@y.dk")
        twice = row(company="Twice", date="2026-09-01", contact_person="x@y.dk",
                    notes="followed up 2026-09-15 | followed up 2026-09-29")
        out = by_co(bd.all_jobs([once, twice], {}, outreach={}))
        self.assertEqual((out["Once"][0]["next"][0], out["Once"][0]["followAt"]), ("Wait", "2026-11-03"))
        s = out["Twice"][0]
        self.assertEqual(s["next"][0], "Record the outcome")
        self.assertNotIn("act", s)
        self.assertEqual(s["more"][0]["kind"], "outcome")

    def test_interview_prep_is_an_ai_run_until_the_pack_exists(self):
        r = row(company="Talk", status="interview", notes="2026-10-20 gmail-sync: Invitation | Appointment: 2026-11-05 09:00")
        s = bd.all_jobs([r], {}, outreach={})[0]
        self.assertEqual(s["appointment"], "2026-11-05 09:00")
        self.assertEqual((s["act"]["kind"], s["act"]["label"], s["act"]["confirm"]), ("interview", "Prepare", True))
        s = bd.all_jobs([r], {}, folders={"talk_x": {"folder": "talk_x", "files": {}, "preps": [("Interview prep", "p.html")]}},
                       outreach={})[0]
        self.assertEqual((s["act"]["t"], s["act"]["label"]), ("link", "Prep"))

    def test_waiting_and_archive_show_their_state_without_a_fake_action(self):
        out = by_co(bd.all_jobs([row(company="Wait", date="2026-10-20"), row(company="Gone", status="rejected"),
                                row(company="Dec", status="feedback", notes="2026-10-25 interview held")], {}, outreach={}))
        for co in ("Wait", "Gone", "Dec"):
            self.assertNotIn("act", out[co][0], co)
        self.assertEqual(out["Dec"][0]["next"][0], "Decision open")
        self.assertNotIn("more", out["Gone"][0], "nothing to record on a closed application")

    def test_pitch_takes_own_sentence_and_research_until_a_dossier_exists(self):
        outreach = {"soilsense": {"name": "Soilsense", "verdict": "shortlisted", "pitchability": 80}}
        s = bd.all_jobs([], {}, outreach=outreach)[0]
        self.assertEqual(s["act"]["kind"], "pitch")
        self.assertFalse(s["act"]["note"]["req"], "an empty sentence stays allowed")
        self.assertEqual([a["kind"] for a in s["more"]], ["research"])
        self.put("documents/outreach/soilsense/dossier.md", "# Soilsense")
        s = bd.all_jobs([], {}, outreach=outreach)[0]
        self.assertNotIn("more", s)
        self.assertIn("Dossier", [d["label"] for d in s["docs"]])

    def test_a_find_without_deadline_offers_the_deadline_check(self):
        seen = {"a": job("https://jobbank.dk/job/1/x"), "b": job("https://jobbank.dk/job/2/x", company="B",
                                                                  deadline="2026-11-20")}
        out = by_co(bd.all_jobs([], seen, outreach={}))
        self.assertEqual([(a["kind"], a["keys"]) for a in out["Nordlys"][0]["more"]], [("deadlines", ["a"])])
        self.assertNotIn("more", out["B"][0])

    def test_the_last_failed_run_shows_with_its_reason(self):
        r = row(company="Quiet", date="2026-10-01", contact_person="x@y.dk", ref="jobbank:9")
        data = bd.all_jobs([r], {}, outreach={})
        bd.last_failures(data, [{"run": "r2", "kind": "followup", "keys": ["jobbank:9"], "label": "Follow-up: Quiet",
                                 "started": "2026-11-02T10:00:00", "code": 1, "session": "s",
                                 "summary": "## Report\nRefused: <no> address"},
                                {"run": "r1", "kind": "followup", "keys": ["jobbank:9"], "code": 0}])
        self.assertEqual(data[0]["fail"]["why"], "Refused: &lt;no&gt; address")
        self.assertEqual((data[0]["fail"]["run"], data[0]["fail"]["chat"]), ("r2", True))
        data = bd.all_jobs([r], {}, outreach={})
        bd.last_failures(data, [{"run": "r3", "kind": "followup", "keys": ["jobbank:9"], "code": 0},
                                {"run": "r2", "kind": "followup", "keys": ["jobbank:9"], "code": 1}])
        self.assertNotIn("fail", data[0], "a newer success clears it")

    def test_text_is_escaped(self):
        s = bd.all_jobs([row(company="<b>A&B</b>")], {}, outreach={})[0]
        self.assertEqual(s["co"], "&lt;b&gt;A&amp;B&lt;/b&gt;")


class Today(unittest.TestCase):
    def test_todos_keep_their_file_position_and_link_only_through_job(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "todos.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"todos": [{"what": "Old", "done": True},
                                     {"what": "Nordlys: <reply>", "due": "2026-10-28 09:30", "job": "jobbank:1"},
                                     {"what": "Office appointment", "source": "smart-update", "track": "summer"}]}, fh)
            old = bd.TODOS_PATH
            bd.TODOS_PATH = path
            try:
                todos = bd.today_todos()
                page = bd.jobs_page([row(company="Nordlys", ref="jobbank:1"), row(company="Office")], {}, {})
            finally:
                bd.TODOS_PATH = old
        self.assertEqual([t["i"] for t in todos], [1, 2], "done entries drop out, positions stay")
        self.assertEqual((todos[0]["due"], todos[1]["smart"], todos[1]["track"]), ("2026-10-28 09:30", True, "summer"))
        start = page.index("var DATA=") + len("var DATA=")
        data = json.loads(page[start:page.index(";\nvar $=", start)].replace("<\\/", "</"))
        t1, t2 = data["TODOS"]
        self.assertEqual(t1["id"], data["S"][0]["id"])
        self.assertEqual((t1["what"], t1["raw"]), ("Nordlys: &lt;reply&gt;", "Nordlys: <reply>"))
        self.assertIsNone(t2["id"], "no job field, no link - never by name")

    def test_stats(self):
        rows = [row(date="2026-10-26"), row(date="2026-10-01", status="interview"),
                row(date="2026-10-27", status="drafted")]
        self.assertEqual(bd.today_stats(rows), {"week": 1, "goal": 5, "sent": 2, "rate": 50})


class RunLog(unittest.TestCase):
    def setUp(self):
        self.saved = bd.smart_runs, bd.agent_runs
        bd.smart_runs = lambda: [{"run": "20261025-120000", "started": "2026-10-25T12:00:00", "ok": True,
                                  "summary": "Mail check 2026-10-25: 20 emails read\nTo-dos: 1 new", "changes": []}]
        bd.agent_runs = lambda limit=40: [
            {"run": "r1", "kind": "rank", "label": "Score: Nordlys", "keys": ["nordlys_li", "gone_k"],
             "started": "2026-10-26T21:39:00", "code": 0, "summary": "## Ranked [x](http://y)", "session": "s1"},
            {"run": "r2", "kind": "rank", "label": "Score: Nordlys", "keys": ["nordlys_li"],
             "started": "2026-10-26T18:44:00", "code": 1, "summary": "session limit"}]
        self.addCleanup(self.restore)

    def restore(self):
        bd.smart_runs, bd.agent_runs = self.saved

    def test_runs_from_three_sources_newest_first_with_links_to_jobs(self):
        seen = {"nordlys_li": job("https://www.linkedin.com/jobs/view/4400000003"),
                "old": job("https://jobbank.dk/job/9/x", company="Old", first_seen="2026-09-01"),
                "skipped": job("https://jobbank.dk/job/8/x", company="Skip", status="skipped", first_seen="2026-10-26")}
        data = bd.all_jobs([], seen, outreach={})
        runs = bd.run_log(seen, data)
        self.assertEqual([(r["t"], r["ts"][:10]) for r in runs],
                         [("ai", "2026-10-26"), ("ai", "2026-10-26"), ("scrape", "2026-10-26"),
                          ("mail", "2026-10-25"), ("scrape", "2026-10-20")])
        ai = runs[0]
        self.assertEqual(ai["res"][0], [data[0]["id"], "Nordlys"])
        self.assertEqual(ai["res"][1], [None, "gone_k"], "unknown key: shown, not linked")
        self.assertEqual(ai["text"], "Ranked x")
        self.assertTrue(ai["chat"])
        self.assertTrue(runs[1]["fail"])
        self.assertEqual(runs[2]["sub"], "1 seen for the first time, 1 sorted out")
        self.assertNotIn("Old", json.dumps(runs), "older than three weeks")
        self.assertIn("20 emails read", runs[3]["sub"])
        self.assertIn("mcsec", runs[3]["body"])
        self.assertFalse(any("keys" in s for s in data))


    def test_outreach_run_links_to_its_job_under_the_company_name(self):
        bd.agent_runs = lambda limit=40: [{"run": "r3", "kind": "pitch", "label": "Pitch: Acmelens", "keys": ["acmelens-photonics"],
                                           "started": "2026-10-26T15:21:00", "code": 0, "summary": ""}]
        data = bd.all_jobs([], {}, outreach={"acmelens-photonics": {"name": "Acmelens Photonics", "verdict": "drafted"}})
        self.assertEqual(bd.run_log({}, data)[0]["res"], [[data[0]["id"], "Acmelens Photonics"]])

    def test_links_without_href_reach_the_click_handler(self):
        with open(bd.JOBS_TEMPLATE, encoding="utf-8") as fh:
            self.assertIn('t.tagName==="A"&&t.hasAttribute("href")', fh.read())


class Page(unittest.TestCase):
    def test_template_receives_the_data_and_cannot_close_the_script(self):
        page = bd.jobs_page([row(notes="x </script><script>alert(1)")], {}, {})
        self.assertNotIn("/*DATA*/null", page)
        start = page.index("var DATA=") + len("var DATA=")
        blob = page[start:page.index(";\nvar $=", start)]
        data = json.loads(blob.replace("<\\/", "</"))
        self.assertEqual(data["today"], "2026-10-27")
        self.assertEqual(len(data["S"]), 1)
        self.assertNotIn("</script><script>", page[start:start + len(blob)])


class TemplateGuards(unittest.TestCase):
    def test_html_carries_no_data_view(self):
        """The click handler finds the tabs with closest("[data-view]"); a data-view on
        <html> would catch every click and jump to the start view."""
        tpl = (REPO / "tools" / "jobs_template.html").read_text(encoding="utf-8")
        self.assertNotIn("r.dataset.view", tpl)
        self.assertNotIn("html.boot[data-view", tpl)

    def test_ai_runs_start_only_by_holding(self):
        """An accidental click must not start a run: AI runs start only by holding the
        button, never from the click handler."""
        tpl = (REPO / "tools" / "jobs_template.html").read_text(encoding="utf-8")
        click = tpl[tpl.index('document.addEventListener("click"'):tpl.index("var HELD=")]
        self.assertNotIn("startAgent(", click)
        self.assertNotIn("startSmart(", click)
        self.assertEqual(tpl.count("startAgent(b)"), 2)   # definition + holding
        self.assertNotIn("startMark(", click, "Sent/Followed up also only by holding")
        self.assertEqual(tpl.count("startMark(b)"), 2)

    def test_no_button_writes_to_the_clipboard(self):
        tpl = (REPO / "tools" / "jobs_template.html").read_text(encoding="utf-8")
        self.assertNotIn("clipboard", tpl)
        self.assertNotIn("data-cmd", tpl)


if __name__ == "__main__":
    unittest.main()
