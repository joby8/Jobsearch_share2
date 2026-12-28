#!/usr/bin/env python3
"""Builds the job search dashboard as static, self-contained HTML files.

Sources (all in the repo):
  job_search_tracker.csv            one row per application, kept by /apply and /outcome
  documents/applications/<folder>   the documents of each application (CV, letter, ad, notes)
  job_scraper/seen_jobs.json        what /scrape found and you have not applied to yet

Output:
  Applications.html                 every application, offline, with links to the documents
  Jobs.html                         every job exactly once, whatever its stage (template:
                                    tools/jobs_template.html); start here
  Scrapes.html, Mail-Check.html     what the runs found and changed

All of it works on a fresh clone too: without a tracker or scraped jobs the pages say
what to do first.

Why the pages sit in the project folder and not in reports/: the document links are
relative, and a file:// link that leaves its own folder is blocked by Safari. From the
top of the project every target is a subfolder. Another output path is linked correctly
too; links are computed against the folder of the output file.

Hard constraint: Python standard library ONLY, so the double-click starter works with
the system Python. No pandas, no jinja.

Usage:
  python3 tools/build_dashboard.py [output.html]
"""

import collections
import csv
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import sys
import urllib.parse
import zlib

# The identities of the ads (listing_id, ad_id) live in a module of their own, so that
# /scrape, /rank and the dashboard read the same rule.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ad_identity  # noqa: E402  (standard library only, like this script)
import approve_pending  # noqa: E402  (which proposals one click may approve)
import scrape_schedule  # noqa: E402  (scrape schedule, tiles on the Log tab)
import tracker_actions  # noqa: E402  (key and archive folder of a row, for the buttons on Jobs.html)
import agent_job  # noqa: E402  (history of the AI buttons)
import smart_update_log  # noqa: E402  (change log of the mail check)
import dashboard_config  # noqa: E402  (your settings: dashboard_config.json, all optional)
from export_outbox import DEFAULT_NAME, slugify  # noqa: E402  (the same file names as /apply)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_PATH = os.path.join(ROOT, "job_search_tracker.csv")
APPS_DIR = os.path.join(ROOT, "documents", "applications")
SEEN_PATHS = [
    os.path.join(ROOT, "job_scraper", "seen_jobs.json"),
    os.path.join(ROOT, ".claude", "skills", "job-scraper", "job_scraper", "seen_jobs.json"),
]
DEFAULT_OUT = os.path.join(ROOT, "Applications.html")
CALENDAR_PATH = os.path.join(ROOT, "job_scraper", "summer_calendar.json")
# Hand-kept to-dos that cannot be derived from the tracker (write an email, send a
# missing attachment). Personal, therefore gitignored.
TODOS_PATH = os.path.join(ROOT, "todos.json")
# Mail check (skill smart-update, tools/smart_update.sh): tracker proposals waiting for
# /gmail-sync, the state of the last run and its change log.
PENDING_PATH = os.path.join(ROOT, "gmail_sync", "pending.json")
SMART_STATE_PATH = os.path.join(ROOT, "gmail_sync", "smart_state.json")
CHANGES_PATH = os.path.join(ROOT, "gmail_sync", "changes.jsonl")
RUNS_PATH = os.path.join(ROOT, "gmail_sync", "runs.jsonl")
SMART_STATUS_PATH = os.path.join(ROOT, "logs", "smart-update.status.json")
TODAY = dt.date.today()

CONFIG = dashboard_config.load()

# Two searches, one page: "main" is your job search, "summer" the optional internship
# track. The tracker column `track` and the seen_jobs field `track` say which; empty
# means main.
TRACKS = ("main", "summer")
TRACK_LABEL = CONFIG["track_labels"]

# When a follow-up is suggested. Most employers answer within a few weeks; summer
# internships at large companies take months, so a nudge after two weeks is noise there.
FOLLOWUP_DAYS = CONFIG["followup_days"]

# The ball is in the employer's court: "waiting" (question or documents sent, answer
# open) and "feedback" (interview held, decision open). Counted from the last dated
# note, not from the application date: after a week of silence a short question is fine.
WAITING_STATUSES = ("waiting", "feedback")
WAITING_FOLLOWUP_DAYS = CONFIG["waiting_followup_days"]
NOTE_DATE_RE = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
# A fixed interview slot is written in the notes as "Appointment: 2026-10-21 12:15".
APPOINTMENT_RE = re.compile(r"Appointment:?\s*(20\d\d-\d\d-\d\d)(?:[ T]+(\d{1,2}:\d\d))?")

# Places that get a "visa needed" chip. Which ones do depends on your passport, so none
# is flagged until you list them: "visa_flag_for": ["US", "CA", "UK"] in
# dashboard_config.json.
VISA_PLACES = {
    "US": re.compile(r"United States|\bUSA\b"),
    "CA": re.compile(r"Canada|Ontario|Quebec|British Columbia|Alberta"),
    "UK": re.compile(r"United Kingdom|England|Scotland|Wales|Northern Ireland"),
    "EU": re.compile(r"Austria|Belgium|Denmark|Finland|France|Germany|Ireland|Italy|Netherlands|Norway"
                     r"|Poland|Portugal|Spain|Sweden|European Union"),
    "CH": re.compile(r"Switzerland"),
}
VISA_FLAG_FOR = tuple(CONFIG["visa_flag_for"])
# LinkedIn writes US places as "Santa Clara, CA". Any ", XX" at the end would be wrong:
# freehire writes "Helsinki, FI", which is Finland.
US_STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE "
                "NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# Folder of the output file; all document links are computed against it.
OUTDIR = ROOT

# Status: canonical (CSV) -> (label, group, tone). The tone is the only source of
# colour: pipeline, status pill and footer all read --st-<tone> from the CSS, so one
# status has one colour everywhere. Statuses of one pipeline stage share a tone.
STATUS_META = {
    "drafted":        ("Draft",             "open",      "draft"),
    "applied":        ("Sent",              "sent",      "sent"),
    "waiting":        ("Reply pending",     "sent",      "sent"),
    "interview":      ("Interview",         "interview", "int"),
    "feedback":       ("Decision pending",  "interview", "fb"),
    "offer":          ("Offer",             "interview", "win"),
    "hired":          ("Hired",             "interview", "win"),
    "rejected":       ("Rejected",          "done",      "closed"),
    "no_response":    ("No response",       "done",      "closed"),
    "offer_declined": ("Offer declined",    "done",      "neutral"),
    "withdrawn":      ("Withdrawn",         "done",      "neutral"),
    "on_hold":        ("On hold",           "done",      "neutral"),
}
UNKNOWN = ("Unknown", "open", "neutral")

DOC_LABELS = [
    ("cv_draft.tex", "CV"),
    ("cover_letter.tex", "Cover letter"),
    ("job_posting.md", "Job ad"),
    ("outcome.md", "Outcome/notes"),
    ("application_form_fields.txt", "Form fields"),
    ("submission_guide.md", "Submission guide"),
    ("inquiry_email.md", "Inquiry email"),
]

FIT_META = {"high": ("Strong fit", "#0a7d3f", "#dff5e7"),
            "medium": ("Moderate fit", "#b25000", "#ffeedd"),
            "low": ("Weak fit", "#6e6e73", "#ebebef")}

# Bands from the thresholds in 04-job-evaluation.md. Strong and good both mean "apply",
# so they share the bucket of the quick check's "high".
RANK_BANDS = [(75, "Strong fit", "high"), (60, "Good fit", "high"),
              (45, "Moderate fit", "medium"), (30, "Weak fit", "low"),
              (0, "No fit", "low")]

QUICK_LABEL = {"high": "Quick check: strong", "medium": "Quick check: medium",
               "low": "Quick check: weak"}


def rank_score(job):
    """The /rank score as a number, or None. Defensive: broken values count as unranked."""
    try:
        score = float(job.get("rank_score"))
    except (TypeError, ValueError):
        return None
    return score if 0 <= score <= 100 else None


def job_fit(job):
    """(bucket, label, score) of a scraped job.

    The ranking beats the quick check. The quick check is a glance at title and snippet
    while scraping; /rank reads the whole ad and scores it with the framework. A veto
    from /rank (location or language FAIL) makes the job weak, whatever its score.
    """
    score = rank_score(job)
    if score is None:
        bucket = job.get("fit") if job.get("fit") in FIT_META else "low"
        return bucket, QUICK_LABEL[bucket], None
    location = job.get("location_verdict") or (
        job.get("location") if job.get("location") in ("PASS", "FAIL", "FLAG") else None)
    if location == "FAIL" or job.get("language_gate") == "FAIL":
        return "low", "Ruled out · %d" % round(score), score
    for floor, label, bucket in RANK_BANDS:
        if score >= floor:
            return bucket, "%s · %d" % (label, round(score)), score
    return "low", "No fit · %d" % round(score), score


def score_tier(score):
    """Ring colour, by the same bands as the labels (RANK_BANDS)."""
    return "top" if score >= 75 else "good" if score >= 60 else "mid" if score >= 45 else "low"


def ring(score, tier=None):
    """The score ring, rendered here instead of in JS."""
    score = round(score)
    return ('<span class=ring title="Fit %d of 100"><svg viewBox="0 0 46 46" aria-hidden=true>'
            '<circle class=bg cx=23 cy=23 r=19.5></circle><circle cx=23 cy=23 r=19.5 stroke="var(--s-%s)" '
            'stroke-linecap=round stroke-dasharray="%.1f 122.5"></circle></svg><b>%d</b></span>'
            % (score, tier or score_tier(score), score / 100 * 122.5, score))


# Strong tones on which white initials stay readable.
AVATAR_COLORS = ("#0071e3", "#8944ab", "#d70f4b", "#c75300", "#1e8e3e", "#0e7c86", "#5e5ce6")


def avatar(name):
    """Tile with a company's initials.

    The colour depends on the name only (crc32, not hash(), which is random per run), so
    a company looks the same after every rebuild.
    """
    words = [w for w in re.findall(r"[^\W_]+", name or "") if w.lower() not in ROLE_STOP_WORDS]
    initials = (words[0][0] + (words[1][0] if len(words) > 1 else "")).upper() if words else "?"
    color = AVATAR_COLORS[zlib.crc32(norm(name).encode()) % len(AVATAR_COLORS)]
    return '<span class=av style="background:%s" aria-hidden=true>%s</span>' % (color, esc(initials))


def esc(value):
    return html.escape(str(value or ""))


def norm(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


# Filler words in job titles (English, Danish, German) that say nothing about the role.
ROLE_STOP_WORDS = {"a", "an", "and", "at", "for", "in", "of", "on", "the", "to", "with",
                   "across", "og", "til", "i", "af", "und", "im", "der", "die", "das", "w", "m", "d"}
# Words that many titles carry. They count in the word comparison but do not tell one
# role from another.
GENERIC_ROLE_WORDS = {"student", "studentermedhjaelper", "studentermedhjælper", "assistant",
                      "intern", "internship", "praktikant", "trainee", "werkstudent",
                      "working", "worker", "junior", "senior", "job", "position", "role",
                      "part", "time", "parttime", "fulltime", "full", "hour",
                      "engineer", "engineering"}


def role_words(text):
    """Content words of a role title, plural s cut off ("Assistants" = "Assistant")."""
    words = set()
    for word in re.findall(r"[^\W_]+", (text or "").lower()):
        if word in ROLE_STOP_WORDS:
            continue
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        words.add(word)
    return words


def link(relpath):
    """Project-relative path -> href relative to the output file, URL-encoded."""
    target = os.path.join(ROOT, relpath)
    rel = os.path.relpath(target, OUTDIR).replace(os.sep, "/")
    if os.path.isdir(target) and not rel.endswith("/"):
        rel += "/"
    return urllib.parse.quote(rel)


def parse_date(text):
    text = (text or "").strip().strip('"')
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def nice_date(text):
    d = parse_date(text)
    return d.strftime("%d %b %Y") if d else (text or "")


def when_text(d, time=None):
    delta = (d - TODAY).days
    if delta < 0:
        return "%d days overdue" % abs(delta)
    text = {0: "today", 1: "tomorrow"}.get(delta, "in %d days" % delta)
    return "%s %s" % (text, time) if time else text


def due_and_time(text):
    """'2026-10-21' or '2026-10-21 12:15' -> (date, 'HH:MM' or None)."""
    parts = (text or "").strip().replace("T", " ").split()
    if not parts:
        return None, None
    time = parts[1] if len(parts) > 1 and re.match(r"^\d{1,2}:\d\d$", parts[1]) else None
    return parse_date(parts[0]), time


def next_appointment(notes):
    """The next fixed appointment in the notes, (date, time), else (None, None)."""
    found = [(parse_date(d), tm or None) for d, tm in APPOINTMENT_RE.findall(notes or "")]
    # On the same day the entry with a time wins (the time often comes later).
    found = sorted(((d, tm or "") for d, tm in found if d and d >= TODAY),
                   key=lambda x: (x[0], not x[1]))
    return (found[0][0], found[0][1] or None) if found else (None, None)


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def md_inline(text):
    """Markdown within a line. Escape first, then insert tags."""
    out = esc(text)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", out)
    # Only web, mail and relative targets become links: job_posting.md holds the
    # employer's text, and a javascript: link there would run in the page that
    # also talks to serve_dashboard's POST endpoints.
    out = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)",
                 lambda m: m.group(0) if re.match(r"(?i)\s*[a-z][a-z0-9+.-]*:", m.group(2))
                 and not re.match(r"(?i)\s*(https?|mailto|file):", m.group(2))
                 else '<a href="%s" target="_blank" rel="noopener">%s</a>' % (m.group(2), m.group(1)),
                 out)
    return out


EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def gmail_compose(text):
    """Gmail draft from an /outreach email.md: To, subject and text filled in.

    Expects "**To:** ..." and "**Subject:** ..." at the top; the text ends at the "---"
    line before the checklist. Without an address (a pitch through a form) "To" stays
    empty. Returns None if the text has no such head at all.
    """
    lines = text.splitlines()
    to, subject, start = [], "", 0
    for i, line in enumerate(lines):
        m = re.match(r"\*\*(To|Subject):\*\*\s*(.*)", line.strip())
        if m:
            if m.group(1) == "To":
                to = EMAIL_RE.findall(m.group(2))
            else:
                subject = m.group(2).strip()
            start = i + 1
    if not start:
        return None
    body = []
    for line in lines[start:]:
        if line.strip() == "---":
            break
        body.append(re.sub(r"\*\*([^*]+)\*\*", r"\1", line))
    params = {"view": "cm", "fs": "1", "to": ",".join(to), "su": subject,
              "body": "\n".join(body).strip() + "\n"}
    return "https://mail.google.com/mail/?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def md_to_html(text, shift=1, reflow=False):
    """Markdown -> HTML, kept small on purpose.

    `shift` moves the headings: on the overview the file's h1 becomes an h2, because the
    page has a heading already. A page of its own (interview prep) uses shift=0.

    `reflow` joins wrapped prose again. Only for running text such as the interview
    prep; a line starting with **Label:** stays a line of its own.

    Headings, lists, tables, code blocks, quotes, links: that is all /apply and /outcome
    write. Not a complete parser, and not meant to become one: a library would break the
    rule that this script runs on the system Python.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    out, i, n = [], 0, len(lines)
    boundary = r"^(#{1,6}\s|[-*+]\s|\d+[.)]\s|>|\||```)"
    while i < n:
        stripped = lines[i].strip()

        if stripped.startswith("```"):
            i += 1
            block = []
            while i < n and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            i += 1
            out.append("<pre>%s</pre>" % esc("\n".join(block)))
            continue

        if not stripped:
            i += 1
            continue

        if re.match(r"^(-{3,}|\*{3,}|_{3,})$", stripped):
            out.append("<hr>")
            i += 1
            continue

        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            # The file's h1 becomes the page's h2: the page has a heading already.
            level = min(len(m.group(1)) + shift, 6)
            out.append("<h%d>%s</h%d>" % (level, md_inline(m.group(2)), level))
            i += 1
            continue

        # Table: a head row only with a separator below it, otherwise it is prose.
        if stripped.startswith("|") and i + 1 < n and re.match(r"^\|[\s:|-]+\|$", lines[i + 1].strip()):
            head = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            body = []
            while i < n and lines[i].strip().startswith("|"):
                body.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            out.append("<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (
                "".join("<th>%s</th>" % md_inline(c) for c in head),
                "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % md_inline(c) for c in r)
                        for r in body)))
            continue

        if re.match(r"^(?:[-*+]|\d+[.)])\s+", stripped):
            tag = "ol" if re.match(r"^\d+[.)]\s+", stripped) else "ul"
            items = []
            while i < n:
                m2 = re.match(r"^(?:[-*+]|\d+[.)])\s+(.*)$", lines[i].strip())
                if m2:
                    items.append([m2.group(1)])
                    i += 1
                    continue
                # An indented line belongs to the item above it. Without this every
                # wrapped list item falls apart into an item and a loose paragraph.
                if items and lines[i][:1] in (" ", "\t") and lines[i].strip():
                    items[-1].append(lines[i].strip())
                    i += 1
                    continue
                break
            items = ["<li>%s</li>" % md_inline(" ".join(parts)) for parts in items]
            out.append("<%s>%s</%s>" % (tag, "".join(items), tag))
            continue

        if stripped.startswith(">"):
            quote = []
            while i < n and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append("<blockquote>%s</blockquote>" % md_inline(" ".join(quote)))
            continue

        # Paragraph. The first line is always consumed, otherwise the loop would spin
        # forever on a line that none of the rules above accepts.
        para = [stripped]
        i += 1
        while i < n and lines[i].strip() and not re.match(boundary, lines[i].strip()):
            para.append(lines[i].strip())
            i += 1
        # Line breaks inside a paragraph stay. Strict Markdown would join the lines, but
        # the head blocks of job ads ("Source:", "Location:", "Deadline:") have one line
        # each and want to be read that way.
        if reflow:
            html_para = md_inline(para[0])
            for line in para[1:]:
                html_para += ("<br>" if line.startswith("**") else " ") + md_inline(line)
            out.append("<p>%s</p>" % html_para)
        else:
            out.append("<p>%s</p>" % "<br>".join(md_inline(line) for line in para))

    return "".join(out)


def read_rows():
    """The tracker, or [] before the first application."""
    if not os.path.exists(CSV_PATH):
        return []
    with open(CSV_PATH, newline="", encoding="utf-8") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def read_seen():
    for path in SEEN_PATHS:
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    return json.load(fh).get("seen", {})
            except (ValueError, OSError):
                return {}
    return {}


def read_calendar(path=None):
    """Hand-kept application windows for the summer deadlines.

    If the file is missing or broken there are simply no windows; the page still builds.
    """
    try:
        with open(path or CALENDAR_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    return [w for w in data.get("windows", []) if isinstance(w, dict) and w.get("name")]


def summer_year():
    """The summer being searched for: from June on, the next one."""
    return TODAY.year + 1 if TODAY.month >= 6 else TODAY.year


def summer_name():
    return "%s %d" % (TRACK_LABEL["summer"], summer_year())
def job_track(job):
    return "summer" if job.get("track") == "summer" else "main"


def row_track(row, summer_urls):
    """Track of an application.

    The column `track` decides. If it is empty, an ad URL that seen_jobs.json lists as a
    summer find counts: a URL is an identity. Everything else is main; no guessing.
    """
    value = (row.get("track") or "").strip().lower()
    if value in TRACKS:
        return value
    if (row.get("source") or "").strip() in summer_urls:
        return "summer"
    return "main"


def needs_visa(location):
    """Is this one of the places listed under visa_flag_for in dashboard_config.json?"""
    location = (location or "").strip()
    if any(VISA_PLACES[p].search(location) for p in VISA_FLAG_FOR if p in VISA_PLACES):
        return True
    m = re.search(r", ([A-Z]{2})$", location)
    return bool("US" in VISA_FLAG_FOR and m and m.group(1) in US_STATES)


def summer_chips(job, summer_label):
    """What matters for a summer find: dates, place, visa, pay, summer check.

    The fields come from /scrape summer (dates, pay, location) and /rank summer
    (summer_gate, summer_note). A missing field means a missing chip.
    """
    out = ['<span class="chip summer">%s</span>' % esc(summer_label)]
    if job.get("kind") == "summer_school":
        out.append('<span class=chip>Summer School</span>')
    if job.get("dates"):
        out.append('<span class=chip>%s</span>' % esc(job["dates"]))
    location = job.get("location") or ""
    if location:
        out.append('<span class=chip>%s</span>' % esc(location[:48]))
    if needs_visa(location):
        out.append('<span class="chip soon">\u26a0 Visa needed</span>')
    pay = job.get("pay")
    if pay == "unpaid":
        out.append('<span class="chip soon">\u26a0 unpaid</span>')
    elif pay == "paid":
        out.append('<span class=chip>paid</span>')
    if job.get("cost"):
        out.append('<span class="chip soon" title="Your own cost, estimate">\U0001F4B6 %s</span>' % esc(job["cost"]))
    gate = job.get("summer_gate")
    if gate in ("FLAG", "FAIL"):
        out.append('<span class="chip %s" title="%s">Summer check: %s</span>'
                   % ("due" if gate == "FAIL" else "soon", esc(job.get("summer_note") or ""),
                      "failed" if gate == "FAIL" else "warning"))
    elif gate == "PASS":
        out.append('<span class=chip>Summer check ok</span>')
    return out


def month_key(text):
    """'2027-01' or '2027-01-31' -> (2027, 1); anything else -> None."""
    m = re.match(r"^(\d{4})-(\d{2})", (text or "").strip())
    if not m or not 1 <= int(m.group(2)) <= 12:
        return None
    return int(m.group(1)), int(m.group(2))


def timeline(records, jobs, calendar, summer_label):
    """Summer deadlines as a grid of months, from today to May of the internship summer.

    Summer internships have seasonal deadlines. Three sources: deadlines of the summer
    finds, deadlines of open summer applications, and the windows from
    job_scraper/summer_calendar.json. Only for the summer track (and "All").
    """
    start = (TODAY.year, TODAY.month)
    end = (summer_year(), 5)
    months = []
    y, m = start
    while (y, m) <= end:
        months.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    if not months:
        return ""
    col = {ym: i for i, ym in enumerate(months)}

    items = []  # (sort date, label, from month, to month, kind, href, title, bar text)
    for job in jobs:
        d = parse_date(job.get("deadline"))
        if job_track(job) != "summer" or not d or d < TODAY:
            continue
        items.append((d, "%s \u2014 %s" % (job.get("company") or "?", (job.get("title") or "")[:48]),
                      (d.year, d.month), (d.year, d.month), "job", job.get("url"),
                      "Deadline %s" % d.strftime("%d %b %Y"), d.strftime("%d %b")))
    for rec in records:
        d = parse_date(rec["row"].get("deadline"))
        if rec["track"] != "summer" or rec["group"] == "done" or not d or d < TODAY:
            continue
        items.append((d, "%s \u2014 %s" % (rec["row"].get("company") or "?", (rec["row"].get("role") or "")[:48]),
                      (d.year, d.month), (d.year, d.month), "app", "#" + rec["anchor"],
                      "Deadline %s \u00b7 %s" % (d.strftime("%d %b %Y"), rec["label"]), d.strftime("%d %b")))
    for w in calendar:
        closes = month_key(w.get("closes"))
        opens = month_key(w.get("opens")) or closes
        if not closes or closes < start or opens > end:
            continue
        exact = parse_date(w.get("closes"))
        sort_date = exact or dt.date(closes[0], closes[1], 28)
        # A bar of one month is narrow: only the date there; the period for windows.
        if month_key(w.get("opens")) and opens != closes:
            bar = "%s\u2013%s" % (MONTHS[opens[1] - 1], MONTHS[closes[1] - 1])
        else:
            bar = "to " + (exact.strftime("%d %b") if exact else MONTHS[closes[1] - 1])
        items.append((sort_date, w["name"], max(opens, start), min(closes, end), "window", w.get("url"),
                      w.get("note") or "", bar))
    items.sort(key=lambda it: it[0])

    p = ['<section class=tlsec data-track="summer">']
    p.append('<h2>Summer deadlines<span class=h2sub>Application windows for %s, until May</span></h2>' % esc(summer_label))
    p.append('<div class="card tlcard"><div class=tl style="--cols:%d">' % len(months))
    p.append('<div class=tlhead></div>')
    for (yy, mm) in months:
        p.append('<div class=tlm>%s<span>%02d</span></div>' % (MONTHS[mm - 1], yy % 100))
    for _, label, a, b, kind, href, title, bar in items:
        name = esc(label)
        if href and href.startswith("#"):
            name = '<a class=jump href="%s">%s</a>' % (esc(href), name)
        elif href:
            name = '<a href="%s" target="_blank" rel="noopener">%s</a>' % (esc(href), name)
        p.append('<div class="tll %s">%s</div>' % (kind, name))
        p.append('<div class="tlbar %s" style="grid-column:%d / %d" title="%s">%s</div>'
                 % (kind, col[a] + 2, col[b] + 3, esc(title), esc(bar)))
    p.append("</div>")
    if not items:
        p.append('<p class=empty>No summer deadlines yet. They come from <code>/scrape summer</code>, '
                 'summer applications in the tracker and <code>job_scraper/summer_calendar.json</code>.</p>')
    p.append('<p class=note>Windows from <code>job_scraper/summer_calendar.json</code> are '
             'estimates from past years \u2014 the published call decides.</p>')
    p.append("</div></section>")
    return "".join(p)


PREP_RE = re.compile(r"^interview_prep_(.+)\.md$")


def prep_label(stage):
    """interview_prep_first_interview.md -> 'Interview prep (first interview)'."""
    return "Interview prep (%s)" % stage.replace("_", " ").replace("-", " ").strip()


def render_prep_page(md_path, html_path):
    """Writes the interview prep as an HTML page of its own.

    The .md stays the source that /interview writes; the .html is generated on every run
    and never edited by hand. A page of its own instead of a dialog on the overview,
    because on the day you open it alone, read it on the phone or print it.
    """
    body = md_to_html(read_text(md_path), shift=0, reflow=True)
    title = "Interview prep"
    m = re.search(r"<h1>(.*?)</h1>", body)
    if m:
        title = re.sub(r"<[^>]+>", "", html.unescape(m.group(1))).strip() or title
    toc, used = [], set()

    def anchor(match):
        level, inner = match.group(1), match.group(2)
        slug = re.sub(r"[^a-z0-9]+", "-", re.sub(r"<[^>]+>", "", html.unescape(inner)).lower()).strip("-") or "section"
        base, k = slug, 2
        while slug in used:
            slug, k = "%s-%d" % (base, k), k + 1
        used.add(slug)
        if level == "2":
            toc.append('<a href="#%s">%s</a>' % (slug, inner))
        return '<h%s id="%s">%s</h%s>' % (level, slug, inner, level)

    body = re.sub(r"<h([12])>(.*?)</h\1>", anchor, body)
    back = urllib.parse.quote(os.path.relpath(DEFAULT_OUT, os.path.dirname(html_path)).replace(os.sep, "/"))
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="color-scheme" content="light dark">'
            '<title>%s</title><style>%s</style></head><body>'
            '<header class=nav><a href="%s">\u2190 Applications</a>'
            '<span>As of %s &middot; <button onclick="print()">Print</button></span></header>'
            '<div class=layout><nav class=toc>%s</nav><main class=prep>%s'
            '<p class=src>Generated from <code>%s</code>. Edit the .md; '
            '<code>tools/build_dashboard.py</code> rebuilds this page.</p></main></div>'
            '</body></html>') % (esc(title), PREP_CSS, back, TODAY.strftime("%d %b %Y"),
                                 "".join(toc), body, esc(os.path.basename(md_path)))
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write(page)


def render_preps(folder, name):
    """Renders all interview preps of a folder; newest first."""
    preps = []
    for fname in os.listdir(folder):
        m = PREP_RE.match(fname)
        if not m:
            continue
        md_path = os.path.join(folder, fname)
        html_name = fname[:-3] + ".html"
        try:
            render_prep_page(md_path, os.path.join(folder, html_name))
        except OSError:
            continue
        preps.append((os.path.getmtime(md_path), prep_label(m.group(1)),
                      os.path.join("documents", "applications", name, html_name)))
    return [(label, rel) for _, label, rel in sorted(preps, reverse=True)]


PRACTICE_RE = re.compile(r"^mock_(.+)\.html$")


def practice_pages(folder, name):
    """Practice pages from /interview (mock_<topic>.html): finished HTML, only linked.

    mock_data_exercise.html -> 'Practice (data exercise)'.
    """
    out = []
    for fname in sorted(os.listdir(folder)):
        m = PRACTICE_RE.match(fname)
        if m:
            out.append(("Practice (%s)" % m.group(1).replace("_", " ").replace("-", " ").strip(),
                        os.path.join("documents", "applications", name, fname)))
    return out


def scan_folders():
    """Folder name -> {'files': {label: relpath}, 'stage': str, 'result_date': str}"""
    out = {}
    if not os.path.isdir(APPS_DIR):
        return out
    for name in sorted(os.listdir(APPS_DIR)):
        folder = os.path.join(APPS_DIR, name)
        if not os.path.isdir(folder):
            continue
        files = {}
        for fname, label in DOC_LABELS:
            if os.path.exists(os.path.join(folder, fname)):
                files[label] = os.path.join("documents", "applications", name, fname)
        info = {"files": files, "stage": "", "result_date": "", "folder": name,
                "preps": render_preps(folder, name) + practice_pages(folder, name)}
        outcome = os.path.join(folder, "outcome.md")
        if os.path.exists(outcome):
            text = open(outcome, encoding="utf-8", errors="replace").read()
            for key in ("stage_reached", "result_date"):
                m = re.search(r"^%s:\s*\"?([^\"\n]*)\"?" % key, text, re.M)
                if m:
                    info["stage" if key == "stage_reached" else "result_date"] = m.group(1).strip()
        out[name] = info
    return out


def match_folder(row, folders):
    """Connects a CSV row with its archive folder."""
    for path_field in ("cv_file", "cover_letter_file"):
        value = row.get(path_field) or ""
        m = re.search(r"documents/applications/([^/]+)/", value)
        if m and m.group(1) in folders:
            return folders[m.group(1)]
    company, role = norm(row.get("company")), norm(row.get("role"))
    best, best_score = None, 0
    for name, info in folders.items():
        head = norm(name.split("_")[0])
        if not head or not company:
            continue
        # Prefix over the whole name, not over the first six letters: "northe" from
        # "Northern Alpha" also fits "Northern Beta", and then the application shows
        # another company's documents, including the wrong CV to send.
        if not (head.startswith(company) or company.startswith(head)):
            continue
        rest = norm(name)
        score = 1 + sum(1 for token in re.findall(r"[a-z]{4,}", role) if token in rest)
        # The first part of the name alone does not separate: "acme" fits every Acme
        # folder, and with equal roles the alphabetically first would win. A folder that
        # starts with the full company name is the one.
        if rest.startswith(company):
            score += 10
        if score > best_score:
            best, best_score = info, score
    return best


OUTBOX_DIR = os.path.join(ROOT, "outbox")
OUTBOX_KINDS = (("cv_file", "CV"), ("cover_letter_file", "Cover_Letter"))


def file_digest(path):
    with open(path, "rb") as fh:
        return hashlib.sha1(fh.read()).hexdigest()


def sync_outbox(rows, outdir=OUTBOX_DIR):
    """Keeps a copy of CV and letter named after the company in outbox/, per application.

    Speculative applications often share one general CV. If the dashboard linked that
    source, every card would open the same file, and while attaching it nobody could see
    whom it is for. The outbox copy carries the company name (<Your_Name>_CV_<Company>.pdf)
    and is what goes out.

    A copy belongs to a row if its company part fits the row's company (names given by
    hand too: Acme_Health_Innovation). Of several, the byte-identical one wins.

    Written only for drafts: a missing or outdated copy is made again from the source.
    For applications already sent, outbox/ holds what actually went out; that is linked
    and never overwritten.

    Returns {row index: {field: path relative to ROOT}}.
    """
    person = slugify(DEFAULT_NAME)
    existing = {}  # file name -> digest, computed when needed
    if os.path.isdir(outdir):
        for fname in os.listdir(outdir):
            if fname.lower().endswith(".pdf"):
                existing[fname] = None

    def digest_of(fname):
        if existing.get(fname) is None:
            existing[fname] = file_digest(os.path.join(outdir, fname))
        return existing[fname]

    def belongs(fname, prefix, company):
        """The company part of the file fits the row's company."""
        if not fname.startswith(prefix):
            return False
        part = fname[len(prefix):-4]
        if part == company or part.startswith(company + "_"):
            return True
        # A shorter name given by hand ("Acme_Health" for "Acme Health (Labs)"). Only
        # from two words on, otherwise CV_Uni would fit every row of that university.
        return "_" in part and company.startswith(part + "_")

    # (index, field, prefix, company, source, digest, draft, row)
    items = []
    for i, row in enumerate(rows):
        status = (row.get("status") or "").strip().lower()
        draft = STATUS_META.get(status, UNKNOWN)[1] == "open"
        company = slugify(row.get("company") or "")
        if not company:
            continue
        for field, kind in OUTBOX_KINDS:
            value = (row.get(field) or "").strip()
            if not re.search(r"\.(tex|pdf)$", value):
                continue
            src = os.path.join(ROOT, re.sub(r"\.tex$", ".pdf", value))
            if os.path.exists(src):
                items.append((i, field, "%s_%s_" % (person, kind), company, src,
                              file_digest(src), draft, row))

    # If two drafts for one company have different documents, the company name is not
    # enough; then the role is added.
    variants = collections.defaultdict(set)
    for _, _, prefix, company, _, digest, draft, _ in items:
        if draft:
            variants[prefix + company].add(digest)

    result = collections.defaultdict(dict)
    for i, field, prefix, company, src, digest, draft, row in items:
        stem = prefix + company
        candidates = sorted((f for f in existing if belongs(f, prefix, company)), key=len)
        same = [f for f in candidates if digest_of(f) == digest]
        if same:
            # The shortest name is the general one; the longer ones belong to variants.
            name = same[0]
        elif draft:
            name = stem
            if len(variants[stem]) > 1:
                name += "_" + "_".join(slugify(row.get("role") or "").split("_")[:3])
            name += ".pdf"
            os.makedirs(outdir, exist_ok=True)
            shutil.copy2(src, os.path.join(outdir, name))
            existing[name] = digest
        elif stem + ".pdf" in candidates:
            # Sent, and the source was compiled again since: the copy is what was sent.
            name = stem + ".pdf"
        elif len(candidates) == 1:
            name = candidates[0]
        else:
            continue
        result[i][field] = os.path.relpath(os.path.join(outdir, name), ROOT)
    return dict(result)


