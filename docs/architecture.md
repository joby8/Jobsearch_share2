# Architecture

How this workspace is put together: the pipeline, which command writes which file, and which
files are private. Written for agents that need to find their way around before acting.

## 1. What this repo is

A job-search workspace for one person, driven by Claude Code. It builds on the open-source
framework [ai-job-search](https://github.com/ai-job-search-dev/ai-job-search), which supplies
most commands, skills and tools; § 6 lists what this kit adds.

Two search tracks can run side by side:

- **Main track:** the job you are looking for. Commands without arguments.
- **Summer track** (optional): summer internships. `/scrape summer`, `/rank summer`; tracker
  column `track=summer`.

## 2. The pipeline

```
 find                  triage            apply                       send (you)       follow up
 ─────────────────     ──────────        ──────────────────────      ─────────        ─────────────────
 /scrape  ─┐                             /apply <url>                outbox/*.pdf     /gmail-sync
 routine  ─┼─► seen_jobs.json ─► /rank ─►  CV + letter (.tex/.pdf) ─► email.md   ─►    /outcome
 /outreach ┘   (job_scraper/)            reviewer agent              (you send)       /interview
                                         tracker row "drafted"                        dashboard
```

1. **Find.** `/scrape` runs the portal CLIs in `.agents/skills/*-search/` and mines job
   digest emails (LinkedIn, career portals). New postings are deduplicated (`tools/job_key.py`,
   `tools/ad_identity.py`) into `job_scraper/seen_jobs.json`. It can run on a
   schedule (`tools/ROUTINE.md`).
   `/outreach` finds companies that are *not* advertising and drafts speculative emails.
2. **Triage.** `/rank` scores new postings against the gates and fit framework in
   `04-job-evaluation.md` (`tools/rank_state.py`) and writes the scores back.
3. **Apply.** `/apply` (or the `job-application-assistant` skill) evaluates fit, drafts CV and
   cover letter, has a reviewer agent audit them, compiles and inspects the PDFs, exports
   send-ready copies to `outbox/`, and records a `drafted` row in the tracker.
4. **Send.** You send everything yourself. Agents never send. See
   [outgoing-content-policy.md](outgoing-content-policy.md).
5. **Follow up.** `/gmail-sync` and the mail check propose status changes from Gmail (you approve them).
   `/outcome` records results and drafts follow-up notes. `/interview` builds prep packs.
   `tools/build_dashboard.py` renders everything as `Jobs.html` and `Applications.html`.

## 3. Commands and skills

| Command / skill | Defined in | Reads | Writes |
|---|---|---|---|
| `/scrape` (`scrape [summer]`) | `.claude/skills/job-scraper/SKILL.md`, `search-queries*.md` | profile, portal CLIs, Gmail | `job_scraper/seen_jobs.json`, `job_scraper/gmail_state.json` |
| `/rank [summer]` | `.claude/commands/rank.md` | `seen_jobs.json`, `04-job-evaluation.md` | scores in `seen_jobs.json` |
| `/apply <url\|text>` | `.claude/commands/apply.md` | profile files `01`-`09`, templates | `cv/main_<c>_<r>.tex/.pdf`, `cover_letters/cover_<c>_<r>.tex/.pdf`, `outbox/`, tracker row, `documents/applications/<c>_<r>/job_posting.md` |
| `job-application-assistant` | `.claude/skills/job-application-assistant/SKILL.md` | same as `/apply` | same as `/apply`, without the reviewer agent |
| `/outreach` | `.claude/skills/outreach/SKILL.md`, `company-sources.md` | profile, company sites | `documents/outreach/<c>/dossier.md`, `email.md`, `outreach/companies.json`, tracker row |
| `/outcome [<c>\|followup\|stale]` | `.claude/commands/outcome.md` | tracker, archive | tracker `status`/`notes`, `documents/applications/<c>_<r>/outcome.md`, `followup_YYYY-MM-DD.md` |
| `/gmail-sync` | `.claude/commands/gmail-sync.md` | Gmail (read only) | after your approval: tracker, `outcome.md`, `gmail_sync/state.json` |
| `/interview <c>` | `.claude/commands/interview.md` | archive, `07-interview-prep.md` | `documents/applications/<c>_<r>/interview_prep_<stage>.md` (+ `.html`) |
| `/html-report` | `.claude/commands/html-report.md` → `tools/build_dashboard.py` | tracker, archive, `seen_jobs.json` | `Jobs.html`, `Applications.html`, `Scrapes.html`, `Mail-Check.html` (repo root) |
| `/upskill` | `.claude/skills/upskill/SKILL.md` | tracked postings, profile | `upskill/report-*.md` |
| `/setup`, `/expand`, `/reset`, `/add-portal`, `/add-template`, `/notion-sync` | `.claude/commands/` | | Onboarding, extensions, export |

**Subagents** (`.claude/agents/`): `posting-fetcher` (`/apply` Step 0), `posting-scorer` (`/rank` Step 2) and
`application-reviewer` (`/apply` Step 3) can read, search and fetch but not edit or write; they run
`tools/posting_guard.py` on every fetched posting. `gemini-research-expert` is an extra
research helper (Bash, Read, WebFetch, WebSearch).

### The profile files (`.claude/skills/job-application-assistant/`)

| File | Role |
|---|---|
| `01-candidate-profile.md` | **Fact base.** Authoritative. Wins on any conflict |
| `02-behavioral-profile.md` | Traits and how you work |
| `03-writing-style.md` | Binding style rules (sentence length, no em-dashes, emails) |
| `04-job-evaluation.md` | Gates (Eligibility, Language, Summer Track) and fit scoring |
| `05-cv-templates.md`, `06-cover-letter-templates.md` | Active template and tailoring rules |
| `07-interview-prep.md` | STAR examples, tough questions |
| `08-application-forms.md` | Portal free-text fields |
| `09-web-research.md` | Fetching pages, the 403 fallback, trust boundary, claim verification |

## 4. Data files

**Private** = gitignored, never committed. Keep the repo itself private as
well: your profile files are tracked.

| Path | What | Written by | Private |
|---|---|---|---|
| `job_search_tracker.csv` | One row per application. Columns: `date, company, sector, role, role_type, channel, status, contact_person, fit_rating, notes, cv_file, cover_letter_file, source, deadline, track, ref` | `/apply`, `/outreach`, `/outcome`, `/gmail-sync` | yes |
| `job_scraper/seen_jobs.json` | Every scraped posting with rank results | `/scrape`, `/rank` | yes |
| `job_scraper/summer_calendar.json` | Summer application windows, hand-kept | you | no |
| `documents/applications/<c>_<r>/` | Per-application archive: `job_posting.md`, submitted drafts, `outcome.md`, follow-ups, prep packs | `/apply`, `/outcome`, `/interview` | yes |
| `documents/outreach/<c>/` | Outreach dossier and email draft | `/outreach` | yes |
| `documents/{cv,linkedin,diplomas,references,postings}/` | Source documents (master CV, certificates, pasted postings) | you | yes |
| `outreach/companies.json` | Companies screened by `/outreach` | `/outreach` | yes |
| `company_research/*.json` | Cached company research | `/apply`, `/interview` | yes |
| `cv/main_*.tex`, `cover_letters/cover_*.tex`, `*.pdf` | Tailored documents | `/apply` | yes (except `*_example.tex`) |
| `outbox/` | Send-ready PDF copies, `<Your_Name>_CV_<Company>.pdf` | `tools/export_outbox.py` | yes |
| `Jobs.html`, `Applications.html`, `Scrapes.html`, `Mail-Check.html` | Dashboard pages | `tools/build_dashboard.py` | yes |
| `gmail_sync/` | Processed mail, proposals, change log of the mail check | `/gmail-sync`, `smart-update` | yes |
| `todos.json` | Your to-dos | `smart-update`, dashboard, you | yes |
| `dashboard_config.json` | Track names, weekly goal, follow-up days, visa flags | you | yes |
| `outgoing_traps.json` | Your own never-write-this list | you | yes |
| `logs/` | Logs of background runs | `tools/*.sh`, `tools/agent_job.py` | yes |

Status values for the tracker `status` column are defined once in `.claude/commands/outcome.md`
§ Tracker status vocabulary: `drafted | applied | waiting | interview | feedback | offer | hired | rejected |
no_response | offer_declined | withdrawn`.

Archive folder names follow the **Subfolder naming** rule in `documents/README.md`.

## 5. Tools (`tools/`)

| Tool | Purpose |
|---|---|
| `export_outbox.py` | Copy compiled PDFs to `outbox/` under recruiter-facing names. Always pass `--company` |
| `check_outgoing.py` | **Pre-send check** for CVs, letters, emails, follow-ups (.tex/.md/.pdf/stdin): reference numbers not in the public posting, internal data, your own traps. See `outgoing-content-policy.md` § 5 |
| `verify_pdf.py` | Page count and extractable text (ATS check) of a compiled PDF |
| `verify_layout.py` | Measure page layout: holes, orphaned headings, footer collisions |
| `build_dashboard.py` | Build the dashboard pages from `jobs_template.html` and the state files. Standard library only |
| `dashboard_config.py` | Read `dashboard_config.json` with defaults |
| `serve_dashboard.py` | Local-only (127.0.0.1) server for the pages and their buttons |
| `agent_job.py` | The Claude Code runs behind the buttons: prompts, narrow permissions, run log |
| `tracker_actions.py`, `approve_pending.py`, `outreach_state.py`, `timing_sweep.py` | Small tracker and state changes without Claude |
| `smart_update.sh`, `smart_update_log.py` | The mail check, its change log and undo |
| `job_key.py`, `ad_identity.py` | Dedup keys and stable listing/ad IDs for scraped postings |
| `rank_state.py` | Select candidates for `/rank` and write scores back |
| `scrape_state.py` | `/scrape`'s only path to its state: `candidates` filters hits before detail fetches and `history` counts a portal's prior entries (both read-only), `add` stores a run's finds in `seen_jobs.json`, `gmail-mark` marks digest mails in `gmail_state.json` (allowed in headless runs) |
| `upskill_score.py` | Weighted skill-gap scores for `/upskill` |
| `robots_check.py` | Gate the browser-header retry in `09-web-research.md` against robots.txt |
| `fetch_page.py` | The browser-header 403 retry as one GET-only command (robots.txt enforced, `--out` never inside the repo); replaces the old curl recipe |
| `posting_guard.py`, `page_decode.py` | Integrity gate for fetched postings: strips hidden markup and invisible characters, quotes instruction-like lines. Advises, never blocks |
| `install_portal_clis.py` | `bun install` every portal CLI under `.agents/skills/*/cli/` with lifecycle scripts refused |
| `scrape_routine.sh`, `scrape_schedule.py`, `ROUTINE.md` | The scheduled scrape, its schedule and the operating guide |
| `security_guards.py`, `lint_skills.py`, `check_framework_version.py` | CI guards. `security_guards.py` also holds `.claude/settings.json`'s ask/deny rules, every skill's and command's `allowed-tools` and every `.claude/agents/*.md` `tools:` list to a reviewed allowlist |
| `check_upstream_updates.py`, `upstream_triage.py` | Review upstream commits before porting them |
| `convert_salary_excel.py`, `../salary_lookup.py` | Salary benchmarking (BYO data) |

Tests: `python3 -m unittest discover -s tests` (no pytest needed). Many tests pin rules in
the markdown instructions so an upstream port cannot silently undo them (e.g.
`tests/test_fork_rules.py`, `tests/test_outgoing_policy.py`, `tests/test_check_outgoing.py`).

## 6. What this kit adds to the framework

`/outreach`, the mail check (`smart-update`), the summer track, the `outbox/` export, the
dashboard and its server, the scheduled scrape, digest-mail mining in `/scrape`, one ad per
job across boards (`ad_identity.py`), the `thehub-search` and `englishjobs-search` portals, the
`refined-word` templates and the outgoing-content policy.

Your personal copy takes updates from this kit: `python3 tools/check_upstream_updates.py` and
`python3 tools/upstream_triage.py`, see [SETUP.md](../SETUP.md) section 8.

### Why `Edit(tools/**)` always asks

`permissions.allow` in `.claude/settings.json` pre-approves *running* scripts under `tools/`
and `.agents/` by path, and the scheduled runs start them unattended. A prompt injection in a
posting that silently edited one of them would turn "allowed to run this file" into "allowed
to run anything". So every edit there asks first.