def open_jobs(seen, rows):
    """Scraped jobs worth a look that have no tracker row yet."""
    applied = [(norm(r.get("company")), norm(r.get("role")), role_words(r.get("role")))
               for r in rows if norm(r.get("company"))]
    # Where the tracker has the ad's URL, that alone decides. A URL is an identity, a
    # title is a description: one title can mean two jobs, and two titles the same one.
    # Not the URL string is compared but the ad behind it (ad_identity): the LinkedIn
    # copy of an ad you answered through another board counts as applied too.
    # Grouped fresh in memory, not only from the file: if a /scrape run forgot
    # `ad_identity.py sync`, the dashboard is still right. Nothing is written.
    ads, _ = ad_identity.compute_ad_ids(seen)
    for key, ad in ads.items():
        seen[key]["ad_id"] = ad
    covered = ad_identity.applied_ids(seen, rows)

    def same_company(recorded, company):
        """Same company: by prefix, not by substring.

        A substring confuses companies that share one word: "northern" from "Northern
        Alpha" is also part of "Great Northern". One name has to stand at the start
        of the other.
        """
        return recorded.startswith(company[:8]) or company.startswith(recorded[:8])

    def already_applied(company, title):
        """Same company AND the same role.

        Comparing the company alone would hide a second, different job at the same
        employer. This needs the ad's own title in the tracker, not a nickname; if the
        row has a URL in `source`, that decides first.

        Strict on purpose: equal, or one role completely contained in the other. Anything
        else is shown: a row too many costs a glance, a lost job costs the application.

        Plus a second, equally strict rule: all words of the tracker role are in the
        title. It copes with "Data Assistant Forecasting" against "Student
        Assistants for Forecasting across Disciplines". It applies only if the role
        has at least two words beyond "student", "assistant", "intern" and the like.
        """
        if not company:
            return False
        wanted = norm(title)
        title_words = role_words(title)
        for firm, role, words in applied:
            if not same_company(firm, company):
                continue
            if not role or not wanted:
                return True
            if wanted == role or wanted in role or role in wanted:
                return True
            if len(words - GENERIC_ROLE_WORDS) >= 2 and words <= title_words:
                return True
        return False

    out = []
    for job in seen.values():
        # "expired" is closed, "skipped" is decided: /scrape or you sorted the job out on
        # purpose (location, language, duplicate). A score does not change that.
        if job.get("status") in ("expired", "skipped"):
            continue
        bucket, _, score = job_fit(job)
        # Unranked "new" jobs stay visible, weak ones too: they still wait for /rank.
        # "unreachable" as well: /rank could not load the ad and tries again next time.
        # A ranked weak job is decided. Summer schools stay at any score: a short course
        # is always weak by the job framework.
        if (bucket not in ("high", "medium") and not (job.get("status") in ("new", "unreachable") and score is None)
                and job.get("kind") != "summer_school"):
            continue
        if ad_identity.is_applied(job, covered):
            continue
        if already_applied(norm(job.get("company")), job.get("title")):
            continue
        out.append(job)
    rank = {"high": 0, "medium": 1, "low": 2}

    def order(j):
        bucket, _, score = job_fit(j)
        posted = re.sub(r"\D", "", j.get("posted_date") or "")[:8] or "0"
        # Within a bucket by ranking score first; unranked ones after that, the most
        # recent date first.
        return (rank.get(bucket, 3), -(score if score is not None else -1),
                -int(posted), j.get("title") or "")
    out.sort(key=order)
    # One ad, one row: the same ad on three boards is one find, not three. The ranked
    # copy stays, otherwise the first one in the order.
    best = {}
    for job in out:
        ad = (job.get("ad_id") or job.get("listing_id")
              or ad_identity.listing_id(job.get("url")) or "entry:%d" % id(job))
        held = best.get(ad)
        if held is None or (rank_score(held) is None and rank_score(job) is not None):
            best[ad] = job
    keep = {id(j) for j in best.values()}
    return [j for j in out if id(j) in keep]


def load_manual_todos(path=None):
    """Reads todos.json: a list of {what, why, due, href, hint, track, done}.

    If the file is missing or broken there are simply no hand-kept to-dos; the dashboard
    must never fail on it. The path is read at call time so that tests can redirect it.
    """
    try:
        with open(path or TODOS_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    items = data.get("todos", []) if isinstance(data, dict) else data
    return [t for t in items if isinstance(t, dict) and t.get("what")]


def load_pending(path=None):
    """Tracker proposals of the mail check from gmail_sync/pending.json. If the file is
    missing or broken there are none, as in load_manual_todos."""
    try:
        with open(path or PENDING_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    items = data.get("proposals", []) if isinstance(data, dict) else []
    return [p for p in items if isinstance(p, dict) and p.get("company")]


def load_smart_state(path=None):
    try:
        with open(path or SMART_STATE_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_smart_status(path=None):
    """Status file of the button (logs/smart-update.status.json); {} if there is none."""
    return load_smart_state(path or SMART_STATUS_PATH)


def smart_runs(runs_path=None, changes_path=None, status_path=None):
    """All known mail check runs, newest first. The source is runs.jsonl, plus the last
    finished run from the status file if it is missing there, plus runs that only left
    traces in changes.jsonl. Each run carries its changes and whether it was undone."""
    runs = {}
    for r in smart_update_log.read_changes(runs_path or RUNS_PATH):
        if r.get("run"):
            runs[r["run"]] = dict(r)
    status = load_smart_status(status_path)
    if status.get("run") and status.get("finished") and status["run"] not in runs:
        runs[status["run"]] = dict(status, report=None)
    changes, undone = collections.defaultdict(list), set()
    for c in smart_update_log.read_changes(changes_path or CHANGES_PATH):
        if c.get("action") == "undo":
            undone.add(c.get("run"))
        elif c.get("run"):
            changes[c["run"]].append(c)
    for run in changes:
        runs.setdefault(run, {"run": run})
    out = []
    for run in sorted(runs, reverse=True):
        r = runs[run]
        r["changes"], r["undone"] = changes.get(run, []), run in undone
        out.append(r)
    return out


CHANGE_LABEL = {"add": "new", "update": "changed", "done": "done", "removed": "removed"}
FIELD_LABEL = {"what": "Title", "due": "Due", "done": "Status", "why": "Why", "hint": "Hint",
               "track": "Track", "kind": "Kind"}
DECISION = {"todo": "To-do", "proposal": "Tracker proposal", "known": "already in the tracker",
            "reply": "Reply owed", "none": "no action"}
# Gmail thread IDs are hex. Only then do they become a link: the IDs come from mail,
# that is untrusted input, and would otherwise land raw in a URL.
THREAD_RE = re.compile(r"^[0-9a-f]{8,32}$")
MAILCHECK_PAGE = "Mail-Check.html"


def trunc(text, n):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1] + "\u2026"


def run_when(run):
    """Run ID 20261022-120000 -> "Thu 22 Oct, 12:00"."""
    m = re.match(r"(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)", run or "")
    if not m:
        return run or ""
    d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return "%s %s, %s:%s" % (WEEKDAYS[d.weekday()], d.strftime("%d %b"), m.group(4), m.group(5))


def run_mails(r):
    """Number of emails read: from the mail report, else from the summary."""
    mails = (r.get("report") or {}).get("mails")
    if isinstance(mails, list):
        return len(mails)
    m = re.search(r"(\d+)\s+(?:new\s+)?e?mails", r.get("summary") or "")
    return int(m.group(1)) if m else None


def run_duration(r):
    try:
        secs = (dt.datetime.fromisoformat(r["finished"]) - dt.datetime.fromisoformat(r["started"])).seconds
    except (KeyError, TypeError, ValueError):
        return ""
    return "%d:%02d min" % (secs // 60, secs % 60)


def run_head(r, title):
    meta = [run_when(r.get("run"))]
    n = run_mails(r)
    if n is not None:
        meta.append("%d emails" % n)
    if r.get("effort"):
        meta.append("Opus " + r["effort"])
    if run_duration(r):
        meta.append(run_duration(r))
    badge = {True: '<span class=mcok>&#10003; ok</span>', False: '<span class=mcbad>Error</span>'}.get(r.get("ok"), "")
    if r.get("undone"):
        badge += '<span class=mcmeta><i>undone</i></span>'
    return ('<div class=mchead><h3>%s</h3><span class=mcmeta>%s</span>%s</div>'
            % (esc(title), " &middot; ".join(esc(x) for x in meta), badge))


def mail_href(thread):
    """Gmail address of a thread, empty for an invalid ID."""
    return "https://mail.google.com/mail/u/0/#all/%s" % thread if thread and THREAD_RE.match(str(thread)) else ""


def mail_link(thread):
    if thread and THREAD_RE.match(str(thread)):
        return (' <a class=mclink href="https://mail.google.com/mail/u/0/#all/%s" target=_blank '
                'rel=noopener>Email &#8599;</a>' % thread)
    return ""


def fmt_field(key, value):
    if key == "done":
        return "done" if value else "open"
    if value in (None, ""):
        return "\u2013"
    if key in ("due", "date"):
        m = re.match(r"(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d:\d\d))?", str(value))
        if m:
            return "%s %s%s" % (m.group(3), MONTHS[int(m.group(2)) - 1], " " + m.group(4) if m.group(4) else "")
    return trunc(value, 90)


def field_diff(key, old, new):
    """One field, before -> after. Long texts (mostly "why", which a run appends to) show
    only what was added instead of the same shortened start twice."""
    label = esc(FIELD_LABEL.get(key, key))
    if key in ("why", "hint") and old and new:
        old, new = str(old), str(new)
        if new.startswith(old):
            return "%s added: <b>%s</b>" % (label, esc(trunc(new[len(old):], 220)))
        return "%s new: <b>%s</b>" % (label, esc(trunc(new, 220)))
    return "%s: <s>%s</s> &rarr; <b>%s</b>" % (label, esc(fmt_field(key, old)), esc(fmt_field(key, new)))


def change_counts(changes):
    if not changes:
        return "No changes to to-dos or tracker."
    todo = collections.Counter(c.get("action") for c in changes if c.get("file") == "todos.json")
    props = sum(1 for c in changes if c.get("file") == "pending.json" and c.get("action") == "add")
    parts = []
    if todo:
        parts.append("To-dos: " + ", ".join("%d %s" % (todo[a], CHANGE_LABEL[a])
                                            for a in CHANGE_LABEL if todo[a]))
    parts.append("Tracker: %d %s" % (props, "proposal" if props == 1 else "proposals")
                 if props else "Tracker: nothing new")
    return " \u00b7 ".join(parts)


def change_item(c, full):
    """One change: chip, title, email link; for update/done before -> after. Short (card)
    only title and due date, full (Mail-Check) all fields plus the reason."""
    action, before, after = c.get("action"), c.get("before") or {}, c.get("after") or {}
    if c.get("file") == "pending.json":
        label, cls = ("Tracker proposal" if action == "add" else "Proposal settled"), "prop"
    else:
        label, cls = CHANGE_LABEL.get(action, action or ""), action
    out = ['<li><span class="chip ch-%s">%s</span> %s' % (esc(cls), esc(label), esc(trunc(c.get("what"), 140)))]
    if c.get("file") == "todos.json" and c.get("source") == "hand":
        out.append(' <span class=muted>(by hand)</span>')
    out.append(mail_link(c.get("mail")))
    if action in ("update", "done"):
        keys = [k for k in FIELD_LABEL if (k in before or k in after) and (full or k in ("what", "due"))]
        diff = [field_diff(k, before.get(k), after.get(k)) for k in keys]
        if diff:
            out.append("<br><span class=diff>%s</span>" % " &middot; ".join(diff))
    elif full and action == "add":
        why = trunc(c.get("reason"), 300)
        if after.get("due"):
            why += (" \u00b7 " if why else "") + "due " + fmt_field("due", after["due"])
        if why:
            out.append("<span class=mcwhy>%s</span>" % esc(why))
    return "".join(out) + "</li>"


def report_list(report):
    """The emails the run read (smart_state.last_report). Relevant ones open, skipped ones
    folded and counted by reason. Everything from mail is untrusted input: every text
    goes through esc(), links only through mail_link()."""
    mails = [m for m in ((report or {}).get("mails") or []) if isinstance(m, dict)][:100]
    if not mails:
        return ""
    relevant = [m for m in mails if m.get("decision") != "skip"]
    skipped = [m for m in mails if m.get("decision") == "skip"]
    rows = []
    for m in relevant:
        dec = m.get("decision") if m.get("decision") in DECISION else "none"
        note = trunc(m.get("note"), 160)
        rows.append('<li class=mrow><div><span class=mwho>%s</span><br><span class=mwhen>%s</span></div>'
                    '<div><span class=msub>%s</span>%s<span class="mdec d-%s">&rarr; %s%s</span></div></li>'
                    % (esc(trunc(m.get("from"), 80)), esc(fmt_field("date", m.get("date"))),
                       esc(trunc(m.get("subject"), 120)), mail_link(m.get("thread")), dec,
                       esc(DECISION[dec]), ": " + esc(note) if note else ""))
    if skipped:
        reasons = collections.Counter(trunc(m.get("note") or "other", 40) for m in skipped)
        groups = ", ".join("%s %d" % rn for rn in reasons.most_common())
        items = "".join('<li class=mskip>%s &middot; %s</li>' % (esc(trunc(m.get("from"), 60)),
                                                               esc(trunc(m.get("subject"), 100)))
                        for m in skipped)
        rows.append('<li><details><summary class=mskip>%d skipped &middot; %s</summary>'
                    '<ul class=mclist>%s</ul></details></li>' % (len(skipped), esc(groups), items))
    return ('<div class=mcsec><h4>Emails read (%d relevant &middot; %d skipped)</h4>'
            '<ul class=mclist>%s</ul></div>' % (len(relevant), len(skipped), "".join(rows)))


def proposal_item(p):
    """A waiting tracker proposal with its two buttons. "Looks right" records it through
    the server (tools/approve_pending.py) and is missing for offers; "Discuss in chat"
    opens the Claude session that made it. Both stay hidden until the page's script
    sees that the server is running."""
    mid = str(p.get("message_id") or "")
    what = smart_update_log._proposal_what(p)
    meta = " &middot; ".join(esc(x) for x in (p.get("signal"), fmt_field("date", p.get("date"))) if x)
    acts = ""
    if approve_pending.MESSAGE_RE.match(mid):
        if approve_pending.is_clickable(p):
            acts += ('<button class="mcact mcyes" type=button data-approve="%s" hidden '
                     'title="Record it in the tracker and outcome.md, without Claude">&#10003; looks right</button>' % mid)
        acts += ('<button class=mcact type=button data-chat="%s" hidden title="Opens a terminal with the '
                 'Claude chat that made this proposal">Discuss in chat</button>' % mid)
    return ('<li><span class="chip ch-prop">Proposal</span> %s <span class=muted>%s</span>%s'
            '<span class=mcacts>%s</span></li>' % (esc(what), meta, mail_link(p.get("thread_id")), acts))


def smart_panel(proposals, manual, runs, page=MAILCHECK_PAGE):
    """Short card above "Next up": the last run, what waits for approval or a reply, the
    changes of that run. Everything else is on Mail-Check.html."""
    replies = [t for t in manual if t.get("kind") == "reply" and not t.get("done")]
    last = runs[0] if runs else None
    if not (proposals or replies or last):
        return ""
    out = ['<div class="card mc">']
    if last:
        out.append(run_head(last, "Last mail check"))
    parts = []
    if proposals:
        names = ", ".join(sorted({p.get("company") for p in proposals}))
        parts.append('<b>%d %s for approval</b> (%s) &ndash; <code>/gmail-sync</code>'
                     % (len(proposals), "change waits" if len(proposals) == 1 else "changes wait",
                        esc(names)))
    if replies:
        parts.append("<b>%d %s for your reply</b>"
                     % (len(replies), "email waits" if len(replies) == 1 else "emails wait"))
    if parts:
        out.append('<p class=mcbanner>' + " &middot; ".join(parts) + "</p>")
    if proposals:
        out.append('<ul class="mclist mcprops">' + "".join(proposal_item(p) for p in proposals) + "</ul>")
    if last:
        if last.get("ok") is False:
            lines = (last.get("summary") or "").splitlines()
            out.append('<p class="mcline mcbad">%s</p>' % esc(trunc(lines[-1] if lines else
                                                                  "see logs/smart-update.log", 200)))
        out.append('<p class=mcline>%s</p>' % esc(change_counts(last["changes"])))
        if last["changes"]:
            out.append('<ul class=mclist>' + "".join(change_item(c, False) for c in last["changes"][:8]))
            if len(last["changes"]) > 8:
                out.append('<li class=muted>+%d more</li>' % (len(last["changes"]) - 8))
            out.append('</ul>')
        out.append('<a class=mcmore href="%s">All details, emails read and earlier runs &rarr;</a>'
                   % urllib.parse.quote(page))
    out.append("</div>")
    return "".join(out)


def run_body(r, latest):
    out = []
    lines = [l for l in (r.get("summary") or "").splitlines() if l.strip()]
    out.append('<div class=mcsec><h4>Report</h4>%s</div>' % (
        '<ul class=mcreport>' + "".join("<li>%s</li>" % esc(l) for l in lines) + '</ul>' if lines
        else '<p class=muted>No report stored for this run.</p>'))
    changes = r.get("changes") or []
    body = ('<ul class=mclist>' + "".join(change_item(c, True) for c in changes) + '</ul>' if changes
            else '<p class=muted>No changes to to-dos or tracker.</p>')
    if changes and not r.get("undone"):
        body += ('<p class=mcundo>Undo: <code>python3 tools/smart_update_log.py undo %s</code></p>'
                 % esc(r.get("run")))
    out.append('<div class=mcsec><h4>Changed (%d)</h4>%s</div>' % (len(changes), body))
    mails = report_list(r.get("report"))
    if mails:
        out.append(mails)
    elif latest:
        out.append('<div class=mcsec><h4>Emails read</h4><p class=muted>There is no email list '
                   'for this run.</p></div>')
    return "".join(out)


def mailcheck_page(runs, back="Applications.html", limit=20):
    """The page Mail-Check.html: every run with its report, all changes (before -> after)
    and the emails read. The latest open, older ones folded."""
    cards = []
    for i, r in enumerate(runs[:limit]):
        if i == 0:
            cards.append('<div class="card mc">%s%s</div>' % (run_head(r, "Last mail check"), run_body(r, True)))
        else:
            cards.append('<details class="card mc mcold"><summary>%s</summary>%s</details>'
                         % (run_head(r, "Run"), run_body(r, False)))
    if not cards:
        cards.append('<div class="card mc"><p class=muted>No run yet. Press &ldquo;Mail check&rdquo; '
                     'on the overview.</p></div>')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="color-scheme" content="light dark">'
            '<title>Mail check</title><style>%s</style></head><body>'
            '<header class=nav><div class=navin><a class=brand href="%s">&larr; Applications</a>'
            '<span class=navsub>Mail check &middot; as of %s</span></div></header>'
            '<main class=wrap><h1 class=hero>Mail check</h1>'
            '<p class=lede>What the mail check read and changed, run by run. It writes to-dos on its '
            'own, tracker changes only as a proposal for <code>/gmail-sync</code>.</p>'
            '%s</main></body></html>') % (CSS, urllib.parse.quote(back), dt.datetime.now().strftime("%d %b %Y, %H:%M"),
                                          "".join(cards))


def next_actions(records, jobs, manual=()):
    """Derives the suggested next steps from the current state.

    Computed fresh on every run, plus the hand-kept to-dos from todos.json (`manual`),
    which only disappear when "done": true is set there. Sorted by time (see todo_day);
    the priority only orders within a day and gives undated entries a day.
    """
    todo = []

    def add(prio, when, what, why, href=None, hint=None, track="main", due=None, time=None):
        todo.append({"prio": prio, "when": when, "what": what, "why": why, "href": href,
                     "hint": hint, "track": track, "due": due, "time": time})

    for item in manual:
        if item.get("done"):
            continue
        due, time = due_and_time(item.get("due"))
        time = time or item.get("time")
        days = (due - TODAY).days if due else None
        prio = 2 if days is None else (0 if days <= 1 else (1 if days <= 3 else 2))
        add(prio, when_text(due, time) if due else "open", item["what"], item.get("why") or "",
            item.get("href"), item.get("hint"),
            item.get("track") if item.get("track") in TRACKS else "main", due, time)
        todo[-1]["manual"] = True

    for rec in records:
        row, info, label = rec["row"], rec["info"], rec["label"]
        company = row.get("company") or "?"
        deadline = parse_date(row.get("deadline"))
        applied_on = parse_date(row.get("date"))
        # An anchor, not a folder link: a click should lead to the application on this
        # page, not into the file manager.
        href = "#" + rec["anchor"]
        trk = rec["track"]

        if rec["group"] == "done":
            continue

        if label == "Interview":
            preps = info.get("preps") or []
            # If the prep exists, the click leads straight into it.
            prep_href = link(preps[0][1]) if preps else href
            prep_hint = ("add to it: /interview %s" if preps else "/interview %s") % company
            day, time = next_appointment(row.get("notes"))
            if day:
                # The prep on the evening before, the interview on its day.
                at = "%s %s%s" % (WEEKDAYS[day.weekday()], day.strftime("%d %b"),
                                  " at %s" % time if time else "")
                if day > TODAY:
                    prep_day = day - dt.timedelta(days=1)
                    add(0, when_text(prep_day),
                        ("Go through your prep: %s" if preps else "Prepare interview: %s") % company,
                        "Interview on %s." % at, prep_href, prep_hint, track=trk, due=prep_day)
                    todo[-1]["keep"] = True
                add(0, when_text(day, time), "Interview: %s" % company,
                    "Interview on %s. Afterwards write down what was discussed." % at,
                    prep_href, "then: /outcome %s" % company, track=trk, due=day, time=time)
                todo[-1]["keep"] = todo[-1]["appointment"] = True
            else:
                add(1, "no date yet",
                    ("Interview: %s — open your prep" if preps else "Prepare interview: %s") % company,
                    "Invited, date still open. Fix the date first, then prepare.",
                    prep_href, prep_hint, track=trk)
                todo[-1]["keep"] = True
            continue

        if label == "Draft":
            docs = info.get("files", {})
            # /apply writes the row only once all documents exist. An empty
            # cover_letter_file therefore means "no letter wanted" (some portals take only
            # a CV), not "letter missing". Ready is whatever has a CV.
            cv_only = not (row.get("cover_letter_file") or "Cover letter" in docs)
            ready = bool("CV" in docs or row.get("cv_file"))
            finished = "The CV is ready (no cover letter needed)" if cv_only else "CV and cover letter are ready"
            if deadline and (deadline - TODAY).days <= 7:
                prio = 0 if (deadline - TODAY).days <= 2 else 1
                add(prio, when_text(deadline), "Send: %s" % company,
                    "Deadline %s — documents are ready in the folder." % deadline.strftime("%d %b %Y")
                    if ready else "Deadline %s — documents are not complete yet." % deadline.strftime("%d %b %Y"),
                    href, "then: /outcome %s" % company, track=trk, due=deadline)
            elif ready:
                add(2, "open", "Send: %s" % company,
                    "%s, the application has not gone out yet." % finished,
                    href, "then: /outcome %s" % company, track=trk)
            else:
                add(3, "open", "Finish documents: %s" % company,
                    "Draft started, documents are still missing.", href, "/apply", track=trk)
            continue

        if rec["status"] in WAITING_STATUSES:
            dates = [parse_date(s) for s in NOTE_DATE_RE.findall(row.get("notes") or "")]
            dates = [d for d in dates if d and d <= TODAY]
            since = max(dates) if dates else applied_on
            if since and (TODAY - since).days >= WAITING_FOLLOWUP_DAYS:
                contact = (row.get("contact_person") or "").strip()
                hint = "short email to %s" % contact if contact else "ask briefly"
                what = "a decision" if rec["status"] == "feedback" else "a reply"
                add(2, "for %d days" % (TODAY - since).days, "Follow up: %s" % company,
                    "Waiting since %s for %s." % (since.strftime("%d %b %Y"), what), href,
                    hint, track=trk)
            continue

        if label == "Sent":
            # The wait starts again from the last follow-up; after two it is time to close.
            count, last = tracker_actions.followups(row.get("notes"))
            since = max((d for d in (applied_on, parse_date(last)) if d), default=None)
            if since and (TODAY - since).days >= FOLLOWUP_DAYS[trk] and count >= 2:
                add(2, "for %d days" % (TODAY - since).days, "Record the outcome: %s" % company,
                    "Followed up twice, no reply since %s." % since.strftime("%d %b %Y"), href,
                    "/outcome %s" % company, track=trk)
            elif since and (TODAY - since).days >= FOLLOWUP_DAYS[trk]:
                contact = (row.get("contact_person") or "").strip()
                # Without a contact person (portal application) there is nobody to write to.
                hint = "short email to %s" % contact if contact else "check the status in the portal"
                add(2, "for %d days" % (TODAY - since).days, "Follow up: %s" % company,
                    "No reply since %s." % since.strftime("%d %b %Y"), href,
                    hint, track=trk)
            continue

    # The six best finds per track: otherwise thirty summer finds push the main search
    # off the list, or the other way round.
    for trk in TRACKS:
        scrape = "/scrape summer" if trk == "summer" else "/scrape"
        rank = "/rank summer" if trk == "summer" else "/rank"
        for job in [j for j in jobs if job_track(j) == trk][:6]:
            deadline = parse_date(job.get("deadline"))
            bucket, label, score = job_fit(job)
            name = "%s — %s" % (job.get("company") or "?", (job.get("title") or "")[:60])
            if bucket == "high" and score is not None:
                add(1 if deadline and (deadline - TODAY).days <= 10 else 2,
                    when_text(deadline) if deadline else "new",
                    "Apply: " + name,
                    "%s in the ranking, no application yet." % label,
                    job.get("url"), "/apply <URL>", track=trk, due=deadline)
            elif bucket == "high":
                add(2, when_text(deadline) if deadline else "new",
                    "Check: " + name,
                    "Strong by the quick check of the last %s, not ranked yet." % scrape,
                    job.get("url"), rank, track=trk)
            elif deadline and (deadline - TODAY).days <= 10:
                add(3, when_text(deadline),
                    "Decide: " + name,
                    "%s, Deadline %s." % (label if score is not None else "Moderate fit by the quick check",
                                          deadline.strftime("%d %b %Y")),
                    job.get("url"), rank, track=trk, due=deadline)

    for t in todo:
        t["day"] = todo_day(t)
    # First the day, then fixed times (an interview at 12:15 before anything that is
    # only due "tomorrow"), then the priority.
    todo.sort(key=lambda t: (t["day"], t["time"] or "99:99", t["prio"], t["what"]))
    return todo


# Without a date an entry gets a day from its priority: an open interview date is more
# urgent than a find without a deadline, but never more urgent than something really due
# tomorrow. From priority 2 on it lands behind everything due this week.
UNDATED_DAY = {0: 2, 1: 4, 2: 8, 3: 14}
TODO_GROUPS = [(0, "Today"), (1, "Tomorrow"), (7, "Next 7 days"), (None, "Later and undated")]


def todo_day(t):
    """Days until due; overdue is negative, undated by priority."""
    if t.get("due"):
        return (t["due"] - TODAY).days
    return UNDATED_DAY.get(t["prio"], 14)


DEADLINE_PREFIXES = ("Send:", "Apply:", "Decide:")


def week_preview(actions, days=7):
    """The next days as a calendar strip above the to-do list.

    Fixed appointments and deadlines are coloured chips (a click opens them), everything
    else dots in the colour of their urgency. A click on the day filters the list below.
    """
    out = ['<div class=calwrap><div class=cal data-today="%s">' % TODAY.isoformat()]
    for i in range(days):
        d = TODAY + dt.timedelta(days=i)
        due = [a for a in actions if a.get("due") == d]
        chips = sorted((a for a in due if a.get("time") or a["what"].startswith(DEADLINE_PREFIXES)),
                       key=lambda a: a.get("time") or "99:99")
        dots = [a for a in due if a not in chips]
        cls = ["cday"]
        if i == 0:
            cls.append("today")
        if d.weekday() >= 5:
            cls.append("wkend")
        if due:
            cls.append("has")
        name = "Today" if i == 0 else ("Tomorrow" if i == 1 else WEEKDAYS[d.weekday()])
        month = MONTHS[d.month - 1] if i == 0 or d.day == 1 else ""
        # What a day shows depends on the chosen track; the JS sets that.
        attrs = ' data-day="%s" aria-label="To-dos on %s"' % (d.isoformat(), d.strftime("%d %b"))
        out.append('<div class="%s"%s><div class=cdh><span class=cwd>%s</span>'
                   '<span class=cnum>%d</span><span class=cmon>%s</span></div>'
                   % (" ".join(cls), attrs, name, d.day, month))
        for a in chips:
            if a.get("appointment"):
                kind, label = "int", a["what"].replace("Interview: ", "")
            elif a.get("time"):
                kind, label = "appt", a["what"]
            else:
                kind, label = "dl", "Deadline · " + a["what"].split(":", 1)[1].split("—")[0].strip()
            tm = "<b>%s</b>" % esc(a["time"]) if a.get("time") else ""
            href = a.get("href")
            tag, extra = ("a", ' href="%s"%s' % (esc(href), "" if str(href).startswith("#")
                                                  else ' target="_blank" rel="noopener"')) if href else ("span", "")
            out.append('<%s class="cev %s" data-track="%s" title="%s"%s>%s<span>%s</span></%s>'
                       % (tag, kind, a["track"], esc(a["what"]), extra, tm, esc(label), tag))
        if dots:
            out.append('<div class=cdots>')
            for a in dots:
                heat = "hot" if a["day"] <= 1 else ("warm" if a["day"] <= 3 else "")
                out.append('<i class="%s" data-track="%s" title="%s"></i>' % (heat, a["track"], esc(a["what"])))
            out.append('<span>%d To-do%s</span></div>' % (len(dots), "" if len(dots) == 1 else "s"))
        # Empty days stay clickable and say so instead of looking disabled.
        out.append('<div class=cfree%s>free</div>' % (" hidden" if due else ""))
        out.append("</div>")
    out.append("</div></div>")
    return "".join(out)


def todo_soon(t):
    """Always visible: due within the next seven days, or an interview."""
    return t["day"] <= 7 or bool(t.get("keep"))


def todo_group(t):
    for limit, name in TODO_GROUPS:
        if limit is None or t["day"] <= limit:
            return name


# Weekly goal for "Your rhythm"; set your own in dashboard_config.json.
WEEKLY_GOAL = CONFIG["weekly_goal"]
# The heatmap shows at least this many weeks (or it is a postage stamp) and at most this
# many (or it gets wider than the card).
HEAT_WEEKS = (16, 26)


def sent_days(records):
    """Applications sent per day. Sent means, as on the tile: everything except drafts."""
    days = collections.Counter()
    for rec in records:
        d = parse_date(rec["row"].get("date"))
        if rec["label"] != "Draft" and d and d <= TODAY:
            days[d] += 1
    return days


def streaks(per_week, this_monday):
    """(current streak, record): weeks in a row with at least one application.

    A current week without one does not break the streak yet, because it is not over;
    then the streak counts up to last week.
    """
    week = dt.timedelta(days=7)
    start = this_monday if per_week.get(this_monday) else this_monday - week
    current = 0
    while per_week.get(start - current * week):
        current += 1
    best = run = 0
    w = min(per_week) if per_week else this_monday
    while w <= this_monday:
        run = run + 1 if per_week.get(w) else 0
        best = max(best, run)
        w += week
    return current, best


def heatmap(days, monday):
    """Activity as one box per day, weeks as columns (as on GitHub), inline SVG."""
    week = dt.timedelta(days=7)
    first = min(days) if days else TODAY
    n = (monday - (first - dt.timedelta(days=first.weekday()))).days // 7 + 1
    n = max(HEAT_WEEKS[0], min(HEAT_WEEKS[1], n))
    start = monday - (n - 1) * week
    step, cell, left, top = 18, 14, 24, 16
    width, height = left + n * step, top + 7 * step
    total = sum(c for d, c in days.items() if d >= start)
    p = ['<svg class=heatmap viewBox="0 0 %d %d" width=%d height=%d role=img aria-label="%d applications '
         'in the last %d weeks">' % (width, height, width, height, total, n)]
    for j in (0, 2, 4):
        p.append('<text x=0 y=%d>%s</text>' % (top + j * step + 10, WEEKDAYS[j]))
    for i in range(n):
        mon = start + i * week
        sunday = mon + dt.timedelta(days=6)
        # Month name above the week that contains the 1st, so the names never crowd.
        if sunday.day <= 7:
            p.append('<text x=%d y=10>%s</text>' % (left + i * step, MONTHS[sunday.month - 1]))
        for j in range(7):
            d = mon + dt.timedelta(days=j)
            if d > TODAY:
                break
            c = days.get(d, 0)
            level = 0 if not c else 1 if c == 1 else 2 if c == 2 else 3 if c <= 4 else 4
            p.append('<rect class="h%d%s" x=%d y=%d width=%d height=%d rx=3><title>%s %s: %s</title></rect>'
                     % (level, " today" if d == TODAY else "", left + i * step, top + j * step, cell, cell,
                        WEEKDAYS[j], d.strftime("%d %b"),
                        "%d sent" % c if c else "nothing sent"))
    p.append("</svg>")
    p.append('<div class=hlegend>less%smore</div>' % "".join('<i class=h%d></i>' % k for k in range(5)))
    return "".join(p)


def rhythm(records):
    """Weekly goal, streak and heatmap over both searches, computed from the `date` column.

    None of it is kept by hand: record an application as sent with /outcome and it shows
    up here at the next rebuild.
    """
    days = sent_days(records)
    monday = TODAY - dt.timedelta(days=TODAY.weekday())
    per_week = collections.Counter()
    for d, c in days.items():
        per_week[d - dt.timedelta(days=d.weekday())] += c
    this_week = per_week.get(monday, 0)
    current, best = streaks(per_week, monday)

    if this_week >= WEEKLY_GOAL:
        goal_note = '<div class="gs ok">✓ Weekly goal reached</div>'
    else:
        goal_note = '<div class=gs>%d more to the weekly goal</div>' % (WEEKLY_GOAL - this_week)
    if current and this_week:
        streak_note = "Weeks in a row with at least one application"
    elif current:
        streak_note = "None yet this week; one keeps the streak."
    else:
        streak_note = "One application this week starts a new streak."
    if best > current:
        streak_note += " Record: %d." % best

    p = ['<h2>Your rhythm<span class=h2sub>%d sent in total</span></h2>' % sum(days.values())]
    p.append('<div class="card rhythm">')
    p.append('<div><div class=gl>This week</div><div class=gn><b>%d</b>of %d</div>'
             '<div class=prog><i style="width:%.0f%%"></i></div>%s</div>'
             % (this_week, WEEKLY_GOAL, min(100.0, 100.0 * this_week / WEEKLY_GOAL), goal_note))
    p.append('<div><div class=gl>Streak</div><div class=gn><b class=grad>%d</b>%s</div><div class=gs>%s</div></div>'
             % (current, "week" if current == 1 else "weeks", esc(streak_note)))
    p.append('<div class=heat>%s</div>' % heatmap(days, monday))
    p.append("</div>")
    return "".join(p)


# Pipeline: the open applications as a flow from left to right, the closed ones collected
# in the footer. Every open status belongs to exactly one stage; the stage takes over the
# tone of its statuses.
PIPELINE = (
    ("In progress",       "Documents ready, not sent yet",      ("drafted",)),
    ("Waiting for reply", "Application or answer is out",       ("applied", "waiting")),
    ("Interview planned", "Date fixed or being arranged",       ("interview",)),
    ("Waiting for decision", "Interview held, decision open",   ("feedback",)),
    ("Offer · hired",     "Won",                                ("offer", "hired")),
)


def pipeline(recs):
    """Pipeline card for one view: stages with count, share and companies.

    All companies are in the HTML, newest first; the script cuts to two lines and shows
    the rest as "+N" (without a script the CSS cuts after two lines).
    """
    stages = []
    for title, sub, statuses in PIPELINE:
        items = [r for r in recs if r["status"] in statuses]
        items.sort(key=lambda r: parse_date(r["row"].get("date")) or dt.date.min, reverse=True)
        stages.append((title, sub, STATUS_META[statuses[0]][2], items))
    active = sum(len(s[3]) for s in stages)
    closed = collections.Counter(r["status"] for r in recs if r["group"] == "done")

    p = ['<div class="card pipe"><div class=pflow>']
    for i, (title, sub, tone, items) in enumerate(stages):
        if i:
            p.append('<div class=parrow aria-hidden=true><svg viewBox="0 0 12 20" width=8 height=14>'
                     '<path d="M2 2l8 8-8 8"/></svg></div>')
        chips = "".join(
            '<a class="pchip jump" href="#%s">%s%s</a>'
            % (r["anchor"], esc(r["row"].get("company") or "?"),
               '<em>Summer</em>' if r["track"] == "summer" else "")
            for r in items)
        share = 100.0 * len(items) / active if active else 0
        p.append('<div class="pnode%s" style="--c:var(--st-%s)"><div class=ptop><span class=pdot></span>'
                 '<span class=ptitle>%s</span></div><div class=pn>%d</div><div class=psub>%s</div>'
                 '<div class=pbar><i style="width:%.1f%%"></i></div>'
                 '<div class=pchips>%s<span class="pchip more" hidden></span></div></div>'
                 % (" zero" if not items else "", tone, esc(title), len(items), esc(sub), share, chips))
    p.append('</div><div class=pfoot><span><b>%d</b> open</span><span><b>%d</b> closed</span>'
             % (active, sum(closed.values())))
    for status, n in closed.most_common():
        label, _, tone = STATUS_META.get(status, UNKNOWN)
        p.append('<span class=pcl><i style="background:var(--st-%s)"></i>%s &middot; %d</span>'
                 % (tone, esc(label), n))
    p.append("</div></div>")
    return "".join(p)


def status_block(recs, view):
    """Pipeline for one view (all / main / summer).

    All three variants are in the page; the script shows the one for the chosen track.
    So the page works without a server and without computing in the browser.
    """
    return '<div class=view data-view="%s">%s</div>' % (view, pipeline(recs))


def company_words(text):
    """Words of a company name, Danish letters folded ("Møller" = "Moller")."""
    text = (text or "").lower().translate(str.maketrans({"ø": "o", "æ": "ae", "å": "a"}))
    return {w for w in re.findall(r"[a-z0-9]+", text) if len(w) >= 4}


def scrape_groups(batch):
    """The entries of one run, bundled into ads.

    ad_identity bundles by ad ID; the same job under two company names ("Acme" and "Acme
    Denmark A/S") or on three boards with IDs of their own stays separate there. Within
    one run it is therefore also enough to share the title and a word of the company
    name. The title alone is not: many companies look for a "Student Assistant".
    """
    groups = []
    for job in batch:
        ad = job.get("ad_id")
        title, words = norm(job.get("title")), company_words(job.get("company"))
        for g in groups:
            if (ad and ad in g["ads"]) or (title == g["title"] and words & g["words"]):
                g["jobs"].append(job)
                g["ads"].add(ad)
                break
        else:
            groups.append({"title": title, "words": words, "ads": {ad}, "jobs": [job]})
    return [g["jobs"] for g in groups]


SCRAPE_SHOWN = 6
# Older than this and without an open deadline: hardly relevant any more. Only hidden,
# never deleted; a filter brings them back. Summer internships are advertised months
# ahead and stay open without a deadline, hence longer.
MAX_AGE = CONFIG["max_age_days"]
MAX_AGE_DAYS = MAX_AGE["main"]
SCRAPES_PAGE = "Scrapes.html"
DIMENSIONS = (("technical", "Technical"), ("experience", "Experience"), ("behavioral", "Working style"),
              ("career", "Career"))
GATES = (("location_verdict", "Location", None), ("language_gate", "Language", "language_note"),
         ("summer_gate", "Summer", "summer_note"))
GATE_MARK = {"PASS": ("✓", "ok"), "FLAG": ("⚠", "warn"), "FAIL": ("✕", "bad")}
STATE_LABEL = {"new": "not ranked yet", "ranked": "ranked", "skipped": "skipped",
               "expired": "expired", "weak": "weak fit", "applied": "applied"}


def ago_text(d):
    days = (TODAY - d).days
    return "today" if days == 0 else ("yesterday" if days == 1 else "%d days ago" % days)


def ad_view(g, open_ids, keyof):
    """What a row shows about an ad, taken from all its copies.

    The copy that is also listed under "Jobs found" represents it, else the ranked one,
    else the first. Skipping and restoring always act on the whole ad, that is on all
    keys of the group."""
    shown = [j for j in g if id(j) in open_ids]
    rep = (shown or [j for j in g if rank_score(j) is not None] or g)[0]
    bucket, label, score = job_fit(rep)
    statuses = {j.get("status") for j in g}
    if shown:
        state = "ranked" if score is not None else "new"
    elif statuses <= {"skipped"}:
        state = "skipped"
    elif statuses <= {"skipped", "expired"}:
        state = "expired"
    elif score is not None and bucket == "low":
        state = "weak"
    else:
        state = "applied"
    posted = min([d for d in (parse_date(j.get("posted_date")) for j in g) if d], default=None)
    deadline = min([d for d in (parse_date(j.get("deadline")) for j in g) if d], default=None)
    portals = []
    for j in g:
        name = (j.get("portal") or "").replace("-search", "") or "ad"
        if j.get("url") and name not in [n for n, _ in portals]:
            portals.append((name, j["url"]))
    reason = next((j.get("skip_reason") for j in g if j.get("skip_reason")), "")
    # Age from publication, else from the first scrape. An open deadline beats the age.
    since = posted or min([d for d in (parse_date(j.get("first_seen")) for j in g) if d], default=None)
    age = (TODAY - since).days if since else None
    stale = age is not None and age > MAX_AGE[job_track(rep)] and not (deadline and deadline >= TODAY)
    checked = max([d for d in (parse_date(j.get("deadline_checked")) for j in g) if d], default=None)
    return {"age": age, "stale": stale, "checked": checked, "rep": rep, "key": keyof[id(rep)], "keys": [keyof[id(j)] for j in g], "state": state,
            "bucket": bucket, "label": label, "score": score, "posted": posted, "deadline": deadline,
            "portals": portals, "reason": reason, "track": job_track(rep),
            "good": state == "new" and rep.get("fit") in ("high", "medium") and not stale}


def ad_actions(v):
    """Buttons of a row. Hidden until the script sees that the server is running."""
    b = []
    keys = esc(" ".join(v["keys"]))
    if v["state"] == "new":
        b.append('<button class="act ai" data-act=rank data-keys="%s" title="/rank with Sonnet: score from the '
                 'whole ad">Score</button>' % esc(v["key"]))
    if v["state"] in ("ranked", "weak") and v["score"] is not None:
        # The better the fit, the more inviting the button; with a weak fit it stays, but
        # restrained: the decision is yours.
        tier = score_tier(v["score"])
        word = "Draft application" if tier in ("top", "good") else "Draft anyway"
        b.append('<button class="act apply %s" data-act=apply data-keys="%s" title="/apply with Opus: fit check, '
                 'CV, cover letter, checks, outbox. Sends nothing.">%s</button>'
                 % ("elite" if v["score"] >= 80 else tier, esc(v["key"]), word))
    if v["state"] in ("new", "ranked", "weak"):
        b.append('<button class=act data-act=skip data-keys="%s">Not interested</button>' % keys)
    if v["state"] == "skipped":
        b.append('<button class=act data-act=unskip data-keys="%s">Restore</button>' % keys)
    return '<div class=acts hidden>%s</div>' % "".join(b) if b else ""


def deadline_chip(d, checked=None):
    """The deadline, always visible, with days left. If there is none, that is said too:
    many portals give none."""
    if not d:
        if checked:
            return ('<span class="chip nodl" title="Checked on %s, no deadline found on the employer page either">'
                    'no deadline &middot; checked</span>' % checked.strftime("%d %b"))
        return '<span class="chip nodl" title="The ad states no deadline">no deadline</span>'
    delta = (d - TODAY).days
    if delta < 0:
        return '<span class="chip due">Deadline passed %s</span>' % d.strftime("%d %b")
    when = "today" if delta == 0 else ("tomorrow" if delta == 1 else "in %d days" % delta)
    cls = "hot" if delta <= 3 else ("soon" if delta <= 7 else "")
    return '<span class="chip %s" title="Application deadline">Deadline %s &middot; %s</span>' % (cls, d.strftime("%d %b"), when)


def ad_row(v, why=False, stage=None):
    """One row per ad: fit dot, company and title, age, deadline, portals, buttons."""
    rep = v["rep"]
    fit = FIT_META[v["bucket"]]
    meta = [v["label"]]
    if v["state"] not in ("new", "ranked"):
        meta.append(STATE_LABEL[v["state"]])
    if v["stale"]:
        meta.append("⏳ %d days old" % v["age"])
    elif v["posted"]:
        meta.append("published " + ago_text(v["posted"]))
    if v["reason"] and v["state"] == "skipped":
        meta.append(v["reason"])
    chips = []
    d = v["deadline"]
    if v["state"] in ("new", "ranked", "weak"):
        chips.append(deadline_chip(d, v["checked"]))
    chips.extend('<a class=chip href="%s" target="_blank" rel="noopener">%s &#8599;</a>' % (esc(u), esc(n))
                 for n, u in v["portals"])
    extra = fit_detail(rep, compact=True) if why and v["score"] is not None else ""
    # For filters and sorting on the scrapes page: stage, source, fit, score, dates, search text.
    text = " ".join(str(x or "") for x in (rep.get("company"), rep.get("title"), rep.get("place"),
                                            rep.get("location"), v["reason"])).lower()
    attrs = ('data-stale=%d data-stage=%s data-src=job data-fit=%s data-score="%s" data-posted="%s" data-deadline="%s" '
             'data-text="%s"' % (1 if v["stale"] else 0, stage or "", v["bucket"], "" if v["score"] is None else round(v["score"]),
                                v["posted"].isoformat() if v["posted"] else "",
                                d.isoformat() if d else "", esc(text)))
    return ('<li data-row data-track="%s" data-name="%s" %s><span class=sdot style="background:%s"></span>'
            '<div class=smain><div class=stitle><b>%s</b> &middot; %s</div><div class=smeta>%s</div>%s</div>'
            '<div class=chips>%s</div>%s</li>'
            % (v["track"], esc(rep.get("company")), attrs, fit[1], esc(rep.get("company")), esc(rep.get("title")),
               " &middot; ".join(esc(m) for m in meta), extra, "".join(chips), ad_actions(v)))


def maps_link(job):
    """Google Maps search for the workplace: company plus place from /rank or /scrape."""
    place = job.get("place") or (job.get("location") if job.get("location") not in ("PASS", "FAIL", "FLAG")
                                 else "") or ""
    query = ", ".join(x for x in (job.get("company"), place) if x)
    return ('<a class="gate place" href="https://www.google.com/maps/search/?api=1&amp;query=%s" target="_blank" '
            'rel="noopener" title="Search in Google Maps">&#128205; %s</a>'
            % (urllib.parse.quote(query), esc(place or "Map")))


def fit_detail(job, compact=False):
    """Why a job is ranked the way it is, in colour: score, the four dimensions as quiet
    pills next to the overall ring, the gates with check, warning or cross, the place with
    a map link, then strengths and gaps. Older rankings may lack the dimensions."""
    score = rank_score(job)
    if score is None:
        return ""
    p = ['<div class="fitd%s">' % (" compact" if compact else "")]
    if not compact:
        bucket, label, _ = job_fit(job)
        p.append('<div class=fithead>%s<div><b>%s</b> &middot; %s<div class=smeta>%s</div></div></div>'
                 % (ring(score, "low" if bucket == "low" else None), esc(job.get("company")),
                    esc(job.get("title")), esc(label)))
    dims = job.get("rank_scores") if isinstance(job.get("rank_scores"), dict) else {}
    if dims:
        p.append("<div class=dims>%s<div class=dpills>" % (ring(score) if compact else ""))
        for key, word in DIMENSIONS:
            if key in dims:
                n = max(0, min(100, int(dims[key])))
                p.append('<span class=dim style="--c:var(--s-%s)"><span>%s</span>%d</span>' % (score_tier(n), word, n))
        p.append("</div></div>")
    gates, notes = [], []
    for key, word, note in GATES:
        verdict = job.get(key) or (job.get("location") if key == "location_verdict" and
                                   job.get("location") in GATE_MARK else None)
        if verdict not in GATE_MARK:
            continue
        mark, cls = GATE_MARK[verdict]
        gates.append('<span class="gate %s">%s %s</span>' % (cls, mark, word))
        if note and verdict != "PASS" and job.get(note):
            notes.append('<li class=gn>%s %s</li>' % (mark, esc(job[note])))
    gates.append(maps_link(job))
    p.append('<div class=gates>%s</div>' % "".join(gates))
    items = []
    for key, cls in (("strengths", "gs"), ("gaps", "gg")):
        vals = job.get(key) if isinstance(job.get(key), list) else []
        for val in (vals[:1] if compact else vals):
            if str(val).strip():
                items.append('<li class=%s>%s</li>' % (cls, esc(val)))
    if items or notes:
        p.append('<ul class=why>%s</ul>' % "".join(items + ([] if compact else notes)))
    p.append("</div>")
    return "".join(p)


def newest_first(views):
    """Most recent publication first; undated at the end. With several portals the
    earliest date counts: that is how old the ad really is."""
    return sorted(views, key=lambda v: (v["posted"] is None, -(v["posted"].toordinal() if v["posted"] else 0)))


def deadline_button(views, track, summer_label):
    """One Haiku run that looks up open ads without a deadline. What was checked within the
    last 14 days stays out."""
    todo = [v for v in views if v["track"] == track and v["state"] in ("new", "ranked", "weak")
            and not v["deadline"] and not (v["checked"] and (TODAY - v["checked"]).days < 14)]
    if not todo:
        return ""
    return ('<div class=acts hidden><button class="act ai" data-act=deadlines data-track=%s data-keys="%s" '
            'title="Haiku opens every ad: still open? Deadline? Closed ones are marked as expired.">'
            'Find deadlines%s (%d)</button></div>'
            % (track, esc(" ".join(v["key"] for v in todo)), " · " + summer_label if track == "summer" else "", len(todo)))


def rank_all_button(views, label="Score all good"):
    """One Sonnet run for all unranked ads with quick check strong/medium, per track."""
    good = [v for v in views if v["good"]]
    if not good:
        return ""
    return ('<div class=acts hidden><button class="act ai" data-act=rank data-keys="%s" title="/rank with Sonnet, '
            'one run for all">%s (%d)</button></div>' % (esc(" ".join(v["key"] for v in good)), esc(label), len(good)))


def last_scrape(seen, jobs):
    """Widget "Last scrape": what the latest run per track found.

    The list "Jobs found" is at the end of the page and sorts by fit. This shows only the
    last run, at the top, one row per ad, most recent publication first; what was sorted
    out is folded, with reason and link. "Open" means: also listed under "Jobs found".
    """
    open_ids = {id(j) for j in jobs}
    keyof = {id(v): k for k, v in seen.items()}
    out = []
    for trk in TRACKS:
        mine = [j for j in seen.values() if job_track(j) == trk and parse_date(j.get("first_seen"))]
        if not mine:
            continue
        last = max(parse_date(j["first_seen"]) for j in mine)
        batch = [j for j in mine if parse_date(j["first_seen"]) == last]
        views = [ad_view(g, open_ids, keyof) for g in scrape_groups(batch)]
        fresh = newest_first([v for v in views if v["state"] in ("new", "ranked") and not v["stale"]])
        old = newest_first([v for v in views if v["state"] in ("new", "ranked") and v["stale"]])
        rest = [v for v in views if v["state"] not in ("new", "ranked")]
        label = summer_name() if trk == "summer" else TRACK_LABEL["main"]
        p = ['<section class="card scrape" data-track="%s">' % trk]
        p.append('<div class=schead><div><h3>Last scrape &middot; %s</h3><p class=role>%s, %s &middot; '
                 '<a href="%s">all scrapes &rarr;</a></p></div>'
                 '<div class=sstats><span><b>%d</b> hits</span><span><b>%d</b> ads</span>'
                 '<span class=sok><b>%d</b> open</span><span><b>%d</b> skipped</span></div></div>'
                 % (esc(label), esc(last.strftime("%d %b %Y")), ago_text(last), SCRAPES_PAGE, len(batch),
                    len(views), len(fresh), sum(1 for v in rest if v["state"] == "skipped")))
        p.append(rank_all_button(fresh))
        if fresh:
            p.append("<ol class=slist>")
            for i, v in enumerate(fresh):
                # Six visible, the rest folded: a large run must not push the page down.
                if i == SCRAPE_SHOWN:
                    p.append('</ol><details class=sskip><summary>%d more open</summary><ol class=slist>'
                             % (len(fresh) - SCRAPE_SHOWN))
                p.append(ad_row(v))
            p.append("</ol></details>" if len(fresh) > SCRAPE_SHOWN else "</ol>")
        else:
            p.append('<p class=empty>Nothing new that is open.</p>')
        if old:
            p.append('<details class=sskip><summary>%d open, but older than %d days</summary><ol class=slist>%s</ol>'
                     '</details>' % (len(old), MAX_AGE[trk], "".join(ad_row(v) for v in old)))
        if rest:
            p.append('<details class=sskip><summary>%d skipped or already applied to &middot; reasons and links'
                     '</summary><ol class=slist>%s</ol></details>' % (len(rest), "".join(ad_row(v) for v in rest)))
        p.append("</section>")
        out.append("".join(p))
    return "".join(out)


OUTREACH_PATH = os.path.join(ROOT, "outreach", "companies.json")
OUTREACH_DOCS = os.path.join(ROOT, "documents", "outreach")
TIER_WORD = {"ideal": "ideal", "acceptable": "fine", "borderline": "borderline", "too_far": "too far",
             "unknown": "unclear"}


def load_outreach(path=None):
    try:
        with open(path or OUTREACH_PATH, encoding="utf-8") as fh:
            data = json.load(fh).get("companies", {})
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def outreach_folder(slug, name):
    """The folder under documents/outreach/ of a company. The names follow the folder rule
    in documents/README.md, not the slug ("acme-vision-ltd" is in "acme_vision"): equal is
    whose words are all contained in the other."""
    try:
        folders = sorted(os.listdir(OUTREACH_DOCS))
    except OSError:
        return None
    want = set(re.findall(r"[a-z0-9]+", slug.lower())) | set(re.findall(r"[a-z0-9]+", (name or "").lower()))
    for f in folders:
        words = set(f.lower().split("_"))
        if words and (words <= want or set(re.findall(r"[a-z0-9]+", slug.lower())) <= words):
            return f
    return None


def outreach_row(slug, c, stage=None):
    """A company from /outreach as a row, in the same grid as the jobs, with a label."""
    pitch = c.get("pitchability") if isinstance(c.get("pitchability"), (int, float)) else None
    tier = score_tier(pitch) if pitch is not None else "low"
    verdict = c.get("verdict")
    meta = []
    if pitch is not None:
        meta.append("Pitchability %d" % pitch)
    if c.get("tier"):
        meta.append(TIER_WORD.get(c["tier"], c["tier"]))
    if c.get("fit"):
        meta.append("Fit " + {"high": "strong", "medium": "medium", "low": "weak"}.get(c["fit"], c["fit"]))
    contacts = c.get("contacts") if isinstance(c.get("contacts"), list) else []
    meta.append("%d contact%s" % (len(contacts), "" if len(contacts) == 1 else "s") if contacts
                else "no contacts yet")
    if c.get("language_flag") not in (None, "", "none"):
        meta.append("⚠ working language: " + str(c["language_flag"]).replace("_workplace", ""))
    lines = ['<div class=smeta>%s</div>' % " &middot; ".join(esc(m) for m in meta)]
    for text in (c.get("what_they_do"), c.get("reason")):
        if text:
            lines.append('<div class=smeta>%s</div>' % esc(text))
    chips = []
    if c.get("url"):
        chips.append('<a class=chip href="%s" target="_blank" rel="noopener">Website &#8599;</a>' % esc(c["url"]))
    if c.get("location"):
        # Last part of the address, without additions such as "(example.com/contact)".
        place = re.sub(r"\s*\([^)]*\)", "", c["location"]).split(",")[-1].strip()
        chips.append(maps_link({"company": c.get("name"), "place": place}))
    folder = outreach_folder(slug, c.get("name")) if verdict == "drafted" else None
    if folder:
        email = os.path.join(OUTREACH_DOCS, folder, "email.md")
        compose = gmail_compose(read_text(email)) if os.path.exists(email) else None
        if compose:
            chips.append('<a class="doc mail" href="%s" target="_blank" rel="noopener">Open in Gmail</a>'
                         % esc(compose))
        chips.append('<a class="doc folder" href="%s" target="_blank" rel="noopener">Folder</a>'
                     % link(os.path.join("documents", "outreach", folder)))
    b = []
    if verdict == "shortlisted":
        if not contacts:
            b.append('<button class="act ai" data-act=research data-keys="%s" title="/outreach Step 4-5 with '
                     'Sonnet: dossier and contacts">Research</button>' % esc(slug))
        b.append('<button class="act apply %s" data-act=pitch data-keys="%s" title="/outreach with Opus: dossier, '
                 'email.md, tracker row. Sends nothing.">Draft pitch</button>' % (tier, esc(slug)))
        b.append('<button class=act data-act=skip data-kind=outreach data-keys="%s">Not interested</button>'
                 % esc(slug))
    elif verdict == "rejected":
        b.append('<button class=act data-act=unskip data-kind=outreach data-keys="%s">Restore</button>'
                 % esc(slug))
    acts = '<div class=acts hidden>%s</div>' % "".join(b) if b else ""
    bucket = c.get("fit") if c.get("fit") in FIT_META else "medium"
    text = " ".join(str(c.get(k) or "") for k in ("name", "sector", "what_they_do", "location", "reason")).lower()
    return ('<li data-row data-track=main data-name="%s" data-stage=%s data-src=ini data-fit=%s data-score="%s" '
            'data-posted="%s" data-deadline="" data-text="%s"><span class=sdot style="background:#8944ab"></span>'
            '<div class=smain><div class=stitle><span class=ini>Speculative</span> <b>%s</b>%s</div>%s</div>'
            '<div class=chips>%s</div>%s</li>'
            % (esc(c.get("name")), stage or "", bucket, "" if pitch is None else round(pitch),
               esc(c.get("first_seen") or ""), esc(text), esc(c.get("name") or slug),
               (" &middot; " + esc(c["sector"])) if c.get("sector") else "", "".join(lines), "".join(chips), acts))


def run_label(r):
    return r.get("label") or ""


def run_pills(r, seen, companies):
    """Overall score next to the title of an AI run, coloured like the ring. Only for runs
    that produce a score; a deadline check over 32 jobs would otherwise get 32 pills."""
    out = []
    if r.get("kind") not in ("rank", "apply", "research", "pitch"):
        return ""
    for k in r.get("keys") or []:
        if r.get("kind") in ("research", "pitch"):
            v = (companies.get(k) or {}).get("pitchability")
            if isinstance(v, (int, float)):
                out.append('<span class=rpill style="--c:var(--s-%s)">Pitch %d</span>' % (score_tier(v), v))
            continue
        job = seen.get(k) or {}
        score = rank_score(job)
        if score is None:
            continue
        bucket, label, _ = job_fit(job)
        name = (" " + esc(job.get("company"))) if len(r.get("keys") or []) > 1 else ""
        out.append('<span class=rpill style="--c:var(--s-%s)">%s%s</span>'
                   % ("low" if bucket == "low" else score_tier(score), esc(label), name))
    return "".join(out)


def agent_bar():
    """State of the AI run (tools/agent_job.py). Filled by the script, only with the server running."""
    return '<div id=agentbar class=agentbar hidden></div><div id=toast class=toast hidden></div>'


def agent_runs(limit=10):
    return agent_job.recent_runs(limit=limit)


# Stages of Scrapes.html, from left to right. "Not interested" stands apart.
STAGES = (("new", "New", "to be scored"), ("scored", "Scored", "decide"),
          ("drafted", "Drafted", "documents ready, not sent"), ("applied", "Applied", "in progress"),
          ("not", "Not interested", "skipped"))
APPLIED_STATUSES = ("applied", "waiting", "interview", "feedback", "offer", "hired")


def tracker_row(row, summer_label):
    """A tracker row (Drafted/Applied) in the grid of the pipeline, with its documents."""
    status = (row.get("status") or "").strip().lower()
    label = STATUS_META.get(status, UNKNOWN)[0]
    ini = (row.get("channel") or "").strip() == "speculative"
    fit = (row.get("fit_rating") or "").strip()
    score = float(fit) if re.fullmatch(r"\d{1,3}(\.\d+)?", fit) else None
    bucket = ("high" if score >= 60 else "medium" if score >= 45 else "low") if score is not None else "medium"
    track = "summer" if (row.get("track") or "").strip() == "summer" else "main"
    meta = [label]
    if row.get("date"):
        meta.append(("created " if status == "drafted" else "since ") + nice_date(row.get("date")))
    if score is not None:
        meta.append("Fit %d" % round(score))
    chips = []
    d = parse_date(row.get("deadline"))
    if status == "drafted":
        chips.append(deadline_chip(d))
    for field, word in (("cv_file", "CV"), ("cover_letter_file", "Cover letter")):
        value = row.get(field) or ""
        if not value:
            continue
        if value.endswith("email.md"):
            compose = os.path.exists(os.path.join(ROOT, value)) and gmail_compose(read_text(os.path.join(ROOT, value)))
            if compose:
                chips.append('<a class="doc mail" href="%s" target="_blank" rel="noopener">Open in Gmail</a>'
                             % esc(compose))
            continue
        pdf = re.sub(r"\.tex$", ".pdf", value)
        if os.path.exists(os.path.join(ROOT, pdf)):
            chips.append('<a class="doc pdf" href="%s" target="_blank" rel="noopener">%s PDF</a>' % (link(pdf), word))
    src = (row.get("source") or "").strip()
    if src.startswith("http"):
        chips.append('<a class=chip href="%s" target="_blank" rel="noopener">Ad &#8599;</a>' % esc(src))
    text = " ".join(str(row.get(k) or "") for k in ("company", "role", "notes", "sector")).lower()
    tag = '<span class=ini>Speculative</span> ' if ini else ""
    if track == "summer":
        tag += '<span class=ttag>%s</span> ' % esc(summer_label)
    stage = "drafted" if status == "drafted" else "applied"
    return ('<li data-row data-stage=%s data-track=%s data-src=%s data-fit=%s data-score="%s" data-posted="%s" '
            'data-deadline="%s" data-text="%s" data-name="%s"><span class=sdot style="background:var(--st-%s)"></span>'
            '<div class=smain><div class=stitle>%s<b>%s</b> &middot; %s</div><div class=smeta>%s</div></div>'
            '<div class=chips>%s</div></li>'
            % (stage, track, "ini" if ini else "job", bucket, "" if score is None else round(score),
               esc(row.get("date") or ""), d.isoformat() if d else "", esc(text), esc(row.get("company")),
               STATUS_META.get(status, UNKNOWN)[2], tag, esc(row.get("company")), esc(row.get("role")),
               " &middot; ".join(esc(m) for m in meta), "".join(chips)))


def scrapes_page(seen, jobs, runs=None, back="Applications.html", companies=None, rows=()):
    """The page Scrapes.html as a pipeline from left to right: New (score) -> Scored
    (decide) -> Drafted -> Applied, with Not interested next to it. Filters for search,
    fit, ads/speculative and order; below that the AI runs and every scrape, folded.

    Companies from /outreach have a score of their own (pitchability) and therefore go
    straight to Scored; their drafts and applications come from the tracker like all
    others."""
    runs = agent_runs() if runs is None else runs
    # Scrapes are listed in the scrape history and in the stage New, not here.
    runs = [r for r in runs if r.get("kind") != "scrape"]
    companies = load_outreach() if companies is None else companies
    open_ids = {id(j) for j in jobs}
    keyof = {id(v): k for k, v in seen.items()}
    per_run = {}
    for j in seen.values():
        d = parse_date(j.get("first_seen"))
        if d:
            per_run.setdefault((d, job_track(j)), []).append(j)
    views = {k: [ad_view(g, open_ids, keyof) for g in scrape_groups(b)] for k, b in per_run.items()}
    # One ad can be in several runs; the pipeline shows it once, in its latest run.
    best = {}
    for (d, _), vs in sorted(views.items(), key=lambda kv: kv[0][0]):
        for v in vs:
            best[v["key"]] = dict(v, run_date=d)
    allv = list(best.values())
    summer_label = summer_name()
    recent = TODAY - dt.timedelta(days=7)
    stage_rows = {s: [] for s, _, _ in STAGES}
    for v in newest_first([v for v in allv if v["state"] == "new"]):
        stage_rows["new"].append(ad_row(v, stage="new"))
    for v in sorted([v for v in allv if v["state"] in ("ranked", "weak")], key=lambda v: -(v["score"] or 0)):
        stage_rows["scored"].append(ad_row(v, why=True, stage="scored"))
    for slug, c in sorted(companies.items(), key=lambda kv: -(kv[1].get("pitchability") or 0)):
        if c.get("verdict") == "shortlisted":
            stage_rows["scored"].append(outreach_row(slug, c, stage="scored"))
        elif c.get("verdict") == "rejected":
            stage_rows["not"].append(outreach_row(slug, c, stage="not"))
    for row in rows:
        status = (row.get("status") or "").strip().lower()
        if status == "drafted":
            stage_rows["drafted"].append(tracker_row(row, summer_label))
        elif status in APPLIED_STATUSES:
            stage_rows["applied"].append(tracker_row(row, summer_label))
    # Skipped: what you skipped yourself, and what /scrape sorted out in the last week.
    # Older reasons are in the scrape history.
    for v in sorted([v for v in allv if v["state"] == "skipped" and (
            str(v["reason"]).startswith("skipped by hand") or v["run_date"] >= recent)],
            key=lambda v: v["run_date"], reverse=True):
        stage_rows["not"].append(ad_row(v, stage="not"))

    p = []
    p.append('<nav class=pline id=pline aria-label="Pipeline">')
    for i, (s, word, sub) in enumerate(STAGES):
        if s == "not":
            p.append('<span class=pgap></span>')
        elif i:
            p.append('<span class=parrow aria-hidden=true>&rarr;</span>')
        p.append('<button class="pstep%s" data-stage=%s aria-pressed=false><b>%s</b><em class=pn>%d</em>'
                 '<small>%s</small></button>' % (" pnot" if s == "not" else "", s, word, len(stage_rows[s]), sub))
    p.append("</nav>")
    p.append('<div class=filters><input type=search id=fq placeholder="Search: company, title, place …">'
             '<div class=fgroup id=ffit role=group aria-label=Fit>'
             '<button data-fit=high aria-pressed=true>strong</button><button data-fit=medium aria-pressed=true>medium'
             '</button><button data-fit=low aria-pressed=false title="Show weak fits">weak</button></div>'
             '<div class=fgroup id=fsrc role=group aria-label=Source><button data-src=job aria-pressed=true>Ads'
             '</button><button data-src=ini aria-pressed=true>Speculative</button></div>'
             '<div class=fgroup role=group><button id=fstale aria-pressed=false title="Ads without an open deadline, older than %d days '
             '(summer: %d)">outdated</button></div>'
             '<select id=fsort aria-label=Order><option value=auto>Order: to suit the stage</option>'
             '<option value=posted>Newest first</option><option value=score>Best fit first</option>'
             '<option value=deadline>Deadline first</option></select></div>' % (MAX_AGE["main"], MAX_AGE["summer"]))
    last_run = {t: max([d for (d, tr) in per_run if tr == t], default=None) for t in TRACKS}
    # A real scrape searches the portals again, so it has a row and a colour of its own,
    # apart from the score buttons, which only assess.
    scrape_btns = "".join(
        '<button class="act fetch" data-act=scrape data-keys=%s data-track=%s title="/scrape%s with Sonnet: '
        'searches LinkedIn and the job boards for new ads">Search new %s<small>last %s</small></button>'
        % (t, t, " summer" if t == "summer" else "", "summer internships" if t == "summer" else "jobs",
           last_run[t].strftime("%d %b") if last_run[t] else "never") for t in TRACKS)
    batch = {"new": '<div class="acts fetchrow" hidden><span>Search the portals</span>%s</div>' % scrape_btns + "".join(
        rank_all_button([v for v in allv if v["state"] == "new" and v["track"] == t],
                        "Score all good" + (" · " + summer_label if t == "summer" else "")) for t in TRACKS)
        + "".join(deadline_button([v for v in allv if v["state"] == "new"], t, summer_label) for t in TRACKS),
             "scored": "".join(deadline_button([v for v in allv if v["state"] != "new"], t, summer_label)
                               for t in TRACKS)}
    for s, word, sub in STAGES:
        p.append('<section class="card stage" data-stage=%s hidden><div class=schead><div><h3>%s</h3>'
                 '<p class=role>%s</p></div></div>%s<ol class=slist>%s</ol>'
                 '<p class="empty sempty" hidden>Nothing in this stage for this filter.</p></section>'
                 % (s, word, esc(STAGE_HINT[s]), batch.get(s, ""), "".join(stage_rows[s])))

    p.append('<h2>AI runs<span class=h2sub>the last %d</span></h2>' % len(runs))
    if not runs:
        p.append('<div class=card><p class=empty>No run yet.</p></div>')
    for r in runs:
        when = (r.get("started") or "").replace("T", " ")[:16]
        ok = r.get("code") == 0
        head = ('<div class=schead><div><h3>%s %s</h3><p class=role>%s &middot; %s &middot; %s</p></div>'
                '<div class=acts hidden><button class=act data-act=chat data-run="%s">Open in terminal</button>'
                '</div></div>' % (esc(run_label(r)), run_pills(r, seen, companies), esc(when), esc(r.get("model")),
                                  '<span class=sokc>done</span>' if ok else '<span class=sbad>Code %s</span>'
                                  % esc(r.get("code")), esc(r.get("run"))))
        cards = ""
        if r.get("kind") == "rank":
            cards = "".join(fit_detail(seen[k]) for k in r.get("keys") or [] if k in seen)
        body = ('%s<details class=runrep><summary>Full report</summary>%s</details>'
                % (cards, md_to_html(r.get("summary") or "")))
        p.append('<details class="card scrape run" id="run-%s"><summary>%s</summary>%s</details>'
                 % (esc(r.get("run")), head, body))

    p.append('<h2>Scrape history<span class=h2sub>every run, newest first</span></h2>')
    for (d, trk), vs in sorted(views.items(), key=lambda kv: kv[0][0], reverse=True):
        counts = {s: sum(1 for v in vs if v["state"] == s) for s in STATE_LABEL}
        chips = "".join('<span><b>%d</b> %s</span>' % (n, STATE_LABEL[s]) for s, n in counts.items() if n)
        rows_ = newest_first([v for v in vs if v["state"] in ("new", "ranked")]) + \
            [v for v in vs if v["state"] not in ("new", "ranked")]
        p.append('<details class="card scrape hist" data-track="%s"><summary><div class=schead><div><h3>%s &middot; %s'
                 '</h3><p class=role>%s, %d hits, %d ads</p></div><div class=sstats>%s</div></div></summary>'
                 '<ol class=slist>%s</ol></details>'
                 % (trk, esc(d.strftime("%d %b %Y")), esc(summer_label if trk == "summer" else TRACK_LABEL["main"]),
                    ago_text(d), len(per_run[(d, trk)]), len(vs), chips, "".join(ad_row(v) for v in rows_)))

    track_btns = "".join('<button data-track="%s" aria-pressed="%s">%s</button>'
                         % (t, "true" if t == "all" else "false", esc(l))
                         for t, l in (("all", "All"), ("main", TRACK_LABEL["main"]), ("summer", summer_label)))
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta name="color-scheme" content="light dark"><meta name="built-at" content="%s">'
            '<title>Scrapes</title><style>%s</style></head><body>'
            '<header class=nav><div class=navin><a class=brand href="%s">&larr; Applications</a>'
            '<span class=navsub>Scrapes &middot; as of %s</span></div></header>'
            '<main class=wrap>%s<h1 class=hero>Scrapes</h1>'
            '<p class=lede>From left to right: score, decide, documents, send. Scoring runs with Sonnet, '
            'documents and pitches with Opus; nothing is ever sent for you.</p>'
            '<div class="seg-group tracks" id=tracks role=group>%s</div>%s</main>'
            '<script>%s</script><script>%s</script></body></html>') % (
        dt.datetime.now().isoformat(timespec="seconds"), CSS, urllib.parse.quote(back),
        dt.datetime.now().strftime("%d %b %Y, %H:%M"), agent_bar(), track_btns, "".join(p), SCRAPES_JS, ACT_JS)


STAGE_HINT = {
    "new": "No score yet. The quick check from /scrape is only a glance at the title.",
    "scored": "With a score from /rank or a pitchability from /outreach. Best fit on top: draft or skip.",
    "drafted": "CV and cover letter or pitch email are ready. You send them; then /outcome.",
    "applied": "Sent and still open. Details and deadlines on the overview.",
    "not": "Skipped by you, plus what /scrape sorted out in the last week. Restore brings them back.",
}



def build(rows, folders, seen, calendar=None, outbox=None):
    calendar = calendar or []
    outbox = outbox or {}
    summer_urls = {(j.get("url") or "").strip() for j in seen.values()
                   if job_track(j) == "summer" and (j.get("url") or "").strip()}
    records = []
    used = set()
    for i, row in enumerate(rows):
        status = (row.get("status") or "").strip().lower()
        meta = STATUS_META.get(status, UNKNOWN)
        info = match_folder(row, folders) or {"files": {}, "stage": "", "result_date": "", "folder": "", "preps": []}
        anchor = "app-" + ((norm(row.get("company")) or "entry")[:14])
        base, k = anchor, 2
        while anchor in used:
            anchor, k = "%s-%d" % (base, k), k + 1
        used.add(anchor)
        records.append({"row": row, "status": status, "label": meta[0], "group": meta[1],
                        "tone": meta[2], "info": info, "anchor": anchor,
                        "track": row_track(row, summer_urls), "outbox": outbox.get(i, {})})

    jobs = open_jobs(seen, rows)
    manual = load_manual_todos()
    actions = next_actions(records, jobs, manual)
    previews = []  # (id, title, file link, rendered HTML), appended below

    total = len(records)
    summer_label = summer_name()
    per_track = {"all": records}
    per_track.update({t: [r for r in records if r["track"] == t] for t in TRACKS})
    jobs_per = {"all": len(jobs)}
    jobs_per.update({t: sum(1 for j in jobs if job_track(j) == t) for t in TRACKS})

    def hero_text(view):
        return "%d applications, %d open finds" % (len(per_track[view]), jobs_per[view])

    p = []
    p.append('<!doctype html><html lang="en"><head><meta charset="utf-8">')
    p.append('<meta name="viewport" content="width=device-width,initial-scale=1">')
    p.append('<meta name="color-scheme" content="light dark">')
    p.append('<meta name="built" content="%s">' % TODAY.isoformat())
    p.append("<title>Applications</title><style>" + CSS + "</style></head><body>")

    # The button only works when the page comes from tools/serve_dashboard.py (http); from
    # a file:// page a browser cannot build anything, so it stays hidden there.
    upbtn = '<button id=updbtn class=updbtn type=button hidden>Refresh</button>'
    # The second button starts the mail check (Claude reads mail and calendar).
    upbtn += ('<button id=smartbtn class="updbtn ai" type=button hidden title="Claude reads new mail and '
              'the calendar and updates your to-dos. Shift-click: more thorough (effort high).">'
              'Mail check</button>')
    checked = load_smart_state().get("last_run")
    checked = " &middot; mail checked " + esc(nice_date(checked)) if checked else ""
    p.append('<header class=nav><div class=navin><span class=brand>Applications</span>'
             '<span class=navsub>As of ' + dt.datetime.now().strftime("%d %b %Y, %H:%M") + checked + '</span>' + upbtn +
             '<span class=navr><a href="Jobs.html" style="font-size:13.5px">All jobs &rarr;</a></span></div></header>')
    p.append("<main class=wrap>" + agent_bar())

    p.append('<h1 class=hero>Where you stand</h1><p class=lede id=herosub data-all="%s" data-main="%s" '
             'data-summer="%s">%s</p>' % (esc(hero_text("all")), esc(hero_text("main")),
                                         esc(hero_text("summer")), esc(hero_text("all"))))

    # --- Track switch: filters the whole page --------------------------------
    p.append('<div class="seg-group tracks" id=tracks role=group aria-label="Search">')
    for view, label in (("all", "All"), ("main", TRACK_LABEL["main"]), ("summer", summer_label)):
        n = len(per_track[view]) + jobs_per[view]
        p.append('<button data-track="%s" aria-pressed="%s">%s <span class=tn>%d</span></button>'
                 % (view, "true" if view == "all" else "false", esc(label), n))
    p.append("</div>")

    for view in ("all",) + TRACKS:
        p.append(status_block(per_track[view], view))

    # --- Last scrape: at the top, not at the end of the page ------------------------
    p.append(last_scrape(seen, jobs))

    # --- Rhythm: weekly goal, streak, heatmap (both tracks) ---------------
    p.append(rhythm(records))

    # --- Suggested next steps -------------------------------------------------
    p.append('<h2>Next up<span class=h2sub>computed from the current state, plus todos.json</span>'
             '<button id=dayreset class=dayreset hidden>Show all days</button></h2>')
    p.append(smart_panel(load_pending(), manual, smart_runs()))
    p.append(week_preview(actions))
    p.append('<div class="card todo">')
    # At most eight derived ones per track; the script decides which are visible.
    # Hand-kept to-dos and interviews do not count: those you always want to see.
    # Everything due within seven days ("soon") is always shown; the cut only hits the
    # rest.
    shown = {t: 0 for t in TRACKS}
    group = None
    for a in actions:
        if not (a.get("manual") or a.get("keep")):
            if shown[a["track"]] >= 8:
                continue
            shown[a["track"]] += 1
        if todo_group(a) != group:
            group = todo_group(a)
            p.append('<div class=tday>%s</div>' % esc(group))
        cls = "hot" if a["day"] <= 1 else ("warm" if a["day"] <= 3 else "")
        if todo_soon(a):
            cls += " soon"
        title = esc(a["what"])
        if str(a["href"] or "").startswith("#"):
            title = '<a class=jump href="%s">%s</a>' % (esc(a["href"]), title)
        elif a["href"]:
            title = '<a href="%s" target="_blank" rel="noopener">%s</a>' % (esc(a["href"]), title)
        tag = '<span class=ttag>%s</span>' % esc(summer_label) if a["track"] == "summer" else ""
        p.append('<div class="trow %s" data-track="%s" data-due="%s"><div class=rank></div><div class=tmain>'
                 '<div class=twhat>%s%s</div><div class=twhy>%s</div></div>'
                 '<div class=tside><span class="tw %s">%s</span>%s</div></div>'
                 % (cls, a["track"], a["due"].isoformat() if a.get("due") else "",
                    title, tag, esc(a["why"]), cls, esc(a["when"]),
                    ('<code>%s</code>' % esc(a["hint"])) if a["hint"] else ""))
    p.append('<p class=empty id=todoempty hidden>Nothing open. Find new jobs with '
             '<code>/scrape</code> or <code>/scrape summer</code>.</p>')
    p.append("</div>")

    # --- Summer deadlines ----------------------------------------------------------
    p.append(timeline(records, jobs, calendar, summer_label))

    # --- Applications -----------------------------------------------------------
    p.append('<h2>Applications<span class=h2sub id=count>%d entries</span></h2>' % total)
    p.append('<div class=controls><div class=seg-group id=modes role=group>')
    for mode, label in (("all", "All"), ("open", "In progress"), ("sent", "Sent"),
                        ("interview", "Interview"), ("done", "Closed")):
        p.append('<button data-mode="%s" aria-pressed="%s">%s</button>'
                 % (mode, "true" if mode == "all" else "false", esc(label)))
    p.append('</div><input type=search id=q placeholder="Search: company, role, note \u2026"></div>')

    p.append("<div class=list>")
    for rec in records:
        row, info = rec["row"], rec["info"]
        blob = " ".join(str(v or "") for v in row.values()).lower()
        p.append('<article class=app id="%s" data-group="%s" data-track="%s" data-text="%s">'
                 % (rec["anchor"], rec["group"], rec["track"], esc(blob)))
        # A fit given as a number (from /rank) becomes a ring; others only say high/medium/low.
        fit = (row.get("fit_rating") or "").strip()
        fit_ring = ring(float(fit)) if re.fullmatch(r"\d{1,3}(\.\d+)?", fit) and float(fit) <= 100 else ""
        p.append('<div class=head><div class=who>%s<div><h3>%s</h3><p class=role>%s</p></div></div>'
                 '<div class=hside><span class=pill style="--c:var(--st-%s)">%s</span>%s</div></div>'
                 % (avatar(row.get("company")), esc(row.get("company")), esc(row.get("role")),
                    rec["tone"], esc(rec["label"]), fit_ring))

        chips = []
        if rec["track"] == "summer":
            chips.append('<span class="chip summer">%s</span>' % esc(summer_label))
        d = parse_date(row.get("deadline"))
        if d:
            delta = (d - TODAY).days
            cls = "due" if delta < 0 else ("soon" if delta <= 7 else "")
            chips.append('<span class="chip %s">Deadline %s</span>' % (cls, d.strftime("%d %b %Y")))
        if row.get("date"):
            chips.append('<span class=chip>%s %s</span>'
                         % ("Applied" if rec["label"] != "Draft" else "Created", nice_date(row.get("date"))))
        if fit and not fit_ring:
            chips.append('<span class=chip>Fit %s</span>'
                         % esc({"high": "strong", "medium": "medium", "low": "weak"}.get(fit.lower(), fit)))
        if row.get("sector"):
            chips.append('<span class=chip>%s</span>' % esc(row.get("sector")))
        if info.get("stage"):
            chips.append('<span class=chip>Stage: %s</span>' % esc(info["stage"]))
        if chips:
            p.append('<div class=chips>' + "".join(chips) + "</div>")

        docs = []
        for label, relpath in info.get("preps") or []:
            docs.append('<a class="doc prep" href="%s" target="_blank" rel="noopener">%s</a>'
                        % (link(relpath), esc(label)))
        for label, relpath in info.get("files", {}).items():
            href = link(relpath)
            if relpath.endswith(".md"):
                # A browser shows Markdown as raw text. So it is rendered here and put
                # into the page; the href stays as a fallback without JavaScript.
                pid = "md%d" % len(previews)
                previews.append((pid, "%s — %s" % (label, row.get("company") or ""),
                                 href, md_to_html(read_text(os.path.join(ROOT, relpath)))))
                docs.append('<a class="doc md" href="%s" data-preview="%s" target="_blank" '
                            'rel="noopener">%s</a>' % (href, pid, esc(label)))
            else:
                docs.append('<a class=doc href="%s" target="_blank" rel="noopener">%s</a>'
                            % (href, esc(label)))
        for field, label in (("cv_file", "CV"), ("cover_letter_file", "Cover letter")):
            value = row.get(field) or ""
            if not value:
                continue
            # Skip only what the archive folder above has linked already. Skipping all of
            # "documents/" would also drop rows without an archive folder: a speculative
            # application would lose the very email draft that "Next up" asks you to send.
            archive = info.get("folder")
            if archive and value.startswith("documents/applications/%s/" % archive):
                continue
            if value.endswith(".md"):
                if not os.path.exists(os.path.join(ROOT, value)):
                    continue
                if value.endswith("email.md"):
                    label = "Email draft"
                pid = "md%d" % len(previews)
                previews.append((pid, "%s — %s" % (label, row.get("company") or ""),
                                 link(value), md_to_html(read_text(os.path.join(ROOT, value)))))
                docs.append('<a class="doc md" href="%s" data-preview="%s" target="_blank" '
                            'rel="noopener">%s</a>' % (link(value), pid, esc(label)))
                compose = value.endswith("email.md") and gmail_compose(read_text(os.path.join(ROOT, value)))
                if compose:
                    docs.append('<a class="doc mail" href="%s" target="_blank" rel="noopener">'
                                'Open in Gmail</a>' % esc(compose))
                continue
            sendable = rec.get("outbox", {}).get(field)
            if sendable:
                # The outbox copy carries the company name: the very file you attach. The
                # label shows the part after "CV_"/"Cover_Letter_", that is whom it is for.
                kind = dict(OUTBOX_KINDS)[field]
                target = os.path.basename(sendable)[:-4].split("_%s_" % kind, 1)[-1].replace("_", " ")
                docs.append('<a class="doc pdf" href="%s" target="_blank" rel="noopener" title="%s">%s</a>'
                            % (link(sendable), esc(sendable), esc("%s PDF · %s" % (label, target))))
                continue
            pdf = re.sub(r"\.tex$", ".pdf", value)
            has_pdf = os.path.exists(os.path.join(ROOT, pdf))
            target = pdf if has_pdf else value
            docs.append('<a class="doc pdf" href="%s" target="_blank" rel="noopener">%s</a>'
                        % (link(target), esc(label + (" PDF" if has_pdf else " (LaTeX)"))))
        if info.get("folder"):
            docs.append('<a class="doc folder" href="%s" target="_blank" rel="noopener">Folder</a>'
                        % link(os.path.join("documents", "applications", info["folder"])))
        if docs:
            p.append('<div class=docs>' + "".join(docs) + "</div>")

        fields = []
        if row.get("notes"):
            fields.append(("Notes", esc(row.get("notes"))))
        if row.get("contact_person"):
            contact = esc(row.get("contact_person"))
            # Link only the address itself: the field often reads "Name (addr); Other (LinkedIn)".
            # Gmail compose, not mailto: Chrome is the system mailto handler here and drops the click.
            contact = EMAIL_RE.sub(lambda m: '<a href="https://mail.google.com/mail/?view=cm&amp;fs=1&amp;to=%s" '
                                   'target="_blank" rel="noopener">%s</a>' % (m.group(0), m.group(0)),
                                   contact)
            fields.append(("Contact", contact))
        if row.get("source"):
            src = esc(row.get("source"))
            if src.startswith("http"):
                src = '<a href="%s" target="_blank" rel="noopener">%s</a>' % (src, src[:70] + ("\u2026" if len(src) > 70 else ""))
            fields.append(("Ad", src))
        if row.get("channel"):
            fields.append(("Channel", esc(row.get("channel"))))
        if fields:
            p.append("<div class=body>")
            for label, value in fields:
                p.append('<div class=f><b>%s</b><span>%s</span></div>' % (esc(label), value))
            p.append("</div>")
        p.append("</article>")
    p.append('<div class="card" id=appsempty hidden><p class=empty>No applications yet. <code>/apply &lt;URL&gt;</code> creates the first one.</p></div>')
    p.append("</div>")

    # --- Scraped jobs --------------------------------------------------------
    p.append('<h2>Jobs found<span class=h2sub>from <code>/scrape</code>, not applied to yet</span></h2>')
    if jobs:
        p.append("<div class=list>")
        for job in jobs:
            bucket, label, score = job_fit(job)
            fit = FIT_META[bucket]
            trk = job_track(job)
            # Unranked: dashed border, so the quick check does not look like a verdict.
            border = "" if score is not None else ";border:1px dashed %s" % fit[1]
            p.append('<article class="app job" data-track="%s">' % trk)
            # With a score the number is in the ring and the label keeps only the word. A
            # veto (location/language) greys the ring, however high the score is.
            job_ring = ring(score, "low" if bucket == "low" else None) if score is not None else ""
            pill = label.split(" · ")[0] if job_ring else label
            p.append('<div class=head><div class=who>%s<div><h3>%s</h3><p class=role>%s</p></div></div>'
                     '<div class=hside><span class=pill style="color:%s;background:%s%s">%s</span>%s</div></div>'
                     % (avatar(job.get("company")), esc(job.get("company")), esc(job.get("title")),
                        fit[1], fit[2], border, esc(pill), job_ring))
            # The first strength and the first gap from /rank, verbatim: the "why" behind
            # the score, without opening seen_jobs.json.
            reasons = []
            for key, word in (("strengths", "Strength"), ("gaps", "Gap")):
                items = job.get(key) if isinstance(job.get(key), list) else []
                if items and str(items[0]).strip():
                    reasons.append('<p class=role><b>%s:</b> %s</p>' % (word, esc(items[0])))
            p.extend(reasons)
            chips = []
            d = parse_date(job.get("deadline"))
            if d:
                delta = (d - TODAY).days
                cls = "due" if delta < 0 else ("soon" if delta <= 7 else "")
                chips.append('<span class="chip %s">Deadline %s</span>' % (cls, d.strftime("%d %b %Y")))
            if trk == "summer":
                chips.extend(summer_chips(job, summer_label))
            if job.get("posted_date"):
                chips.append('<span class=chip>Published %s</span>' % nice_date(job.get("posted_date")))
            if score is not None and job.get("rank_date"):
                chips.append('<span class=chip>Ranked %s</span>' % nice_date(job.get("rank_date")))
            elif score is None:
                chips.append('<span class=chip>not ranked yet</span>')
            if job.get("portal"):
                chips.append('<span class=chip>%s</span>' % esc(job.get("portal")))
            p.append('<div class=chips>' + "".join(chips) + "</div>")
            if job.get("url"):
                p.append('<div class=docs><a class="doc pdf" href="%s" target="_blank" rel="noopener">Open job ad</a></div>'
                         % esc(job.get("url")))
            p.append("</article>")
        p.append("</div>")
    p.append('<div class=card id=jobsempty%s><p class=empty>No open finds. Get new jobs with '
             '<code>/scrape</code> or <code>/scrape summer</code>.</p></div>' % ("" if not jobs else " hidden"))

    ranked = sum(1 for j in seen.values() if rank_score(j) is not None)
    skipped = sum(1 for j in seen.values() if job_fit(j)[0] == "low")
    p.append('<p class=note>%d scraped jobs in total, %d of them scored with /rank, %d sorted out as weak '
             'fit. The label shows the ranking where there is one, else the quick check from /scrape '
             '(dashed). Full list: <code>job_scraper/seen_jobs.json</code></p>'
             % (len(seen), ranked, skipped))

    p.append('<footer>Built from <code>job_search_tracker.csv</code>, <code>documents/applications/</code> '
             'and <code>job_scraper/seen_jobs.json</code> &middot; keep the status with <code>/outcome</code>, '
             '<code>/apply</code> adds new applications &middot; rebuild: '
             '<code>python3 tools/build_dashboard.py</code></footer>')
    p.append('<dialog id=mdview><div class=mdhead><strong id=mdtitle></strong><span class=mdacts>'
             '<a id=mdopen href="#" target="_blank" rel="noopener">Open file</a>'
             '<button id=mdclose>Close</button></span></div>'
             '<div class=mdbody id=mdbody></div></dialog>')
    for pid, ptitle, phref, pbody in previews:
        p.append('<div class=mdsrc id="%s" data-title="%s" data-href="%s" hidden>%s</div>'
                 % (pid, esc(ptitle), esc(phref), pbody))

    p.append('</main><button id=totop type=button aria-label="To the top" title="To the top">'
             '<svg viewBox="0 0 24 24" width=22 height=22 aria-hidden=true fill=none stroke=currentColor '
             'stroke-width=2.6 stroke-linecap=round stroke-linejoin=round><path d="M12 19V5M5 12l7-7 7 7"/></svg>'
             '</button>'
             "<script>" + JS + "</script><script>" + ACT_JS + "</script></body></html>")
    return "".join(p)


CSS = """
:root{
 --bg:#f5f5f7; --card:#fff; --line:rgba(0,0,0,.08); --text:#1d1d1f; --text2:#6e6e73;
 --accent:#0071e3; --chip:#f1f1f4; --shadow:0 1px 3px rgba(0,0,0,.06),0 8px 24px rgba(0,0,0,.05);
 --navbg:rgba(250,250,252,.72); --fill:rgba(0,0,0,.05);
 --ok:#248a3d; --warn:#b25000; --bad:#d70015; --hot:#c0392b;
 --grad:linear-gradient(90deg,#007aff,#af52de 45%,#ff2d55 80%,#ff9500);
 --s-top:#34c759; --s-good:#007aff; --s-mid:#ff9500; --s-low:#8e8e93;
 --st-draft:#8e8e93; --st-sent:#0071e3; --st-int:#c96a00; --st-fb:#8944ab; --st-win:#248a3d;
 --st-closed:#d70015; --st-neutral:#8e8e93;
 --glass:rgba(255,255,255,.62); --glass-edge:rgba(255,255,255,.75); --glass-hi:rgba(255,255,255,.9);
 --h0:var(--fill); --h1:rgba(0,122,255,.38); --h2:#007aff; --h3:#af52de; --h4:#ff2d55;
 --gf:rgba(0,0,0,.045); --ta:.13; --tint:0,113,227; --sheen:rgba(255,255,255,.7);
 --rim0:linear-gradient(180deg,rgba(0,0,0,.05),rgba(0,0,0,.09) 50%,rgba(0,0,0,.13));
 --rimc:linear-gradient(180deg,rgba(255,255,255,.55),rgba(255,255,255,.12) 50%,rgba(255,255,255,.25));
}
@media(prefers-color-scheme:dark){
 :root{--bg:#000;--card:#1c1c1e;--line:rgba(255,255,255,.12);--text:#f5f5f7;--text2:#98989d;
 --accent:#0a84ff;--chip:#2c2c2e;--shadow:none;--navbg:rgba(28,28,30,.72);--fill:rgba(255,255,255,.08);
 --ok:#30d158;--warn:#ff9f0a;--bad:#ff453a;--hot:#ff453a;
 --s-top:#30d158;--s-good:#0a84ff;--s-mid:#ff9f0a;--s-low:#98989d;
 --st-draft:#98989d;--st-sent:#0a84ff;--st-int:#ff9f0a;--st-fb:#bf5af2;--st-win:#30d158;
 --st-closed:#ff453a;--st-neutral:#98989d;
 --glass:rgba(44,44,46,.5);--glass-edge:rgba(255,255,255,.14);--glass-hi:rgba(255,255,255,.18);
 --h1:rgba(10,132,255,.45);--h2:#0a84ff;--h3:#bf5af2;--h4:#ff375f;
 --gf:rgba(255,255,255,.08);--ta:.2;--tint:10,132,255;--sheen:rgba(255,255,255,.22);
 --rim0:linear-gradient(180deg,rgba(255,255,255,.34),rgba(255,255,255,.07) 45%,rgba(255,255,255,.07) 60%,rgba(255,255,255,.17))}
}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--text);
 font:16px/1.47 -apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",system-ui,sans-serif;
 -webkit-font-smoothing:antialiased;letter-spacing:-.01em}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
code{font:500 12.5px/1 ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--chip);
 border-radius:5px;padding:2px 6px;color:var(--text2)}
.nav{position:sticky;top:0;z-index:10;background:var(--navbg);
 -webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);
 border-bottom:1px solid var(--line)}
.navin{max-width:980px;margin:0 auto;padding:12px 22px;display:flex;align-items:baseline;gap:12px}
.navr{margin-left:auto;display:flex;align-items:baseline;gap:16px}
.navin{align-items:center}
.updbtn{font:inherit;font-size:13px;font-weight:500;color:var(--text);border-radius:999px;padding:5px 13px;cursor:pointer}
.updbtn.ai{font-weight:600;color:var(--accent);--f:rgba(var(--tint),var(--ta))}
.updbtn.ai::before{content:"\\2726\\00a0";font-size:11px}
.updbtn[hidden]{display:none}
.updbtn:disabled{opacity:.6;cursor:progress}
.mc{font-size:14px;padding:16px 18px}
.mchead{display:flex;align-items:baseline;gap:4px 10px;flex-wrap:wrap;margin:0}
.mchead h3{margin:0;font-size:16px;font-weight:650;letter-spacing:-.01em}
.mcmeta{color:var(--text2);font-size:13px}
.mcok{color:var(--ok);font-weight:600;font-size:13px}
.mcbad{color:var(--bad);font-weight:600;font-size:13px}
.mcacts{display:inline-flex;gap:6px;margin-left:8px;vertical-align:baseline}
.mcact{font:inherit;font-size:12.5px;font-weight:500;color:var(--accent);background:transparent;
 border:1px solid var(--line);border-radius:7px;padding:2px 9px;cursor:pointer}
.mcact[hidden]{display:none}
.mcact:disabled{opacity:.6;cursor:progress}
.mcact.mcyes{color:var(--ok);border-color:var(--ok);font-weight:600}
.mcact.mcyes:hover:not(:disabled){background:var(--ok);color:#fff}
.mcacterr{display:block;color:var(--bad);font-size:12.5px;margin-top:3px}
.mcbanner{margin:10px 0 0;padding:8px 12px;border-radius:10px;background:var(--chip);font-size:13.5px}
.mcline{margin:8px 0 2px;color:var(--text2);font-size:13.5px}
.mcsec{margin-top:16px}
.mcsec>h4{font-size:11.5px;font-weight:650;letter-spacing:.06em;text-transform:uppercase;color:var(--text2);margin:0 0 6px}
.mcreport{margin:0;padding:0;list-style:none;line-height:1.5}
.mclist{margin:4px 0 0;padding:0;list-style:none}
.mclist li{padding:7px 0;border-top:1px solid var(--line);line-height:1.4}
.mclist li:first-child{border-top:0}
.mclink{color:var(--accent);font-size:12.5px;margin-left:2px;text-decoration:none;white-space:nowrap}
.mcwhy{display:block;color:var(--text2);font-size:12.5px;margin-top:2px}
.diff{display:inline-block;font-size:12.5px;margin-top:2px;color:var(--text2)}
.diff s{opacity:.75}.diff b{color:var(--text);font-weight:600}
.mrow{display:grid;grid-template-columns:170px 1fr;gap:2px 14px}
.mwho{font-size:13px;font-weight:550}.mwhen{color:var(--text2);font-size:12.5px}
.msub{font-size:13.5px}.mdec{display:block;font-size:12.5px;margin-top:1px}
.d-todo{color:var(--ok)}.d-proposal{color:var(--accent)}.d-reply{color:var(--warn)}.d-known,.d-none{color:var(--text2)}
.mskip{color:var(--text2);font-size:12.5px;cursor:pointer}li.mskip{padding:3px 0;cursor:auto}
.mcundo{color:var(--text2);font-size:12px;margin:6px 0 0}
.mcmore{display:inline-block;margin-top:10px;font-size:13.5px;color:var(--accent);text-decoration:none}
.mcmore:hover{text-decoration:underline}
.mcold>summary{cursor:pointer;list-style:none}.mcold>summary::-webkit-details-marker{display:none}
.mcold>summary .mchead h3::before{content:"\\25B8\\00a0";color:var(--text2)}
.mcold[open]>summary .mchead h3::before{content:"\\25BE\\00a0"}
.mc .muted{color:var(--text2);font-size:12.5px}
@media(max-width:640px){.mrow{grid-template-columns:1fr}}
.chip.ch-add{color:var(--ok)}.chip.ch-done{color:var(--accent)}.chip.ch-removed,.chip.ch-update{color:var(--warn)}.chip.ch-prop{color:var(--accent)}
.brand{font-weight:600;font-size:15px;letter-spacing:-.02em}
.navsub{color:var(--text2);font-size:13px}
.wrap{max-width:980px;margin:0 auto;padding:34px 22px 80px}
.hero{display:inline-block;font-size:38px;line-height:1.12;font-weight:650;letter-spacing:-.03em;margin:0 0 10px;
 background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent}
.lede{color:var(--text2);font-size:15px;line-height:1.5;margin:0 0 26px;max-width:640px}
.grad{background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent}
.prog{height:6px;border-radius:3px;background:var(--fill);margin:12px 0 14px;overflow:hidden}
.prog i{display:block;height:100%;border-radius:3px;transition:width .3s;background:var(--grad)}
.ring{width:46px;height:46px;position:relative;justify-self:end;flex:none}
.ring svg{width:100%;height:100%;transform:rotate(-90deg)}
.ring circle{fill:none;stroke-width:4.5}
.ring .bg{stroke:var(--fill)}
.ring b{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-size:15px;
 font-weight:650;font-variant-numeric:tabular-nums}
.rhythm{display:grid;grid-template-columns:170px 200px minmax(0,1fr);gap:22px 28px;align-items:start;padding:18px 20px}
.gl{font-size:13px;color:var(--text2)}
.gn{font-size:15px;color:var(--text2);margin-top:2px}
.gn b{font-size:30px;font-weight:600;letter-spacing:-.03em;color:var(--text);margin-right:4px}
.gn b.grad{display:inline-block;color:transparent}
.rhythm .prog{margin:8px 0 7px}
.gs{font-size:12.5px;color:var(--text2);line-height:1.4}
.gs.ok{color:var(--ok);font-weight:600}
.heat{justify-self:end;max-width:100%}
.heatmap{display:block;max-width:100%;height:auto}
.heatmap text{font-size:10px;fill:var(--text2)}
.heatmap .today{stroke:var(--text);stroke-width:1.5}
.h0{fill:var(--h0);background:var(--h0)}.h1{fill:var(--h1);background:var(--h1)}
.h2{fill:var(--h2);background:var(--h2)}.h3{fill:var(--h3);background:var(--h3)}
.h4{fill:var(--h4);background:var(--h4)}
.hlegend{display:flex;align-items:center;gap:4px;justify-content:flex-end;font-size:11.5px;color:var(--text2);margin-top:6px}
.hlegend i{display:inline-block;width:11px;height:11px;border-radius:3px}
.hlegend i:first-of-type{margin-left:4px}.hlegend i:last-of-type{margin-right:4px}
.card{background:var(--card);border-radius:16px;padding:16px 18px;margin-top:14px;box-shadow:var(--shadow)}
.scrape .schead{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}
.scrape h3{margin:0;font-size:17px}
.sstats{display:flex;gap:6px;flex-wrap:wrap}
.sstats span{background:var(--chip);border-radius:8px;padding:4px 9px;font-size:12.5px;color:var(--text2)}
.sstats b{color:var(--text)}.sstats .sok b{color:var(--ok)}
.slist{list-style:none;margin:12px 0 0;padding:0}
.slist li{display:grid;grid-template-columns:10px 1fr auto;gap:10px;align-items:center;
 padding:10px 0;border-top:1px solid var(--line)}
.sdot{width:10px;height:10px;border-radius:50%}
.stitle{font-size:14.5px}.smeta{font-size:12.5px;color:var(--text2);margin-top:2px}
.slist .chips{margin:0;justify-content:flex-end}.slist a.chip{text-decoration:none;color:var(--accent)}
.sskip{margin-top:10px;font-size:13px;color:var(--text2)}.sskip summary{cursor:pointer}
.sskip ul{margin:8px 0 0;padding-left:18px}.sskip li{margin:3px 0}.sreason{opacity:.8}
.sreason::before{content:"\\2014\\00a0"}
.slist .acts{grid-column:2/-1;display:flex;gap:6px;flex-wrap:wrap}
.scrape>.acts{margin-top:10px}
.act{font:inherit;font-size:12.5px;font-weight:500;color:var(--text);cursor:pointer;position:relative;
 padding:5px 13px;border-radius:999px;transition:transform .15s,filter .15s}
.act:active:not(:disabled){transform:scale(.97)}
.act:disabled{opacity:.5;cursor:default}
/* AI button: blue tinted glass with a sparkle */
.act.ai{font-weight:600;color:var(--accent);--f:rgba(var(--tint),var(--ta))}
.act.ai::before{content:"\\2726\\00a0";font-size:11px}
.act.arm{color:#fff;--f:rgb(var(--tint));--rim:var(--rimc)}
.skipform{grid-column:2/-1;display:flex;gap:6px;flex-wrap:wrap}
.skipform input{font:inherit;font-size:13px;flex:1;min-width:180px;padding:4px 9px;border-radius:8px;
 border:1px solid var(--line);background:var(--bg);color:var(--text)}
details.scrape>summary{cursor:pointer;list-style:none}details.scrape>summary::-webkit-details-marker{display:none}
details.scrape>summary h3::before{content:"\\25B8\\00a0";color:var(--text2)}
details.scrape[open]>summary h3::before{content:"\\25BE\\00a0"}
.sokc{color:var(--ok);font-weight:600}.sbad{color:var(--bad);font-weight:600}
.runrep{font-size:14px;line-height:1.55;margin-top:14px;border-top:1px solid var(--line);padding-top:6px}
.runrep>summary{cursor:pointer;font-size:13px;color:var(--text2);font-weight:600;padding:4px 0}
.rpill{font-size:12.5px;font-weight:600;padding:3px 9px;border-radius:999px;margin-left:6px;vertical-align:2px;
 color:var(--c);background:color-mix(in srgb,var(--c) 14%,transparent);white-space:nowrap}
.ini{display:inline-block;font-size:11px;font-weight:700;letter-spacing:.03em;text-transform:uppercase;
 padding:2px 7px;border-radius:6px;background:rgba(137,68,171,.13);color:#8944ab;vertical-align:1px}
@media(prefers-color-scheme:dark){.ini{background:rgba(191,90,242,.2);color:#d08cff}}
.runrep h2{font-size:17px;margin:14px 0 6px}.runrep h3{font-size:15px;margin:14px 0 6px}
.runrep table{border-collapse:collapse;width:100%;font-size:13px}
.runrep th,.runrep td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
.runrep code{font-size:12.5px}.runrep ul{padding-left:20px}
.act.apply{font-weight:600}
/* The better the fit, the stronger the fill; the rainbow only for the very strong ones (80+). */
.act.apply.elite{color:#fff;--fi:var(--grad);--rim:var(--rimc);text-shadow:0 1px 2px rgba(0,0,0,.18)}
.act.apply.top{color:#fff;--f:rgb(var(--tint));--rim:var(--rimc)}
.act.apply.good{color:var(--accent);--f:rgba(var(--tint),var(--ta))}
.act.apply.mid{color:var(--warn)}
.act.apply.low{font-weight:400;color:var(--text2);--f:transparent}
/* Scrape: looks for new ads, scores nothing. Green glass with a magnifier instead of the sparkle. */
.stage>.acts.fetchrow{display:flex;align-items:center;margin:12px 0 4px;padding-bottom:12px;border-bottom:1px solid var(--line)}
.fetchrow>span{font-size:12px;font-weight:600;color:var(--text2);margin-right:4px}
.act.fetch{font-weight:600;color:var(--ok);--f:color-mix(in srgb,var(--ok) 14%,transparent);
 display:inline-flex;align-items:center;gap:6px}
.act.fetch::before{content:"";width:12px;height:12px;background:currentColor;flex:none;
 -webkit-mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='3' stroke-linecap='round'%3E%3Ccircle cx='10.5' cy='10.5' r='6.5'/%3E%3Cpath d='M15.5 15.5L21 21'/%3E%3C/svg%3E") center/contain no-repeat;
 mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='3' stroke-linecap='round'%3E%3Ccircle cx='10.5' cy='10.5' r='6.5'/%3E%3Cpath d='M15.5 15.5L21 21'/%3E%3C/svg%3E") center/contain no-repeat}
.act.fetch small{font-weight:400;font-size:11px;opacity:.75}
.act.fetch.busy{display:inline-block}.act.fetch.busy::before{-webkit-mask:none;mask:none}
/* After the fit levels, so that it overrides them. Running: the pressed button breathes and
   a streak of light crosses the glass. The streak is an element of its own that moves by
   transform (runs on the GPU) and pauses after each pass, so the restart does not jump. */
.act.busy,.act.busy:disabled,.updbtn.busy,.updbtn.busy:disabled{opacity:1;cursor:progress;font-weight:600;color:var(--accent);
 overflow:hidden;position:relative;transform:none;text-shadow:none;--f:rgba(var(--tint),var(--ta));--fi:initial;--rim:initial;
 animation:breathe 2s ease-in-out infinite}
.act.busy::before,.updbtn.busy::before{content:"";position:absolute;top:-2px;bottom:-2px;left:0;width:60%;pointer-events:none;
 background:linear-gradient(90deg,transparent,var(--sheen) 50%,transparent);
 transform:translateX(-120%) skewX(-18deg);animation:sheen 2.4s cubic-bezier(.45,0,.25,1) infinite;will-change:transform}
.act.busy::after{content:"";display:inline-block;width:1.2em;text-align:left;animation:dots 1.4s steps(4) infinite}
@keyframes breathe{0%,100%{box-shadow:0 0 0 0 rgba(var(--tint),0)}
 50%{box-shadow:0 0 0 4px rgba(var(--tint),.15),0 0 14px rgba(var(--tint),.3)}}
@keyframes sheen{0%{transform:translateX(-120%) skewX(-18deg)}70%,100%{transform:translateX(240%) skewX(-18deg)}}
@keyframes dots{0%{content:""}25%{content:"."}50%{content:".."}75%{content:"..."}}
@media(prefers-reduced-motion:reduce){.act.busy,.act.busy::before,.act.busy::after,.updbtn.busy{animation:none}
 .act.busy::before,.updbtn.busy::before{display:none}.act.busy::after{content:"…"}}
.fitd{margin-top:12px}.fitd+.fitd{border-top:1px solid var(--line);padding-top:14px}
.fitd.compact{margin-top:6px}
.fithead{display:flex;gap:12px;align-items:center;font-size:15px}
.dims{display:flex;gap:12px;align-items:center;margin-top:10px}
.compact .dims{margin-top:6px}
.dpills{display:flex;gap:6px;flex-wrap:wrap}
.dim{font-size:12px;font-weight:600;padding:3px 9px;border-radius:999px;color:var(--c);white-space:nowrap;
 font-variant-numeric:tabular-nums;background:color-mix(in srgb,var(--c) 13%,transparent)}
.dim span{color:var(--text2);font-weight:500;margin-right:4px}
.gates{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.gate{font-size:12px;padding:3px 8px;border-radius:8px;font-weight:600;text-decoration:none}
.gate.ok{background:rgba(52,199,89,.14);color:var(--ok)}
.gate.warn{background:rgba(255,149,0,.15);color:var(--warn)}
.gate.bad{background:rgba(255,59,48,.13);color:var(--bad)}
.gate.place{background:var(--chip);color:var(--accent);font-weight:500}
.why{list-style:none;margin:8px 0 0;padding:0;font-size:13px}
.why li,.slist .why li{display:block;padding:0 0 0 20px;border:0;position:relative;margin:3px 0}
.why li::before{position:absolute;left:0;font-weight:700}
.why .gs::before{content:"✓";color:var(--ok)}.why .gg::before{content:"−";color:var(--warn)}
.why .gn{color:var(--warn)}.why .gn::before{content:""}
.agentbar{position:fixed;right:20px;bottom:20px;z-index:15;max-width:min(560px,calc(100% - 40px));padding:8px 8px 8px 14px;
 border-radius:14px;background:var(--card);box-shadow:0 6px 28px rgba(0,0,0,.18);border:1px solid var(--line);
 font-size:13.5px;display:flex;gap:10px;align-items:center}
.agentbar .btxt{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.agentbar a{white-space:nowrap;flex:none}
.agentbar .x{flex:none;align-self:flex-start;width:28px;height:28px;border:0;border-radius:50%;
 background:var(--fill);color:var(--text2);padding:0;cursor:pointer;display:grid;place-items:center}
.agentbar .x:hover{background:var(--fill);color:var(--text)}
@media(max-width:600px){.agentbar{left:16px;right:16px;bottom:16px;max-width:none}.toast{bottom:80px}}
.pline{display:flex;align-items:stretch;gap:6px;margin:22px 0 10px;flex-wrap:wrap}
.pstep{font:inherit;flex:1 1 120px;text-align:left;
 border-radius:14px;padding:10px 14px;cursor:pointer;color:var(--text);display:grid;grid-template-columns:1fr auto;gap:2px 8px}
.pstep b{font-size:15px}.pstep .pn{font-style:normal;font-weight:700;font-size:17px;font-variant-numeric:tabular-nums}
.pstep small{grid-column:1/-1;color:var(--text2);font-size:12px}
.pstep[aria-pressed=true]{color:#fff;--f:rgb(var(--tint));--rim:var(--rimc)}
.pstep[aria-pressed=true] small{color:rgba(255,255,255,.85)}
.pstep.pnot{flex:0 1 150px;--f:transparent}
.pstep.pnot[aria-pressed=true]{--f:var(--text2);--rim:var(--rimc)}
.parrow{align-self:center;color:var(--text2);font-size:18px}.pgap{flex:0 0 14px}
.filters{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:4px 0 4px}
.filters input,.filters select{font:inherit;font-size:13.5px;padding:7px 11px;border-radius:10px;
 border:1px solid var(--line);background:var(--card);color:var(--text)}
.filters input{flex:1 1 220px;min-width:0}
.fgroup{display:flex;background:var(--fill);border-radius:10px;padding:3px;gap:2px}
.fgroup button{font:inherit;font-size:13px;border:0;background:none;color:var(--text2);padding:5px 10px;
 border-radius:8px;cursor:pointer}
.fgroup button[aria-pressed=true]{background:var(--card);color:var(--text);box-shadow:0 1px 3px rgba(0,0,0,.12)}
.fgroup button::before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;
 box-sizing:border-box;border:1.5px solid var(--fc,var(--text2));vertical-align:0}
.fgroup button[aria-pressed=false]{color:var(--text2)}
.fgroup button[aria-pressed=false]:hover{color:var(--text)}
/* On: fully coloured, white text; off: grey with an empty ring. */
.fgroup button[aria-pressed=true]{color:#fff;background:var(--fc,var(--accent));font-weight:600;
 box-shadow:0 1px 3px rgba(0,0,0,.18)}
.fgroup button[aria-pressed=true]::before{background:#fff;border-color:#fff}
.fgroup button[data-fit=high]{--fc:var(--ok)}.fgroup button[data-fit=medium]{--fc:var(--warn)}
.fgroup button[data-fit=low]{--fc:var(--s-low)}
.fgroup button[data-src=job]{--fc:var(--accent)}.fgroup button[data-src=ini]{--fc:#8944ab}
#fstale{--fc:#a05a00}
.chip.hot{background:rgba(255,59,48,.14);color:var(--bad);font-weight:600}
.chip.nodl{background:none;border:1px dashed var(--line);color:var(--text2)}
.stage{margin-top:12px}
.stage>.acts{display:inline-flex;gap:6px;flex-wrap:wrap;margin:12px 6px 0 0;vertical-align:top}
@media(max-width:700px){.parrow,.pgap{display:none}.pstep{flex:1 1 40%}}
.agentbar.run::before{content:"";width:9px;height:9px;border-radius:50%;background:var(--accent);animation:pulse 1.2s infinite}
.agentbar a{color:var(--accent);text-decoration:none}
@keyframes pulse{50%{opacity:.25}}
.toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:20;background:var(--text);
 color:var(--bg);padding:10px 16px;border-radius:12px;font-size:13.5px;display:flex;gap:12px;align-items:center;
 max-width:calc(100% - 32px)}
.toast button{font:inherit;background:none;border:0;color:var(--accent);font-weight:600;cursor:pointer}
@media(max-width:600px){.slist li{grid-template-columns:10px 1fr}.slist .chips{grid-column:2;justify-content:flex-start}}
/* Pipeline: liquid glass. Coloured spots of light lie behind the card so that the glass has
   something to refract; the stages are a second, lighter layer of glass. */
.pipe{position:relative;isolation:isolate;padding:18px;margin-top:6px;overflow:hidden;
 background:var(--glass);border:1px solid var(--glass-edge);
 -webkit-backdrop-filter:blur(30px) saturate(180%);backdrop-filter:blur(30px) saturate(180%);
 box-shadow:inset 0 1px 0 var(--glass-hi),var(--shadow)}
.pipe::before{content:"";position:absolute;inset:-30%;z-index:-1;pointer-events:none;filter:blur(40px);opacity:.28;
 background:radial-gradient(28% 40% at 18% 30%,var(--st-sent),transparent 70%),
  radial-gradient(24% 36% at 55% 75%,var(--st-int),transparent 70%),
  radial-gradient(26% 38% at 82% 25%,var(--st-fb),transparent 70%)}
.pflow{display:grid;grid-template-columns:repeat(4,minmax(0,1fr) 14px) minmax(0,1fr);align-items:stretch}
.pnode{border-radius:14px;padding:12px 12px 11px;display:flex;flex-direction:column;min-width:0;
 background:color-mix(in srgb,var(--glass-hi) 55%,transparent);border:1px solid var(--glass-edge);
 box-shadow:inset 0 1px 0 var(--glass-hi);transition:transform .2s,box-shadow .2s}
.pnode:hover{transform:translateY(-1px);box-shadow:inset 0 1px 0 var(--glass-hi),0 6px 18px rgba(0,0,0,.06)}
.pnode.zero{opacity:.5}
.ptop{display:flex;align-items:center;gap:6px;font-size:12.5px;font-weight:600;letter-spacing:-.01em}
.pdot{width:7px;height:7px;border-radius:999px;background:var(--c);flex:none;
 box-shadow:0 0 0 3px color-mix(in srgb,var(--c) 18%,transparent)}
.ptitle{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pn{font-size:32px;font-weight:600;letter-spacing:-.035em;line-height:1.1;margin-top:6px;color:var(--c);
 font-variant-numeric:tabular-nums}
.psub{font-size:11.5px;color:var(--text2);line-height:1.3;margin-top:1px;min-height:30px}
.pbar{height:4px;border-radius:2px;background:var(--fill);margin:9px 0;overflow:hidden}
.pbar i{display:block;height:100%;border-radius:2px;background:var(--c)}
/* Two lines of companies: 21px chip + 4px gap. The script hides the rest and shows it as
   "+N"; without a script max-height cuts it off. */
.pchips{display:flex;flex-wrap:wrap;gap:4px;margin-top:auto;max-height:46px;overflow:hidden}
.pchip{font-size:11px;line-height:1;height:21px;padding:5px 7px;border-radius:999px;color:var(--text);
 white-space:nowrap;max-width:100%;overflow:hidden;text-overflow:ellipsis;
 background:color-mix(in srgb,var(--card) 70%,transparent);box-shadow:0 0 0 1px var(--line) inset}
a.pchip:hover{text-decoration:none;box-shadow:0 0 0 1px var(--c) inset}
.pchip em{font-style:normal;color:var(--text2);margin-left:4px}
.pchip.more{color:var(--c);font-weight:600}
.parrow{display:flex;align-items:center;justify-content:center;color:var(--text2);opacity:.4}
.parrow path{fill:none;stroke:currentColor;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round}
.pfoot{display:flex;flex-wrap:wrap;align-items:center;gap:8px 18px;margin-top:14px;padding-top:12px;
 border-top:1px solid var(--line);font-size:13px;color:var(--text2)}
.pfoot b{color:var(--text);font-weight:600}
.pcl{display:inline-flex;align-items:center;gap:6px}
.pcl i{width:8px;height:8px;border-radius:999px;display:inline-block}
@media(max-width:760px){
 .pflow{grid-template-columns:1fr;gap:6px}
 .parrow{transform:rotate(90deg);height:12px}
 .pnode{display:grid;grid-template-columns:auto 1fr;column-gap:14px;align-items:center}
 .pnode .ptop,.pnode .psub{grid-column:2}
 .pnode .pn{grid-row:1/span 2;grid-column:1;margin:0;font-size:30px;min-width:40px}
 .pnode .psub{min-height:0}.pnode .pbar{display:none}
 .pnode .pchips{grid-column:1/span 2;margin-top:8px}
}
h2{font-size:23px;font-weight:640;letter-spacing:-.02em;margin:44px 0 2px;display:flex;
 align-items:baseline;gap:10px;flex-wrap:wrap}
.h2sub{font-size:13.5px;font-weight:400;color:var(--text2);letter-spacing:-.01em}
.todo{padding:4px 18px}
.trow{display:grid;grid-template-columns:26px 1fr auto;gap:14px;align-items:baseline;
 padding:14px 0;border-top:1px solid var(--line);position:relative}
.trow.first{border-top:0}
.calwrap{margin:10px -4px 14px;overflow-x:auto;scrollbar-width:none;padding:4px}
.calwrap::-webkit-scrollbar{display:none}
.cal{display:grid;grid-template-columns:repeat(7,minmax(118px,1fr));gap:8px}
.cday{background:var(--card);box-shadow:var(--shadow);border-radius:14px;padding:10px 10px 11px;
 min-height:96px;font-size:12.5px;min-width:0;display:flex;flex-direction:column;gap:5px;
 border:1px solid var(--line);transition:transform .15s,box-shadow .15s,border-color .15s}
.cday.wkend{background:var(--fill);box-shadow:none}
.cday{cursor:pointer}
.cday:hover{transform:translateY(-2px);border-color:color-mix(in srgb,var(--accent) 45%,transparent)}
.cday:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.cfree{margin-top:auto;color:var(--text2);font-size:11.5px;opacity:.75}
.cday.sel{border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 25%,transparent)}
.cdh{display:flex;align-items:baseline;gap:6px;margin-bottom:2px}
.cwd{font-size:11px;font-weight:650;letter-spacing:.05em;text-transform:uppercase;color:var(--text2)}
.cnum{font-size:20px;font-weight:650;letter-spacing:-.02em;font-variant-numeric:tabular-nums;margin-left:auto;
 min-width:30px;height:30px;line-height:30px;text-align:center;border-radius:50%}
.cmon{display:none}
.cday.today .cwd{color:var(--accent)}
.cday.today .cnum{background:var(--accent);color:#fff}
.cev{display:flex;gap:5px;align-items:baseline;padding:4px 7px;border-radius:7px;font-weight:560;
 white-space:nowrap;overflow:hidden;color:var(--text);border-left:3px solid var(--k);
 background:color-mix(in srgb,var(--k) 15%,transparent)}
.cev span{overflow:hidden;text-overflow:ellipsis}
.cev b{font-variant-numeric:tabular-nums;font-weight:700;color:var(--k)}
a.cev:hover{background:color-mix(in srgb,var(--k) 26%,transparent)}
.cev.int{--k:var(--st-int)}
.cev.appt{--k:var(--accent)}
.cev.dl{--k:var(--bad)}
.cdots{display:flex;align-items:center;gap:4px;margin-top:auto;color:var(--text2);font-size:11.5px}
.cdots i{width:8px;height:8px;border-radius:50%;background:var(--s-low)}
.cdots i.warm{background:var(--s-mid)}
.cdots i.hot{background:var(--hot)}
.cdots span{margin-left:3px}
.dayreset{margin-left:auto;font:inherit;font-size:13px;color:var(--accent);background:none;border:0;
 cursor:pointer;padding:0}
@media(max-width:760px){.cal{grid-template-columns:repeat(7,128px)}.calwrap{scroll-snap-type:x mandatory}
 .cday{scroll-snap-align:start}}
.tday{font-size:12px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--text2);
 padding:16px 0 2px 40px}
.tday:first-child{padding-top:10px}
.tday+.trow{border-top:0}
.trow.hot::before,.trow.warm::before{content:"";position:absolute;left:-18px;top:12px;bottom:12px;width:4px;
 border-radius:0 4px 4px 0;background:var(--hot)}
.trow.warm::before{background:var(--s-mid)}
.rank{color:var(--text2);font-size:13px;font-variant-numeric:tabular-nums}
.trow.hot .rank{color:var(--hot);font-weight:600}
.trow.warm .rank{color:var(--warn);font-weight:600}
.twhat{font-weight:560;letter-spacing:-.015em}
.twhy{color:var(--text2);font-size:13.5px;margin-top:2px}
.tside{text-align:right;display:flex;flex-direction:column;align-items:flex-end;gap:5px}
.tw{font-size:12.5px;color:var(--text2);white-space:nowrap}
.tw.hot{color:var(--hot);font-weight:600}
.tw.warm{color:var(--warn);font-weight:600}
.empty{color:var(--text2);margin:12px 0;font-size:14px}
.note{color:var(--text2);font-size:13px;margin:12px 2px 0}
.controls{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:16px 0 14px}
.seg-group{display:flex;flex-wrap:wrap;background:var(--chip);border-radius:999px;padding:3px;gap:2px}
.seg-group button{border:1px solid transparent;background:transparent;padding:6px 14px;border-radius:999px;font:inherit;
 font-size:13.5px;font-weight:500;color:var(--text2);cursor:pointer}
.seg-group button[aria-pressed=true]{color:var(--text);font-weight:600}
#q{flex:1;min-width:220px;padding:9px 14px;border:1px solid var(--line);border-radius:10px;
 font:inherit;font-size:14.5px;background:var(--card);color:var(--text)}
#q:focus{outline:2px solid var(--accent);outline-offset:-1px}
.list{display:flex;flex-direction:column;gap:12px}
.app{background:var(--card);border-radius:16px;padding:16px 18px;box-shadow:var(--shadow);
 scroll-margin-top:88px}
.app.flash{animation:flash 1.8s ease-out}
@keyframes flash{
 0%{box-shadow:0 0 0 3px var(--accent)}
 60%{box-shadow:0 0 0 3px var(--accent)}
 100%{box-shadow:var(--shadow)}
}
.app .head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.who{display:flex;gap:12px;align-items:flex-start;min-width:0}
.av{flex:none;width:38px;height:38px;border-radius:11px;color:#fff;font-size:14px;font-weight:650;
 letter-spacing:0;display:flex;align-items:center;justify-content:center}
.hside{display:flex;align-items:center;gap:10px;flex:none}
.app .ring{width:40px;height:40px}
.app .ring b{font-size:13.5px}
.app h3{margin:0;font-size:17px;font-weight:600;letter-spacing:-.02em}
.role{margin:2px 0 0;color:var(--text2);font-size:14px}
.pill{padding:4px 11px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap;
 color:var(--c);background:color-mix(in srgb,var(--c) 13%,transparent)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:12px}
.chip{background:var(--chip);color:var(--text2);border-radius:8px;padding:4px 9px;font-size:12.5px}
.chip.due{background:#ffe5e2;color:#c0392b;font-weight:600}
.chip.soon{background:#ffeedd;color:#b25000;font-weight:600}
.docs{display:flex;flex-wrap:wrap;gap:7px;margin-top:12px}
.doc{display:inline-flex;align-items:center;gap:5px;padding:5px 12px;border-radius:999px;font-size:13px;
 font-weight:500;color:var(--accent);text-decoration:none;transition:filter .15s}
.doc:hover{text-decoration:none}
.doc.folder{color:var(--text2)}
.doc.prep{color:var(--warn);font-weight:600;--f:color-mix(in srgb,var(--s-mid) 15%,transparent)}
/* Line icons in the text colour of the button */
.doc.pdf::before,.doc.md::before,.doc.mail::before,.doc.folder::before{content:"";width:13px;height:13px;flex:none;
 background:currentColor;-webkit-mask:var(--ic) center/contain no-repeat;mask:var(--ic) center/contain no-repeat}
.doc.pdf{--ic:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M7 3h7l5 5v11a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z'/%3E%3Cpath d='M14 3v5h5'/%3E%3C/svg%3E")}.doc.md{--ic:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect x='5' y='4' width='14' height='17' rx='2.5'/%3E%3Cpath d='M9 4V3h6v1'/%3E%3Cpath d='M8.5 12.5l2.5 2.5 4.5-5'/%3E%3C/svg%3E")}.doc.mail{--ic:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect x='3' y='5' width='18' height='14' rx='2.5'/%3E%3Cpath d='M3.5 7l8.5 6 8.5-6'/%3E%3C/svg%3E")}.doc.folder{--ic:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z'/%3E%3C/svg%3E")}
.body{margin-top:13px;border-top:1px solid var(--line);padding-top:12px;display:flex;
 flex-direction:column;gap:7px}
.f{display:grid;grid-template-columns:128px 1fr;gap:12px;font-size:14px}
.f b{color:var(--text2);font-weight:500;font-size:13px}
footer{margin-top:44px;padding-top:18px;border-top:1px solid var(--line);color:var(--text2);
 font-size:13px;line-height:1.9}
#mdview{border:0;padding:0;border-radius:16px;background:var(--card);color:var(--text);
 width:min(820px,92vw);max-height:86vh;box-shadow:0 12px 60px rgba(0,0,0,.3);overflow:hidden}
#mdview::backdrop{background:rgba(0,0,0,.42);-webkit-backdrop-filter:blur(3px);backdrop-filter:blur(3px)}
.mdhead{display:flex;justify-content:space-between;align-items:center;gap:14px;padding:14px 20px;
 border-bottom:1px solid var(--line);background:var(--navbg);position:sticky;top:0}
.mdhead strong{font-size:14.5px;font-weight:600;letter-spacing:-.015em}
.mdacts{display:flex;align-items:center;gap:14px;white-space:nowrap}
.mdacts a{font-size:13.5px}
#mdclose{border:0;background:var(--chip);color:var(--text);padding:6px 13px;border-radius:999px;
 font:inherit;font-size:13px;font-weight:500;cursor:pointer}
#mdclose:hover{background:var(--accent);color:#fff}
.mdbody{padding:6px 26px 28px;overflow-y:auto;max-height:calc(86vh - 56px);font-size:15px;line-height:1.62}
.mdbody h2{font-size:20px;margin:26px 0 8px}
.mdbody h3{font-size:16.5px;font-weight:600;letter-spacing:-.015em;margin:22px 0 6px}
.mdbody h4,.mdbody h5,.mdbody h6{font-size:14.5px;font-weight:600;color:var(--text2);margin:18px 0 4px}
.mdbody p{margin:10px 0}
.mdbody ul,.mdbody ol{margin:10px 0;padding-left:22px}
.mdbody li{margin:4px 0}
.mdbody hr{border:0;border-top:1px solid var(--line);margin:22px 0}
.mdbody blockquote{margin:14px 0;padding:2px 0 2px 16px;border-left:3px solid var(--line);color:var(--text2)}
.mdbody pre{background:var(--chip);border-radius:12px;padding:14px 16px;overflow-x:auto;
 font:500 12.5px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace}
.mdbody table{border-collapse:collapse;width:100%;margin:14px 0;font-size:14px;display:block;overflow-x:auto}
.mdbody th,.mdbody td{border-bottom:1px solid var(--line);padding:8px 12px;text-align:left;vertical-align:top}
.mdbody th{color:var(--text2);font-weight:500;font-size:13px}
.tracks{display:inline-flex;margin:0 0 18px;flex-wrap:wrap}
.tracks .tn{font-variant-numeric:tabular-nums;opacity:.6;margin-left:3px}
.ttag{display:inline-block;margin-left:8px;padding:1px 7px;border-radius:6px;font-size:11.5px;
 font-weight:500;background:#e8f0fe;color:#1a56b3;vertical-align:1px}
.chip.summer{background:#e8f0fe;color:#1a56b3;font-weight:500}
.tlcard{overflow-x:auto}
.tl{display:grid;grid-template-columns:minmax(150px,230px) repeat(var(--cols),minmax(50px,1fr));
 gap:7px 0;align-items:center;min-width:calc(170px + var(--cols) * 50px)}
.tlm{font-size:12px;color:var(--text2);text-align:center;border-left:1px solid var(--line)}
.tlm span{opacity:.55;margin-left:2px}
.tll{grid-column:1;font-size:13px;padding-right:10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tlbar{height:22px;border-radius:6px;font-size:11px;line-height:22px;padding:0 7px;white-space:nowrap;
 overflow:hidden;text-overflow:ellipsis;color:#fff;background:var(--accent);margin:0 2px}
.tlbar.window{background:#6d28d9}
.tlbar.app{background:#b25000}
@media(max-width:760px){
 .rhythm{grid-template-columns:1fr 1fr}
 .heat{grid-column:1/3;justify-self:start}
}
@media(max-width:640px){
 .hero{font-size:30px}
 .av{width:32px;height:32px;border-radius:9px;font-size:12.5px}
 .mdbody{padding:6px 18px 24px}
 .f{grid-template-columns:1fr;gap:2px}
 .trow{grid-template-columns:minmax(0,1fr);gap:4px}
 .tside code{white-space:normal;overflow-wrap:anywhere;text-align:left}
 .tside{align-items:flex-start;text-align:left;flex-direction:row;gap:10px}
 .rank{display:none}
}
#totop{position:fixed;right:max(16px,env(safe-area-inset-right));top:calc(66px + env(safe-area-inset-top));
 z-index:20;width:46px;height:46px;border-radius:50%;color:#fff;--f:rgb(var(--tint));--rim:var(--rimc);
 display:grid;place-items:center;padding:0;cursor:pointer;box-shadow:0 4px 14px rgba(0,0,0,.22);
 opacity:0;transform:translateY(-12px);pointer-events:none;transition:opacity .2s,transform .2s}
#totop.show{opacity:1;transform:none;pointer-events:auto}
#totop:focus-visible{outline:3px solid var(--text);outline-offset:2px}
@media(prefers-reduced-motion:reduce){#totop{transition:none}}
/* Liquid glass: the surface is hardly lighter than the ground, the glass shows at its edge
   (bright on top, faint at the sides, a little lighter again below). Variants only set --f
   (fill), --fi (fill image, e.g. the rainbow) and --rim (edge), never background itself. */
.act,.doc,.updbtn,.pstep,#totop,.seg-group button[aria-pressed=true]{--f:var(--gf);border:1px solid transparent;box-shadow:none;
 background:var(--fi,linear-gradient(var(--f),var(--f))) padding-box,linear-gradient(var(--card),var(--card)) padding-box,
  var(--rim,var(--rim0)) border-box}
#totop{box-shadow:0 4px 14px rgba(0,0,0,.22);--f:rgb(var(--tint));--rim:var(--rimc)}
.act:hover:not(:disabled),.doc:hover,.updbtn:hover:not(:disabled),.pstep:hover{filter:brightness(.97)}
@media(prefers-color-scheme:dark){.act:hover:not(:disabled),.doc:hover,.updbtn:hover:not(:disabled),.pstep:hover{filter:brightness(1.25)}}
"""

PREP_CSS = """
:root{--bg:#f5f5f7;--card:#fff;--line:rgba(0,0,0,.09);--text:#1d1d1f;--text2:#6e6e73;
 --accent:#0071e3;--chip:#f1f1f4;--mark:#ffeedd;--markfg:#b25000}
@media(prefers-color-scheme:dark){:root{--bg:#000;--card:#1c1c1e;--line:rgba(255,255,255,.13);
 --text:#f5f5f7;--text2:#98989d;--accent:#0a84ff;--chip:#2c2c2e;--mark:#3a2610;--markfg:#ffb561}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
 font:16px/1.55 -apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",system-ui,sans-serif;
 -webkit-font-smoothing:antialiased}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
.nav{position:sticky;top:0;z-index:5;display:flex;justify-content:space-between;align-items:center;
 gap:12px;padding:10px 16px;background:var(--card);border-bottom:1px solid var(--line);font-size:14px}
.nav span{color:var(--text2)}
.nav button{font:inherit;color:var(--accent);background:none;border:0;padding:0;cursor:pointer}
.layout{display:grid;grid-template-columns:230px minmax(0,780px);gap:32px;justify-content:center;
 padding:24px 16px 60px}
.toc{position:sticky;top:64px;align-self:start;display:flex;flex-direction:column;gap:2px;
 font-size:13.5px;max-height:calc(100vh - 80px);overflow:auto}
.toc a{color:var(--text2);padding:5px 10px;border-radius:8px}
.toc a:hover{background:var(--chip);color:var(--text);text-decoration:none}
.prep{background:var(--card);border-radius:18px;padding:8px 32px 28px;min-width:0}
.prep h1{font-size:30px;line-height:1.15;letter-spacing:-.02em;margin:28px 0 10px}
.prep h2{font-size:21px;letter-spacing:-.01em;margin:36px 0 10px;padding-top:14px;
 border-top:1px solid var(--line);scroll-margin-top:60px}
.prep h1,.prep h3{scroll-margin-top:60px}
.prep h3{font-size:17px;margin:24px 0 6px}
.prep p,.prep li{overflow-wrap:anywhere}
.prep ul,.prep ol{padding-left:22px}
.prep li{margin:4px 0}
.prep hr{border:0;border-top:1px solid var(--line);margin:28px 0}
.prep blockquote{margin:14px 0;padding:12px 16px;border-left:3px solid var(--markfg);
 background:var(--mark);border-radius:0 10px 10px 0}
.prep table{width:100%;border-collapse:collapse;font-size:14px;margin:12px 0;display:block;overflow-x:auto}
.prep th,.prep td{text-align:left;vertical-align:top;padding:8px 10px;border-bottom:1px solid var(--line)}
.prep th{color:var(--text2);font-weight:600}
.prep code{font:500 13px ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--chip);
 border-radius:5px;padding:1px 5px}
.prep pre{background:var(--chip);padding:12px;border-radius:10px;overflow-x:auto}
.src{margin-top:40px;color:var(--text2);font-size:13px}
@media(max-width:900px){.layout{grid-template-columns:minmax(0,1fr)}.toc{display:none}
 .prep{padding:4px 16px 20px;border-radius:14px}.layout{padding:12px 8px 40px}}
@media print{.nav,.toc{display:none}body{background:#fff;color:#000}
 .layout{display:block;padding:0}.prep{padding:0}.prep h2{break-after:avoid}}
"""

# Buttons of the scraped jobs, on Applications.html and Scrapes.html. They only work when
# the page comes from tools/serve_dashboard.py; from file:// they stay hidden. No confirm():
# the Opus run wants a second click, skipping has an "Undo".
ACT_JS = """
(function(){
 if(location.protocol.indexOf('http')!==0)return;
 function all(sel,el){return [].slice.call((el||document).querySelectorAll(sel))}
 all('.acts').forEach(function(e){e.hidden=false});
 var bar=document.getElementById('agentbar'),toastEl=document.getElementById('toast'),tt=null,
     known=null,mine=[],timer=null;
 function post(url){return fetch(url,{method:'POST'}).then(function(r){return r.json().then(function(j){
  if(!r.ok)throw new Error(j.error||('HTTP '+r.status));return j})})}
 function q(keys){return keys.split(' ').map(function(k){return 'key='+encodeURIComponent(k)}).join('&')}
 function kq(btn){return q(btn.dataset.keys)+(btn.dataset.kind?'&kind='+btn.dataset.kind:'')}
 function toast(text,undo){
  clearTimeout(tt);toastEl.innerHTML='';var s=document.createElement('span');s.textContent=text;toastEl.appendChild(s);
  if(undo){var b=document.createElement('button');b.textContent='Undo';b.onclick=function(){toastEl.hidden=true;undo()};toastEl.appendChild(b)}
  toastEl.hidden=false;tt=setTimeout(function(){toastEl.hidden=true},undo?10000:5000);
 }
 function hm(iso){return (iso||'').slice(11,16)}
 // The button shows what is happening to its job right now. The state comes from the
 // server (kind and keys of every running run), so it is right after a reload and in a
 // second tab as well.
 var BUSY={rank:'Scoring',apply:'Drafting',research:'Researching',pitch:'Drafting pitch',scrape:'Searching portals',deadlines:'Searching deadlines'};
 function busy(kind,keys){
  all('button[data-act='+kind+']').forEach(function(b){
   // All keys of the button must be in the run: the batch button shows only its own run,
   // not every single run of one of its jobs.
   if(!b.dataset.keys.split(' ').every(function(k){return keys.indexOf(k)>-1}))return;
   if(!b.dataset.label)b.dataset.label=b.dataset.armed||b.textContent;
   b.classList.add('busy');b.classList.remove('arm');b.textContent=BUSY[kind]||'Running';b.disabled=true;
  });
 }
 function unbusy(){all('button.busy').forEach(function(b){b.classList.remove('busy');b.disabled=false;
  b.textContent=b.dataset.label||b.textContent})}
 function dismissed(){try{return localStorage.getItem('agentbar.dismissed')}catch(e){return null}}
 function forget(id){bar.hidden=true;try{localStorage.setItem('agentbar.dismissed',id)}catch(e){}}
 function closer(id){var x=document.createElement('button');x.className='x';x.type='button';
  x.setAttribute('aria-label','Close');x.title='Close';
  x.innerHTML='<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  x.onclick=function(){forget(id)};bar.appendChild(x)}
 function line(text,href,id){
  bar.innerHTML='';var t=document.createElement('span');t.className='btxt';t.textContent=text;t.title=text;bar.appendChild(t);
  if(href){var a=document.createElement('a');a.href=href;a.textContent='View →';a.onclick=function(){forget(id)};bar.appendChild(a)}
  closer(id);bar.hidden=false;
 }
 function openRun(){var d=location.hash&&document.getElementById(location.hash.slice(1));
  if(d&&d.tagName==='DETAILS'){d.open=true;d.scrollIntoView()}}
 window.addEventListener('hashchange',openRun);openRun();
 function render(s){
  var runs=s.runs||[];
  if(runs.length){
   var id='run:'+runs.map(function(r){return r.run}).join(',');
   bar.className='agentbar run';
   if(dismissed()===id){bar.hidden=true;return}
   line(runs.length===1?('AI running: '+runs[0].label+' · since '+hm(runs[0].started))
        :(runs.length+' AI runs: '+runs.map(function(r){return r.label}).join(' · ')),null,id);
   return;
  }
  var l=s.last;bar.className='agentbar';
  if(!l||!l.finished||(Date.now()-Date.parse(l.finished))>6*3600e3||dismissed()===l.run+':done'){bar.hidden=true;return}
  if(location.pathname.slice(-12)==='Scrapes.html'&&location.hash==='#run-'+l.run){forget(l.run+':done');return}
  // A scrape has no run card; its result is in the stage New.
  if(l.kind==='scrape')try{localStorage.setItem('scrapes.stage','new')}catch(e){}
  line((l.code===0?'Done: ':'Error (code '+l.code+'): ')+l.label+' · '+hm(l.finished),
       l.kind==='scrape'?'Scrapes.html':'Scrapes.html#run-'+encodeURIComponent(l.run),l.run+':done');
 }
 // A run is finished when an ID that the page saw running or started itself is no longer
 // reported. Then reload: the page has been rebuilt by that time.
 function poll(){
  clearTimeout(timer);
  fetch('/__agent/status').then(function(r){return r.json()}).then(function(s){
   var ids=(s.runs||[]).map(function(r){return r.run});
   var watched=(known||[]).concat(mine);
   if(watched.some(function(id){return ids.indexOf(id)<0})){location.reload();return}
   known=ids;mine=mine.filter(function(id){return ids.indexOf(id)<0});
   unbusy();(s.runs||[]).forEach(function(r){busy(r.kind,r.keys||[])});
   render(s);
   if(ids.length)timer=setTimeout(poll,3000);
  }).catch(function(){timer=setTimeout(poll,8000)});
 }
 function start(kind,btn,extra){
  busy(kind,btn.dataset.keys.split(' '));
  post('/__agent?kind='+kind+'&'+q(btn.dataset.keys)+(extra||'')).then(function(j){
   mine.push(j.run);toast('Started: '+j.label+' ('+j.model+')');poll();
  }).catch(function(err){unbusy();toast('Not started: '+err.message);poll()});
 }
 function form(btn,placeholder,label,cls,submit){
  var li=btn.closest('[data-row]'),old=li.querySelector('.skipform');if(old){old.remove();return}
  var f=document.createElement('form');f.className='skipform';
  f.innerHTML='<input name=r maxlength=500><button class="act '+cls+'"></button>';
  f.r.placeholder=placeholder;f.querySelector('button').textContent=label;
  f.onsubmit=function(e){e.preventDefault();var v=f.r.value.trim();f.remove();submit(v,li)};
  f.onkeydown=function(e){if(e.key==='Escape')f.remove()};
  li.appendChild(f);f.r.focus();
 }
 document.addEventListener('click',function(e){
  var btn=e.target.closest('button[data-act]');if(!btn||btn.disabled)return;
  var act=btn.dataset.act;
  if(act==='skip'){form(btn,'Reason (optional), e.g. too far, too little hands-on work','Not interested','',function(reason,li){
   post('/__skip?'+kq(btn)+'&reason='+encodeURIComponent(reason)).then(function(){
    li.hidden=true;li.dataset.gone='1';
    toast('Skipped: '+(li.dataset.name||'job')+(reason?' ('+reason+')':''),function(){
     post('/__unskip?'+kq(btn)).then(function(){li.hidden=false;delete li.dataset.gone;toast('Restored')})
      .catch(function(err){toast('Error: '+err.message)})});
   }).catch(function(err){toast('Error: '+err.message)})});return}
  if(act==='unskip'){
   post('/__unskip?'+kq(btn)).then(function(){var li=btn.closest('[data-row]');li.hidden=true;li.dataset.gone='1';
    toast('Restored: '+(li.dataset.name||'job'))}).catch(function(err){toast('Error: '+err.message)});return}
  if(act==='chat'){e.preventDefault();post('/__agentchat?run='+encodeURIComponent(btn.dataset.run))
   .then(function(){toast('Terminal opened')}).catch(function(err){toast('Error: '+err.message)});return}
  if(act==='pitch'){form(btn,'Your sentence (optional): why this company, what you would like to do there','Draft with Opus','apply top',
   function(note){start('pitch',btn,'&note='+encodeURIComponent(note))});return}
  if(act==='apply'&&!btn.classList.contains('arm')){
   // A second click is needed: an Opus run costs money and creates files.
   var label=btn.textContent;btn.dataset.armed=label;btn.classList.add('arm');btn.textContent='Sure? Start Opus run';
   setTimeout(function(){if(btn.classList.contains('arm')){btn.classList.remove('arm');btn.textContent=label}},4000);return}
  btn.classList.remove('arm');
  start(act,btn);
 });
 poll();
})();
"""

# Track switch of Scrapes.html (the main page has its own in JS).
SCRAPES_JS = """
(function(){
 function all(sel,el){return [].slice.call((el||document).querySelectorAll(sel))}
 function store(k,v){try{if(v===undefined)return localStorage.getItem(k);localStorage.setItem(k,v)}catch(e){return null}}
 var tbtns=all('#tracks button'),steps=all('#pline .pstep'),fits=all('#ffit button'),srcs=all('#fsrc button'),
     fq=document.getElementById('fq'),fsort=document.getElementById('fsort'),fstale=document.getElementById('fstale'),
     track=store('scrapes.track')||'all',stage=store('scrapes.stage')||'new';
 if(!steps.some(function(b){return b.dataset.stage===stage}))stage='new';
 function on(btns,attr){return btns.filter(function(b){return b.getAttribute('aria-pressed')==='true'}).map(function(b){return b.dataset[attr]})}
 function visible(li){
  if(li.dataset.gone)return false;
  var t=fq.value.toLowerCase().trim();
  if(li.dataset.stale==='1'&&fstale.getAttribute('aria-pressed')!=='true')return false;
  return (track==='all'||li.dataset.track===track)&&on(fits,'fit').indexOf(li.dataset.fit)>-1&&
   on(srcs,'src').indexOf(li.dataset.src)>-1&&(!t||(li.dataset.text||'').indexOf(t)>-1);
 }
 // Order "to suit the stage": New by date, Scored by fit, else as built.
 function key(li,mode){
  if(mode==='score')return -(+li.dataset.score||0);
  if(mode==='deadline')return li.dataset.deadline||'9999';
  if(mode==='posted')return li.dataset.posted?'0'+(99999999-+li.dataset.posted.replace(/-/g,'')):'1';
  return +li.dataset.i;
 }
 all('.stage .slist').forEach(function(ol){all('li',ol).forEach(function(li,i){li.dataset.i=i})});
 function apply(){
  tbtns.forEach(function(b){b.setAttribute('aria-pressed',b.dataset.track===track)});
  steps.forEach(function(b){b.setAttribute('aria-pressed',b.dataset.stage===stage)});
  var mode=fsort.value;
  all('.stage').forEach(function(sec){
   var ol=sec.querySelector('.slist'),lis=all('li[data-row]',ol),n=0;
   if(mode!=='auto'){lis.sort(function(a,b){var x=key(a,mode),y=key(b,mode);return x<y?-1:x>y?1:0}).forEach(function(li){ol.appendChild(li)})}
   else lis.sort(function(a,b){return a.dataset.i-b.dataset.i}).forEach(function(li){ol.appendChild(li)});
   lis.forEach(function(li){var ok=visible(li);li.hidden=!ok;if(ok)n++});
   var st=document.querySelector('.pstep[data-stage='+sec.dataset.stage+'] .pn');if(st)st.textContent=n;
   sec.hidden=sec.dataset.stage!==stage;
   sec.querySelector('.sempty').hidden=n>0;
  });
  all('.hist,.stage button[data-track]').forEach(function(el){el.hidden=!(track==='all'||el.dataset.track===track)});
  store('scrapes.track',track);store('scrapes.stage',stage);
 }
 tbtns.forEach(function(b){b.onclick=function(){track=b.dataset.track;apply()}});
 steps.forEach(function(b){b.onclick=function(){stage=b.dataset.stage;apply()}});
 fits.concat(srcs,[fstale]).forEach(function(b){b.onclick=function(){
  b.setAttribute('aria-pressed',b.getAttribute('aria-pressed')!=='true');apply()}});
 fq.oninput=apply;fsort.onchange=apply;
 apply();
})();
"""

JS = """
(function(){
 function all(sel){return [].slice.call(document.querySelectorAll(sel))}
 var q=document.getElementById('q'),btns=all('#modes button'),tbtns=all('#tracks button'),
     apps=all('.app[data-group]'),jobs=all('.app.job'),todos=all('.trow[data-track]'),
     count=document.getElementById('count'),mode='all',track='all',day=null,
     days=all('.cday[data-day]'),dayreset=document.getElementById('dayreset'),
     cal=document.querySelector('.cal'),today=cal?cal.dataset.today:'';
 // "Today" also shows what is overdue, as the list does under "Today".
 function onDay(t){var due=t.dataset.due;return !!due&&(due===day||(day===today&&due<today))}
 // The chosen track is a convenience per browser; without storage (private window,
 // blocked) the page simply starts with "All".
 try{var saved=localStorage.getItem('applications.track');
  if(saved&&tbtns.some(function(b){return b.dataset.track===saved}))track=saved;}catch(e){}
 function inTrack(el){return track==='all'||el.dataset.track===track}
 function apply(){
  var term=(q.value||'').toLowerCase().trim(),shown=0;
  apps.forEach(function(a){
   var ok=inTrack(a)&&(mode==='all'||a.dataset.group===mode)&&(!term||a.dataset.text.indexOf(term)>-1);
   a.hidden=!ok; if(ok)shown++;
  });
  count.textContent=shown+(shown===1?' entry':' entries');
  document.getElementById('appsempty').hidden=shown>0;
  var jn=0; jobs.forEach(function(j){j.hidden=!inTrack(j); if(!j.hidden)jn++;});
  document.getElementById('jobsempty').hidden=jn>0;
  var tn=0,later=0; todos.forEach(function(t){
   var soon=t.classList.contains('soon'),
       ok=inTrack(t)&&(day?onDay(t):(soon||later<8)); t.hidden=!ok;
   t.classList.toggle('first',ok&&tn===0);
   if(ok){tn++; if(!soon)later++; t.querySelector('.rank').textContent=tn;}
  });
  // A day heading without a visible entry below it disappears too.
  all('.tday').forEach(function(h){
   var n=h.nextElementSibling,any=false;
   while(n&&n.classList.contains('trow')){if(!n.hidden)any=true;n=n.nextElementSibling}
   h.hidden=!any;
  });
  var empty=document.getElementById('todoempty'); empty.hidden=tn>0;
  if(!empty.dataset.base)empty.dataset.base=empty.innerHTML;
  empty.innerHTML=empty.dataset.base; var selName='';
  all('.view').forEach(function(v){v.hidden=v.dataset.view!==track});
  fitChips();
  all('.tlsec').forEach(function(s){s.hidden=!inTrack(s)});
  all('.scrape').forEach(function(s){s.hidden=!inTrack(s)});
  all('.cev,.cdots i').forEach(function(e){e.hidden=!inTrack(e)});
  // Per track: count what is visible on that day; empty days show "free".
  days.forEach(function(c){
   var dots=[].slice.call(c.querySelectorAll('.cdots i')).filter(function(i){return !i.hidden}).length,
       chips=[].slice.call(c.querySelectorAll('.cev')).filter(function(e){return !e.hidden}).length,
       box=c.querySelector('.cdots'),has=dots+chips>0;
   if(box){box.hidden=!dots; box.querySelector('span').textContent=dots+(dots===1?' To-do':' To-dos');}
   c.querySelector('.cfree').hidden=has;
   c.classList.toggle('has',has); c.classList.toggle('sel',c.dataset.day===day);
   c.setAttribute('role','button'); c.tabIndex=0;
   if(c.dataset.day===day)selName=c.querySelector('.cwd').textContent+' '+c.getAttribute('aria-label').replace('To-dos on ','');
  });
  if(day&&!tn)empty.innerHTML='<b>'+selName+'</b>: nothing due. A free day.';
  dayreset.hidden=!day;
  var hs=document.getElementById('herosub'); hs.textContent=hs.dataset[track];
 }
 // Cuts the company chips of the pipeline to two lines, the rest as "+N". Measured on the
 // visible view; hidden ones have no layout position.
 function fitChips(){
  all('.view:not([hidden]) .pchips').forEach(function(box){
   var chips=[].slice.call(box.querySelectorAll('a.pchip')),more=box.querySelector('.more');
   chips.forEach(function(c){c.hidden=false}); more.hidden=true;
   if(!chips.length)return;
   var row2=null,top=chips[0].offsetTop;
   function third(el){
    if(row2===null)return false;
    return el.offsetTop>row2;
   }
   chips.forEach(function(c){if(row2===null&&c.offsetTop>top)row2=c.offsetTop});
   var k=chips.filter(function(c){return !third(c)}).length;
   if(k===chips.length)return;
   chips.forEach(function(c,i){c.hidden=i>=k});
   more.hidden=false;
   while(true){
    more.textContent='+'+(chips.length-k);
    if(!third(more)||k===0)break;
    k--; chips[k].hidden=true;
   }
  });
 }
 var fitT; window.addEventListener('resize',function(){clearTimeout(fitT);fitT=setTimeout(fitChips,80)});
 function setTrack(t){
  track=t; day=null; tbtns.forEach(function(x){x.setAttribute('aria-pressed',String(x.dataset.track===t))});
  try{localStorage.setItem('applications.track',t);}catch(e){}
  apply();
 }
 q.addEventListener('input',apply);
 // If the tab stays open over night, "today" and "tomorrow" are wrong. Over the local
 // server the page then reloads and the server builds it fresh.
 function staleDay(){var m=document.querySelector('meta[name=built]'),n=new Date(),
  d=n.getFullYear()+'-'+String(n.getMonth()+1).padStart(2,'0')+'-'+String(n.getDate()).padStart(2,'0');
  return m&&m.content<d}
 document.addEventListener('visibilitychange',function(){
  if(!document.hidden&&location.protocol.indexOf('http')===0&&staleDay())location.reload()});
 // Calendar strip: a click on a day shows only its to-dos, a second click (or "Show all
 // days") undoes that. Chips are links of their own.
 function pickDay(c){day=day===c.dataset.day?null:c.dataset.day; apply();
  if(day)document.querySelector('.card.todo').scrollIntoView({behavior:'smooth',block:'nearest'});}
 days.forEach(function(c){
  c.addEventListener('click',function(e){if(!e.target.closest('a'))pickDay(c)});
  c.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();pickDay(c)}});
 });
 dayreset.addEventListener('click',function(){day=null;apply()});
 btns.forEach(function(b){b.addEventListener('click',function(){
  mode=b.dataset.mode; btns.forEach(function(x){x.setAttribute('aria-pressed',String(x===b))}); apply();
 })});
 tbtns.forEach(function(b){b.addEventListener('click',function(){setTrack(b.dataset.track)})});
 setTrack(track);

 // Jump from "Next up" to the application: reset the filters, otherwise the anchor may
 // point to a card that is hidden right now.
 document.addEventListener('click',function(e){
  var a=e.target.closest&&e.target.closest('a.jump'); if(!a)return;
  e.preventDefault();
  var el=document.querySelector(a.getAttribute('href')); if(!el)return;
  q.value=''; mode='all';
  btns.forEach(function(x){x.setAttribute('aria-pressed',String(x.dataset.mode==='all'))});
  if(el.dataset.track&&!inTrack(el))setTrack('all'); else apply();
  el.scrollIntoView({behavior:'smooth',block:'center'});
  el.classList.remove('flash'); void el.offsetWidth; el.classList.add('flash');
 });

 // Preview of the Markdown files.
 var dlg=document.getElementById('mdview');
 if(dlg&&dlg.showModal){
  document.addEventListener('click',function(e){
   var a=e.target.closest&&e.target.closest('a[data-preview]'); if(!a)return;
   var src=document.getElementById(a.dataset.preview); if(!src)return;
   e.preventDefault();
   document.getElementById('mdtitle').textContent=src.dataset.title;
   document.getElementById('mdopen').setAttribute('href',src.dataset.href);
   var body=document.getElementById('mdbody');
   body.innerHTML=src.innerHTML; body.scrollTop=0;
   dlg.showModal();
  });
  document.getElementById('mdclose').addEventListener('click',function(){dlg.close()});
  dlg.addEventListener('click',function(e){if(e.target===dlg)dlg.close()});
 }

 // To-the-top button: appears after scrolling one screen height.
 var top=document.getElementById('totop');
 if(top){
  var still=window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches;
  var sync=function(){top.classList.toggle('show',window.scrollY>window.innerHeight)};
  window.addEventListener('scroll',sync,{passive:true}); sync();
  top.addEventListener('click',function(){window.scrollTo({top:0,behavior:still?'auto':'smooth'})});
 }
})();
(function(){
 var b=document.getElementById('updbtn');
 if(!b||location.protocol.indexOf('http')!==0) return;
 // Mail check: starts the run in the background and asks for its state every 3 s. If one
 // is running at load time (button in another tab, terminal), the page joins it. Done
 // means reload, because the script has rebuilt the page.
 var s=document.getElementById('smartbtn');
 if(s){
  s.hidden=false;
  var label=s.textContent, t0=null, timer=null;
  var mmss=function(ms){var x=Math.max(0,Math.round(ms/1000));return Math.floor(x/60)+':'+String(x%60).padStart(2,'0')};
  var poll=function(){
   fetch('/__smart/status').then(function(r){return r.json()}).then(function(j){
    if(j.running){
     if(!t0) t0=j.started?Date.parse(j.started):Date.now();
     s.disabled=true; s.classList.add('busy'); s.textContent='Reading mail\u2026 '+mmss(Date.now()-t0);
     timer=setTimeout(poll,3000); return;
    }
    if(t0===null) return;
    if(j.ok){ location.reload(); return; }
    s.disabled=false; s.classList.remove('busy'); s.textContent='Error \u2013 try again?'; s.title=j.summary||'see logs/smart-update.log';
   }).catch(function(){ timer=setTimeout(poll,5000); });
  };
  s.addEventListener('click',function(e){
   s.disabled=true; s.textContent='Starting\u2026';
   fetch('/__smart?effort='+(e.shiftKey?'high':'medium'),{method:'POST'}).then(function(r){
    return r.json().then(function(j){ if(!r.ok&&r.status!==409) throw new Error(j.error||r.status); });
   }).then(function(){ t0=Date.now(); poll(); }).catch(function(err){
    s.disabled=false; s.classList.remove('busy'); s.textContent='Error \u2013 try again?'; s.title=String(err.message||err);
   });
  });
  fetch('/__smart/status').then(function(r){return r.json()}).then(function(j){
   if(j.running){ t0=j.started?Date.parse(j.started):Date.now(); poll(); }
  }).catch(function(){});
 }
 // Tracker proposals: "looks right" records and reloads, "Discuss in chat" opens a
 // terminal. Errors are shown below the proposal, not in a dialog.
 var say=function(btn,msg){var li=btn.closest('li'),e=li.querySelector('.mcacterr');
  if(!e){e=document.createElement('span');e.className='mcacterr';li.appendChild(e)} e.textContent=msg};
 document.querySelectorAll('[data-approve],[data-chat]').forEach(function(btn){
  btn.hidden=false;
  btn.addEventListener('click',function(){
   var yes=btn.hasAttribute('data-approve'), label=btn.innerHTML;
   btn.disabled=true; btn.textContent=yes?'Recording\u2026':'Opening\u2026';
   fetch((yes?'/__approve?id=':'/__chat?id=')+encodeURIComponent(btn.dataset.approve||btn.dataset.chat),{method:'POST'})
   .then(function(r){return r.json().then(function(j){ if(!r.ok) throw new Error(j.error+(j.command?' '+j.command:'')); return j; });})
   .then(function(){ if(yes){ location.reload(); } else { btn.disabled=false; btn.innerHTML=label; } })
   .catch(function(err){ btn.disabled=false; btn.innerHTML=label; say(btn,String(err.message||err)); });
  });
 });
 b.hidden=false;
 b.addEventListener('click',function(){
  b.disabled=true; b.textContent='Refreshing\u2026';
  fetch('/__update',{method:'POST'}).then(function(r){
   return r.json().then(function(j){ if(!r.ok) throw new Error(j.error||r.status); });
  }).then(function(){ location.reload(); }).catch(function(e){
   b.disabled=false; b.textContent='Error \u2013 try again?'; b.title=String(e.message||e);
  });
 });
})();
"""


# ---------------------------------------------------------------------------
# Jobs.html: every job exactly once, from the find to the outcome
# ---------------------------------------------------------------------------
# A "job" here is a tracker row, an open find from seen_jobs.json or a shortlisted company
# from outreach/companies.json, never two of them for the same thing. They are connected
# only through the tracker column `ref` and the ad_id (tools/tracker_ref.py), never by
# name. For rows without a `ref` the strict comparison in open_jobs() excludes duplicates.

JOBS_PAGE = "Jobs.html"
JOBS_TEMPLATE = os.path.join(ROOT, "tools", "jobs_template.html")

# Seven phases. The tracker status stays as it is in the CSV.
STAGE_OF = {"drafted": "draft", "applied": "sent", "waiting": "sent",
            "interview": "interview", "feedback": "interview", "offer": "offer"}
ARCHIVE_SUB = {"rejected": "Rejected", "no_response": "No response", "no response": "No response",
               "withdrawn": "Withdrawn", "offer_declined": "Declined", "offer declined": "Declined",
               "on_hold": "On hold", "hired": "Hired"}
STAGE_SUB = {"waiting": "Reply pending", "feedback": "Decision pending"}
PORTAL_WORD = {"jobbank-search": "Jobbank", "jobindex-search": "Jobindex", "linkedin-search": "LinkedIn",
               "freehire-search": "freehire", "englishjobs-search": "englishjobs", "thehub-search": "The Hub",
               "jobdanmark-search": "Jobdanmark", "jobnet-search": "Jobnet",
               "gmail-linkedin-suggestions": "LinkedIn email", "gmail-career-portal": "Career portal email",
               "company-site": "Company site", "websearch": "Web search"}
# From here on an unranked find counts as left lying.
STALE_DAYS = 7


def note_event(part):
    """Label of a dated part of the notes, for the timeline. The withdrawal first: its note
    quotes the subject of the email, which is often called "rejection" or "interview"."""
    low = part.lower()
    for words, label in ((("withdrawn", "withdrawal"), "Withdrawn"),
                         (("rejection", "rejected"), "Rejected"),
                         (("applied", "sent "), "Sent"),
                         (("appointment", "invitation", "interview"), "Interview / appointment"),
                         (("application received", "receipt"), "Receipt confirmed"),
                         (("gmail-sync",), "Email recognised"),
                         (("draft",), "Draft"),
                         (("follow-up", "followed up"), "Follow-up"),
                         (("archived",), "Archived")):
        if any(w in low for w in words):
            return label
    return "Note"


def note_events(notes):
    out = []
    for part in (notes or "").split(" | "):
        m = NOTE_DATE_RE.search(part)
        d = parse_date(m.group(1)) if m else None
        if d:
            text = re.sub(r"\s+", " ", part.replace(m.group(1), "")).strip(" :-")
            out.append((d, note_event(part), trunc(text, 140)))
    return out


def job_id(prefix, value, used):
    base = prefix + ":" + (re.sub(r"[^a-z0-9:._-]+", "-", (value or "").lower()).strip("-") or "x")
    out, k = base, 2
    while out in used:
        out, k = "%s~%d" % (base, k), k + 1
    used.add(out)
    return out


def found_events(job):
    ev = []
    fs = parse_date(job.get("first_seen"))
    if fs:
        ev.append((fs, "Found", "Scrape " + PORTAL_WORD.get(job.get("portal"), job.get("portal") or "")))
    rd, score = parse_date(job.get("rank_date")), rank_score(job)
    if rd and score is not None:
        ev.append((rd, "Scored: %d" % round(score), "AI run score"))
    return ev


def place_of(job):
    return job.get("location") or job.get("place") or ""


def doc(kind, label, href):
    return {"t": kind, "label": label, "href": href}


def row_docs(row, info):
    """Documents of an application as links: PDFs, Gmail draft, ad, prep, folder."""
    out = []
    for field, word in (("cv_file", "CV"), ("cover_letter_file", "Cover letter")):
        value = (row.get(field) or "").strip()
        if not value:
            continue
        if value.endswith("email.md"):
            path = os.path.join(ROOT, value)
            compose = os.path.exists(path) and gmail_compose(read_text(path))
            if compose:
                out.append(doc("mail", "Open in Gmail", compose))
            out.append(doc("md", "Pitch email", link(value)))
            continue
        pdf = re.sub(r"\.tex$", ".pdf", value)
        if os.path.exists(os.path.join(ROOT, pdf)):
            out.append(doc("pdf", word, link(pdf)))
    src = (row.get("source") or "").strip()
    if src.startswith("http"):
        out.append(doc("web", "Ad", src))
    for label, rel in (info or {}).get("preps") or []:
        out.append(doc("prep", label, link(rel)))
    for label in ("Job ad", "Outcome/notes"):
        rel = ((info or {}).get("files") or {}).get(label)
        if rel:
            out.append(doc("md", label, link(rel)))
    if (info or {}).get("folder"):
        out.append(doc("dir", "Folder", link(os.path.join("documents", "applications", info["folder"]))))
    return out


# Buttons on Jobs.html. "mark" records without Claude (POST /__mark,
# tools/tracker_actions.py), "agent" starts an AI run (POST /__agent, tools/agent_job.py),
# "link" opens something. None of them only copies a command.
MARK_TITLE = {"sent": "Hold down once you have sent it: tracker to applied with today's date, "
                      "note in outcome.md. Sends nothing itself.",
              "followed-up": "Hold down once you have followed up: note in the tracker and in outcome.md, "
                             "the draft becomes followup_<date>.md."}


def mark_act(what, key):
    return {"t": "mark", "what": what, "keys": [key], "label": tracker_actions.WHAT[what].capitalize(), "title": MARK_TITLE[what]}


def outcome_act(key):
    """ "Record": your sentence about what happened, as a headless /outcome."""
    return {"t": "agent", "kind": "outcome", "keys": [key], "label": "Record",
            "note": {"ph": "What happened? e.g. rejection by email on 2 Nov, or interview on 5 Nov at 14:00",
                     "req": True},
            "title": "/outcome with Sonnet: records your sentence in the tracker and outcome.md. Sends nothing."}


def follow_up(s, row, key):
    """A follow-up is due: first the draft (AI), then Gmail, then "Followed up". After two
    follow-ups it ends (/outcome Rule 8): then record the outcome."""
    n = tracker_actions.followups(row.get("notes"))[0]
    if n >= tracker_actions.MAX_FOLLOWUPS:
        s["next"] = ["Record the outcome", "%s · followed up %d×" % (s["next"][1], n)]
        return
    draft = tracker_actions.followup_draft(row, ROOT)
    if draft and os.path.isfile(os.path.join(ROOT, draft)):
        compose = gmail_compose(read_text(os.path.join(ROOT, draft)))
        s["docs"].insert(0, doc("md", "Follow-up email", link(draft)))
        s["act"] = {"t": "link", "label": "Open in Gmail" if compose else "Open draft",
                    "href": compose or link(draft),
                    "title": "Follow-up email with To, subject and text; you send it yourself"}
        s["act2"] = mark_act("followed-up", key)
    elif not (row.get("contact_person") or "").strip():
        # Without a contact there is nobody to write to (/outcome Step 2b): check the portal.
        s["next"] = [s["next"][0], s["next"][1] + " · no contact"]
        src = (row.get("source") or "").strip()
        if src.startswith("http"):
            s["act"] = {"t": "link", "label": "Open portal", "href": src,
                        "title": "No contact in the row: check the status in the portal"}
        s["act2"] = mark_act("followed-up", key)
    else:
        s["act"] = {"t": "agent", "kind": "followup", "keys": [key], "label": "Follow up", "confirm": True,
                    "title": "/outcome followup with Opus: follow-up draft as a file in the archive, then "
                             "\"Open in Gmail\". Sends nothing."}


def tracker_job(row, info, linked, used, outreach):
    """A tracker row as a job; `linked` are the finds of its ad."""
    status = (row.get("status") or "").strip().lower()
    stage = STAGE_OF.get(status, "archive")
    company = row.get("company") or "?"
    track = "summer" if (row.get("track") or "").strip() == "summer" or any(
        job_track(j) == "summer" for j in linked) else "main"
    ref = (row.get("ref") or "").strip()
    ini = (row.get("channel") or "").strip() == "speculative"
    fit = (row.get("fit_rating") or "").strip()
    key = tracker_actions.row_key(row)
    s = {"id": job_id("t", ref or ad_identity.listing_id(row.get("source")) or company + "-" + (row.get("role") or ""), used),
         "row": key,
         "stage": stage, "sub": STAGE_SUB.get(status) or ARCHIVE_SUB.get(status), "co": esc(company),
         "role": esc(row.get("role")), "track": track, "ini": ini, "ref": ref,
         "fit": round(float(fit)) if re.fullmatch(r"\d{1,3}(\.\d+)?", fit) else None,
         "src": "Speculative" if ini else "Ad" + (" · " + PORTAL_WORD.get(linked[0].get("portal"), "")
                                                    if linked else ""),
         "docs": row_docs(row, info)}
    if (row.get("contact_person") or "").strip():
        s["contact"] = esc(trunc(row["contact_person"].strip(), 80))
    if linked:
        place = next((place_of(j) for j in linked if place_of(j)), "")
        if place:
            s["place"] = esc(place)
            s["visa"] = needs_visa(place)
    elif ref.startswith("outreach:") and ref[9:] in outreach:
        s["place"] = esc(outreach[ref[9:]].get("location"))
    deadline = parse_date(row.get("deadline"))
    if deadline:
        s["deadline"] = deadline.isoformat()

    ev = []
    for j in linked:
        ev += found_events(j)
    notes = note_events(row.get("notes"))
    since = parse_date(row.get("date"))
    if since and not any(label in ("Sent", "Draft") for _, label, _ in notes):
        ev.append((since, "Draft" if status == "drafted" else "Sent", "Tracker"))
    ev += notes
    # Duplicates out; the order within a day stays: found, scored, tracker, notes.
    ev = sorted(dict.fromkeys(ev), key=lambda e: e[0])
    s["ev"] = [[d.isoformat(), esc(label), esc(src)] for d, label, src in ev]

    dated = [d for d in (parse_date(x) for x in NOTE_DATE_RE.findall(row.get("notes") or "")) if d and d <= TODAY]
    last = max(dated + ([since] if since else [])) if (dated or since) else None
    if stage == "draft":
        s["next"] = ["Send", ("Deadline " + deadline.strftime("%d %b")) if deadline
                     else ("Draft since " + since.strftime("%d %b") if since else "check documents")]
        s["hot"] = bool(deadline and (deadline - TODAY).days <= 3)
        mail = next((d["href"] for d in s["docs"] if d["t"] == "mail"), None)
        if mail:
            # A pitch goes out from Gmail; afterwards "Sent" records it.
            s["act"] = {"t": "link", "label": "Open in Gmail", "href": mail,
                        "title": "Gmail with To, subject and text from email.md; you send it yourself"}
            s["act2"] = mark_act("sent", key)
        else:
            s["act"] = mark_act("sent", key)
    elif stage == "sent":
        wait = WAITING_FOLLOWUP_DAYS if status == "waiting" else FOLLOWUP_DAYS[track]
        # The wait starts again from the last follow-up (/outcome Step 2b).
        followed = parse_date(tracker_actions.followups(row.get("notes"))[1])
        ref_day = last if status == "waiting" else max(d for d in (since, followed) if d) if (since or followed) else None
        if ref_day and (TODAY - ref_day).days >= wait:
            s["follow"] = (ref_day + dt.timedelta(days=wait)).isoformat()
            s["next"] = ["Follow up", "%d days silent" % (TODAY - ref_day).days]
            s["hot"] = True
            follow_up(s, row, key)
        else:
            s["next"] = ["Wait", "since " + ref_day.strftime("%d %b") if ref_day else ""]
            if ref_day:
                s["followAt"] = (ref_day + dt.timedelta(days=wait)).isoformat()
    elif stage == "interview":
        day, time = next_appointment(row.get("notes"))
        preps = (info or {}).get("preps") or []
        prep = ({"t": "link", "label": "Prep", "href": link(preps[0][1])} if preps else
                {"t": "agent", "kind": "interview", "keys": [key], "label": "Prepare", "confirm": True,
                 "title": "/interview with Opus: prep pack in the archive, then the link \"Prep\""})
        if day and day >= TODAY:
            s["appointment"] = day.isoformat() + (" " + time if time else "")
            s["next"] = ["%s %s%s" % (WEEKDAYS[day.weekday()], day.strftime("%d %b"),
                                      " · " + time if time else ""), "Interview"]
            s["hot"] = (day - TODAY).days <= 2
            s["act"] = prep
        elif status == "feedback":
            if last and (TODAY - last).days >= WAITING_FOLLOWUP_DAYS:
                s["follow"] = (last + dt.timedelta(days=WAITING_FOLLOWUP_DAYS)).isoformat()
                s["next"] = ["Follow up", "decision open for %d days" % (TODAY - last).days]
                follow_up(s, row, key)
            else:
                s["next"] = ["Decision open", "last " + last.strftime("%d %b") if last else ""]
        else:
            s["next"] = ["Fix a date", "invited, no date yet"]
            s["act"] = prep
    elif stage == "offer":
        s["next"] = ["Answer the offer", ""]
        s["hot"] = True
    else:
        s["next"] = [s["sub"] or "Archive", last.strftime("%d %b") if last else ""]
    if stage != "archive":
        s["more"] = [outcome_act(key)]
    return s


def found_job(job, key, used, archived=False):
    """A find without an application: new, scored or (skipped by hand) archive."""
    score = rank_score(job)
    ad = job.get("ad_id") or job.get("listing_id") or ad_identity.listing_id(job.get("url"))
    stage = "archive" if archived else ("new" if score is None else "scored")
    s = {"id": job_id("a", ad or key, used), "stage": stage, "co": esc(job.get("company")),
         "role": esc(job.get("title")), "track": job_track(job), "ini": False,
         "fit": round(score) if score is not None else None,
         "src": "Ad · " + PORTAL_WORD.get(job.get("portal"), job.get("portal") or "?"),
         "docs": [doc("web", "Ad", job["url"])] if (job.get("url") or "").startswith("http") else [],
         "ev": [[d.isoformat(), esc(label), esc(src)] for d, label, src in found_events(job)]}
    if place_of(job):
        s["place"] = esc(place_of(job))
        s["visa"] = needs_visa(place_of(job))
    if job.get("pay") == "unpaid":
        s["unpaid"] = True
    if job.get("strengths"):
        s["why"] = esc(" · ".join(job["strengths"][:2]))
        if job.get("gaps"):
            s["gap"] = esc(job["gaps"][0])
    elif job.get("note"):
        # From /scrape: for example an ad behind a university login (needs_login).
        s["why"] = esc(("Check by hand: " if job.get("needs_login") else "") + job["note"])
    deadline = parse_date(job.get("deadline"))
    if deadline and deadline >= TODAY:
        s["deadline"] = deadline.isoformat()
    if archived:
        s["sub"] = "Not interested"
        reason = (job.get("skip_reason") or "").split(":", 1)
        sd = parse_date(job.get("skip_date"))
        s["next"] = ["Not interested", esc(reason[1].strip() if len(reason) > 1 else "by you")]
        if sd:
            s["ev"].append([sd.isoformat(), "Not interested", "by you"])
        s["unskip"] = {"kind": "job", "keys": [key]}
        return s
    fs = parse_date(job.get("first_seen"))
    age = (TODAY - fs).days if fs else None
    s["skip"] = {"kind": "job", "keys": [key]}
    if stage == "new":
        s["age"], s["stale"] = age, bool(age and age > STALE_DAYS)
        s["next"] = ["Score it", ("found %d days ago" % age) if age else "found today"]
        s["act"] = {"t": "agent", "kind": "rank", "keys": [key], "label": "Score",
                    "title": "/rank with Sonnet: score from the whole ad"}
    else:
        s["next"] = ["Apply", ("Deadline " + deadline.strftime("%d %b")) if s.get("deadline") else job_fit(job)[1]]
        s["hot"] = bool(s.get("deadline") and (deadline - TODAY).days <= 5)
        s["act"] = {"t": "agent", "kind": "apply", "keys": [key], "label": "Draft", "confirm": True,
                    "title": "/apply with Opus: fit check, CV, cover letter, checks, outbox. Sends nothing."}
    if not s.get("deadline"):
        s["more"] = [{"t": "agent", "kind": "deadlines", "keys": [key], "label": "Check deadline",
                      "title": "Haiku reads the ad: deadline or \"closed\" goes to seen_jobs.json"}]
    return s


def outreach_job(slug, c, used):
    """A shortlisted company from /outreach without a tracker row."""
    pitch = c.get("pitchability") if isinstance(c.get("pitchability"), (int, float)) else None
    drafted = c.get("verdict") == "drafted"
    s = {"id": job_id("o", slug, used), "stage": "draft" if drafted else "scored",
         "co": esc(c.get("name") or slug), "role": esc(trunc(c.get("what_they_do") or c.get("sector") or "", 110)),
         "track": "main", "ini": True, "fit": round(pitch) if pitch is not None else None,
         "src": "Speculative", "place": esc(c.get("location")), "why": esc(c.get("reason")),
         "contact": esc(trunc(c.get("contact_person") or "", 80)) or None, "docs": [],
         "ev": [[d.isoformat(), "Researched", "AI run research"]
                for d in [parse_date(c.get("first_seen"))] if d]}
    if c.get("url"):
        s["docs"].append(doc("web", "Website", c["url"]))
    folder = outreach_folder(slug, c.get("name"))
    compose, dossier = None, False
    if folder:
        email = os.path.join(OUTREACH_DOCS, folder, "email.md")
        compose = gmail_compose(read_text(email)) if os.path.exists(email) else None
        if compose:
            s["docs"].append(doc("mail", "Open in Gmail", compose))
        dossier = os.path.exists(os.path.join(OUTREACH_DOCS, folder, "dossier.md"))
        if dossier:
            s["docs"].append(doc("md", "Dossier", link(os.path.join("documents", "outreach", folder, "dossier.md"))))
        s["docs"].append(doc("dir", "Folder", link(os.path.join("documents", "outreach", folder))))
    if drafted:
        # Without a tracker row (Step 7 of the pitch run is missing) there is nothing to record.
        s["next"] = ["Send pitch", "draft is ready, no tracker row"]
        if compose:
            s["act"] = {"t": "link", "label": "Open in Gmail", "href": compose,
                        "title": "Gmail with To, subject and text from email.md; you send it yourself"}
    else:
        s["next"] = ["Write pitch", "pitchability %d" % pitch if pitch is not None else ""]
        s["act"] = {"t": "agent", "kind": "pitch", "keys": [slug], "label": "Pitch", "confirm": True,
                    "note": {"ph": "Your sentence (optional): why this company, what you would like to do there", "req": False},
                    "title": "/outreach with Opus: dossier, email.md, tracker row. Sends nothing."}
        if not dossier:
            s["more"] = [{"t": "agent", "kind": "research", "keys": [slug], "label": "Research",
                          "title": "/outreach Step 4 and 5 with Sonnet: dossier and contacts, no email yet"}]
    s["skip"] = {"kind": "outreach", "keys": [slug]}
    return s


def all_jobs(rows, seen, folders=None, outreach=None):
    """All jobs, each exactly once. Order: tracker, open finds, archived finds, outreach."""
    folders = folders or {}
    outreach = load_outreach() if outreach is None else outreach
    ads, _ = ad_identity.compute_ad_ids(seen)
    for key, ad in ads.items():
        seen[key]["ad_id"] = ad
    by_ad = {}
    for key, job in seen.items():
        for ident in {job.get("ad_id"), job.get("listing_id")}:
            if ident:
                by_ad.setdefault(ident, []).append(job)
    used, out, claimed = set(), [], set()
    key_of = {id(job): key for key, job in seen.items()}
    for row in rows:
        ref = (row.get("ref") or "").strip()
        lid = ad_identity.listing_id(row.get("source"))
        linked = []
        for ident in (ref, lid):
            for job in by_ad.get(ident, []) if ident and not ident.startswith("outreach:") else []:
                if all(job is not j for j in linked):
                    linked.append(job)
        if ref.startswith("outreach:"):
            claimed.add(ref[9:])
        out.append(tracker_job(row, match_folder(row, folders), linked, used, outreach))
        out[-1]["keys"] = [key_of[id(j)] for j in linked]
    for job in open_jobs(seen, rows):
        out.append(found_job(job, key_of[id(job)], used))
    # Skipped by hand, once per ad; an ad you applied to is listed above already.
    covered = ad_identity.applied_ids(seen, rows)
    gone = set()
    for key, job in seen.items():
        if not (job.get("skip_reason") or "").startswith("skipped by hand") or ad_identity.is_applied(job, covered):
            continue
        ad = job.get("ad_id") or key
        if ad not in gone:
            gone.add(ad)
            out.append(found_job(job, key, used, archived=True))
    for slug, c in outreach.items():
        if c.get("verdict") in ("shortlisted", "drafted") and slug not in claimed:
            out.append(outreach_job(slug, c, used))
    return out


def today_todos(path=None):
    """Open entries of todos.json with their position in the file: the tick in the agenda
    (POST /__todo) hits exactly this entry and checks `what` on the way."""
    try:
        with open(path or TODOS_PATH, encoding="utf-8") as fh:
            items = json.load(fh).get("todos", [])
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for i, t in enumerate(items if isinstance(items, list) else []):
        if not isinstance(t, dict) or t.get("done") or not t.get("what"):
            continue
        out.append({"i": i, "what": t["what"], "why": t.get("why") or "", "due": (t.get("due") or "")[:16] or None,
                    "href": t.get("href") or "", "hint": t.get("hint") or "", "kind": t.get("kind") or "",
                    "track": "summer" if t.get("track") == "summer" else "main",
                    "smart": t.get("source") == "smart-update", "job": (t.get("job") or "").strip()})
    return out


def today_stats(rows):
    """Weekly goal and three numbers: sent this week and in total, share with an interview."""
    monday = TODAY - dt.timedelta(days=TODAY.weekday())
    sent = [r for r in rows if (r.get("status") or "").strip().lower() not in ("drafted", "")]
    week = sum(1 for r in sent if (parse_date(r.get("date")) or dt.date.min) >= monday)
    talked = sum(1 for r in sent if (r.get("status") or "").strip().lower() in
                 ("interview", "feedback", "offer", "hired", "offer_declined")
                 or re.search(r"Interview|Appointment:", r.get("notes") or ""))
    return {"week": week, "goal": WEEKLY_GOAL, "sent": len(sent), "rate": round(100 * talked / len(sent)) if sent else 0}


AGENT_WORD = {"rank": "Score", "apply": "Documents", "research": "Research", "pitch": "Pitch",
              "scrape": "Search", "deadlines": "Check deadlines", "followup": "Follow-up",
              "interview": "Prep", "outcome": "Record"}


def job_acts(s):
    return [a for a in [s.get("act"), s.get("act2")] + (s.get("more") or []) if a]


def own_keys(s):
    """The keys of a job's buttons: tracker row, ads, outreach slug."""
    out = [s["row"]] if s.get("row") else []
    for a in job_acts(s) + [s.get("skip") or s.get("unskip") or {}]:
        out += a.get("keys") or []
    return out


def last_failures(data, runs):
    """If the latest AI run of a job failed and the job still has the button for it, the job
    shows that with the reason (s["fail"]) instead of only the button again."""
    for s in data:
        keys = set(s.get("keys") or []) | set(own_keys(s))
        kinds = {a.get("kind") for a in job_acts(s) if a.get("t") == "agent"}
        r = next((r for r in runs if keys & set(r.get("keys") or []) and r.get("kind") != "scrape"), None)
        if not r or r.get("code") in (0, None) or r.get("kind") not in kinds:
            continue
        lines = [l.strip(" #*`") for l in (r.get("summary") or "").splitlines() if l.strip(" #*`")]
        s["fail"] = {"label": esc(r.get("label") or AGENT_WORD.get(r.get("kind"), "")), "kind": r.get("kind"),
                     "ts": r.get("started") or "", "run": r.get("run"), "chat": bool(r.get("session")),
                     "why": esc(trunc(lines[-1] if lines else "Code %s" % r.get("code"), 160))}


def job_key_map(data):
    """seen_jobs keys and outreach slugs -> job, so that a run points to its jobs."""
    out = {}
    for s in data:
        for k in s.pop("keys", []) + own_keys(s):
            out.setdefault(k, s["id"])
        if (s.get("ref") or "").startswith("outreach:"):
            out.setdefault(s["ref"][9:], s["id"])
    return out


def run_log(seen, data, limit_days=21):
    """All automatic runs, newest first: mail checks (runs.jsonl), AI runs of the buttons and
    of the scheduled routine (logs/agent-runs.jsonl, with time, also without a find or with
    an error) and scrapes, derived per day and track from first_seen (with the finds)."""
    to_id = job_key_map(data)
    co_of = {s["id"]: s.get("co") for s in data}
    out = []
    runs = smart_runs()
    for i, r in enumerate(runs):
        lines = [l for l in (r.get("summary") or "").splitlines() if l.strip()]
        started = r.get("started") or ""
        if not started and re.match(r"\d{8}-\d{6}", r.get("run") or ""):
            started = dt.datetime.strptime(r["run"][:15], "%Y%m%d-%H%M%S").isoformat()
        counts = change_counts(r.get("changes") or [])
        out.append({"t": "mail", "ts": started, "title": "Mail check", "run": r.get("run"),
                    "sub": esc(trunc(lines[0].split(": ", 1)[-1], 120)) if lines else "",
                    "res": [[None, esc(counts)]], "fail": r.get("ok") is False,
                    "body": run_body(r, i == 0)})
    # Finds per day and track, from first_seen. A scrape is exactly one line: if the run is
    # in the log it carries its finds; only a day without a run (/scrape in the terminal)
    # gets a line of its own without a time.
    since = (TODAY - dt.timedelta(days=limit_days)).isoformat()
    days = collections.defaultdict(list)
    for key, j in seen.items():
        if (j.get("first_seen") or "") >= since:
            days[(j["first_seen"], job_track(j))].append(key)

    def found(keys):
        kept = [k for k in keys if seen[k].get("status") not in ("skipped", "expired")]
        res = [[to_id.get(k), esc(seen[k].get("company"))] for k in kept[:6]] \
            + ([[None, "+%d more" % (len(kept) - 6)]] if len(kept) > 6 else [])
        return "%d seen for the first time, %d sorted out" % (len(keys), len(keys) - len(kept)), res

    for r in agent_runs(limit=40):  # newest first: the last run of a day gets the finds
        scrape = r.get("kind") == "scrape"
        names = [[to_id.get(k), esc((seen.get(k) or {}).get("company")) or co_of.get(to_id.get(k)) or esc(k)]
                 for k in (r.get("keys") or [])[:6]]
        summary = re.sub(r"\[([^\]]*)\]\([^)]*\)|[#*`]+", lambda m: m.group(1) or "", r.get("summary") or "")
        # The scheduled routine (tools/scrape_routine.sh) brings its own line.
        sub = esc(trunc(r["headline"], 120) if r.get("headline") else
                  AGENT_WORD.get(r.get("kind"), "") + (" · " + r["model"] if r.get("model") else ""))
        track = None
        if scrape:
            keys = r.get("keys") or []
            track = "summer" if "summer" in keys else "main" if "main" in keys else None
            # Without a track the run counts for both.
            day = (r.get("started") or "")[:10]
            hits = [k for t in ([track] if track else ["main", "summer"]) for k in days.pop((day, t), [])]
            names = []
            if hits:
                counts, names = found(hits)
                sub = counts + (" · " + sub if r.get("headline") or not r.get("model")
                                else " · " + esc(r["model"]))
        out.append({"t": "scrape" if scrape else "ai", "ts": r.get("started") or "", "track": track,
                    "title": esc(r.get("label") or AGENT_WORD.get(r.get("kind"), r.get("kind"))),
                    "sub": sub, "res": names, "fail": r.get("code") not in (0, None), "run": r.get("run"),
                    "chat": bool(r.get("session")), "text": esc(trunc(summary.strip(), 1200))})
    for (day, track), keys in days.items():
        counts, res = found(keys)
        out.append({"t": "scrape", "ts": day, "dayonly": True, "track": track,
                    "title": "Scrape " + (summer_name() if track == "summer" else TRACK_LABEL["main"]),
                    "sub": counts, "res": res})
    out.sort(key=lambda r: r["ts"] or "", reverse=True)
    return out


def jobs_page(rows, seen, folders, calendar=None):
    """Jobs.html: the template with the jobs as JSON. The script in the template renders."""
    data = all_jobs(rows, seen, folders)
    # Tracker rows come first, in their order: row i is job i.
    row_id = [data[i]["id"] for i in range(len(rows))]
    by_ref = {s["ref"]: s["id"] for s in data[:len(rows)] if s.get("ref")}
    todos = today_todos()
    for t in todos:
        # Connected only through `job` (the ref of the tracker row), never by name.
        t["id"] = by_ref.get(t.pop("job")) or None
        t["raw"] = t["what"]  # unchanged for the tick: /__todo checks exactly this text
        for k in ("what", "why", "hint"):
            t[k] = esc(t[k])
    props = []
    for p in load_pending():
        mid = str(p.get("message_id") or "")
        hits = [i for i, r in enumerate(rows) if norm(r.get("company")) == norm(p.get("company"))
                and norm(r.get("role")) == norm(p.get("role"))]
        props.append({"mid": mid if approve_pending.MESSAGE_RE.match(mid) else "",
                      "text": esc(smart_update_log._proposal_what(p)), "signal": esc(p.get("signal")),
                      "date": p.get("date") or "", "subject": esc(p.get("subject")),
                      "click": approve_pending.is_clickable(p), "mail": mail_href(p.get("thread_id")),
                      "id": row_id[hits[0]] if len(hits) == 1 else None})
    runs = smart_runs()
    smart = {"when": run_when(runs[0].get("run")), "summary": esc((runs[0].get("summary") or "").split("\n")[0])} \
        if runs else None
    windows = []
    for w in calendar or []:
        for k, word in (("opens", "opens"), ("closes", "closes")):
            if w.get(k):
                windows.append({"name": esc(w.get("name")) + " " + word,
                                "from": w[k] + ("-15" if len(w[k]) == 7 else "")})
    last_failures(data, agent_runs(limit=40))
    log_rows = run_log(seen, data)
    try:
        sched = scrape_schedule.show(check_loaded=False)
    except Exception:  # noqa: BLE001 - a broken schedule must not cost the page
        sched = None
    payload = {"SCHED": sched, "today": TODAY.isoformat(), "built": dt.datetime.now().strftime("%d %b, %H:%M"),
               "summer": summer_name(), "main": TRACK_LABEL["main"], "S": data, "WINDOWS": windows,
               "TODOS": todos, "PROPS": props, "STATS": today_stats(rows), "SMART": smart, "RUNS": log_rows,
               "pages": {"overview": os.path.basename(DEFAULT_OUT), "scrapes": SCRAPES_PAGE, "mail": MAILCHECK_PAGE}}
    blob = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    with open(JOBS_TEMPLATE, encoding="utf-8") as fh:
        template = fh.read()
    return template.replace("/*DATA*/null", blob, 1)


def main():
    global OUTDIR
    out = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_OUT
    out = os.path.abspath(out)
    OUTDIR = os.path.dirname(out)
    rows = read_rows()
    folders = scan_folders()
    seen = read_seen()
    calendar = read_calendar()
    outbox = sync_outbox(rows)
    os.makedirs(OUTDIR, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(build(rows, folders, seen, calendar, outbox))
    # All scrapes with the AI buttons, linked from the widget "Last scrape".
    with open(os.path.join(OUTDIR, SCRAPES_PAGE), "w", encoding="utf-8") as fh:
        fh.write(scrapes_page(seen, open_jobs(seen, rows), back=os.path.basename(out), rows=rows))
    # The main page: every job exactly once.
    with open(os.path.join(OUTDIR, JOBS_PAGE), "w", encoding="utf-8") as fh:
        fh.write(jobs_page(rows, seen, folders, calendar))
    # The detailed page on the mail check, linked from the card "Last mail check".
    with open(os.path.join(OUTDIR, MAILCHECK_PAGE), "w", encoding="utf-8") as fh:
        fh.write(mailcheck_page(smart_runs(), back=os.path.basename(out)))
    linked = sum(1 for r in rows if match_folder(r, folders))
    summer_urls = {(j.get("url") or "").strip() for j in seen.values() if job_track(j) == "summer"}
    summer_rows = sum(1 for r in rows if row_track(r, summer_urls) == "summer")
    print("written: %s (start with %s)" % (out, os.path.join(OUTDIR, JOBS_PAGE)))
    print("%d applications (%d summer), %d with linked documents, %d scraped jobs read "
          "(%d summer), %d application windows"
          % (len(rows), summer_rows, linked, len(seen), len(summer_urls), len(calendar)))


if __name__ == "__main__":
    main()
