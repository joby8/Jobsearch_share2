# Search Queries - Summer Track (optional)

<!-- Template. Read by `/scrape summer` in place of search-queries.md. Fill the
[PLACEHOLDERS] or ask Claude to do it from your profile. If you are not looking for a summer
internship, ignore this file: nothing reads it unless you run the summer track. -->

`/scrape summer` reads this file **instead of** `search-queries.md`. Everything that file
says about the Language Gate, fallback `site:` queries and focus-area adaptation still
applies; its Location Filter and Date Filter do **not** - the rules below replace them.
Scoring rules are the Summer Track Gate in `04-job-evaluation.md`.

**Not set up yet?** While the queries below are placeholders, build them for this run from
the profile (field of study, skills, target sectors) and say so in the report.

## What we are looking for

[YOUR_SUMMER_GOAL], for example: a paid summer internship in [YOUR_FIELD] at an employer whose
technology matters to you.

**Skip:** [ROLE_TYPES_TO_SKIP]. Drop a result whose title names one of these before the detail
fetch.

## Timing (why this track runs in autumn)

Application windows for a summer internship open up to a year ahead, and many big employers
fill on a rolling basis:

| Employer type | Typical window (verify per programme each season) |
|---|---|
| Large US technology companies | opens Aug-Oct, rolling, often mostly filled by Dec |
| European industrial R&D | posted continuously; summer slots often Oct-Mar |
| Research organisations | fixed annual calls, typically in winter |

Run `/scrape summer` roughly every two to four weeks from September to March. Treat the
table as a planning heuristic, never as a deadline - the posting's own date wins. Programmes
with a fixed call can go into `job_scraper/summer_calendar.json`; the dashboard shows them.

## Portals for this track

By default only the country-agnostic CLIs apply. Country-specific portals are **skipped** in
summer mode unless you list them here.

| Skill | How to scope it |
|---|---|
| `linkedin-search` | `--location` one of the Locations below, `--jobage 30` |
| `freehire-search` | `--region` / `--country` for your summer area, `--jobage 30`; skews to software |

Large employers often post on their own career sites first, so the **Target Companies**
`site:` queries below (Step 1c WebSearch) are a primary source here, not a fallback.

## Locations (LinkedIn place strings)

```
"[SUMMER_REGION_1]"
"[SUMMER_REGION_2]"
```

Examples: `"European Union"`, `"Switzerland"`, `"Canada"`. Narrow to a city when a query
returns noise, e.g. `"Munich, Bavaria, Germany"`.

## Query Categories

`[SEASON_YEAR]` is the year of the coming summer. Add the same terms in every language you
work in.

### Priority 1: [YOUR_MAIN_FIELD] internships

```
"summer internship" [FIELD_KEYWORD_1] OR [FIELD_KEYWORD_2] [SEASON_YEAR]
"summer intern" [ROLE_KEYWORD] [SEASON_YEAR]
```

### Priority 2: [YOUR_SECOND_FIELD]

```
"summer internship" [FIELD_KEYWORD_3] [SEASON_YEAR]
"summer student" [DISCIPLINE] programme [SEASON_YEAR]
```

### Priority 3: Fellowships and summer research programmes

"Fellowship" is the usual word for paid summer research stays at universities and labs, often
with a fixed annual call. They are usually listed on the host's own page only.

```
"summer research fellowship" [SEASON_YEAR] [DISCIPLINE]
"summer student programme" OR "summer student program" [SEASON_YEAR] [DISCIPLINE]
```

## Target Companies (career-page monitoring)

**Starting points to verify**, not confirmed programmes: before presenting a posting, fetch it
and confirm dates, eligibility and duration against the Summer Track Gate.

```
site:[COMPANY_1_DOMAIN] careers internship
site:[COMPANY_2_DOMAIN] careers "summer internship"
```

Public programmes many students look at, as examples (dates change every season):

```
site:careers.cern "summer student"
site:esa.int careers "student internship"
```

## Summer schools (sources to check by hand)

Store a course with `"track": "summer", "kind": "summer_school"` (`tools/scrape_state.py add`),
so the dashboard keeps it visible at any score. Example source: BEST Courses,
https://www.best.eu.org/courses/list.jsp (short courses run by student groups at European
technical universities).

## Filters

- **Location:** [YOUR_SUMMER_AREA] only (see the Summer Track Gate for the visa flag).
- **Date:** posted within the last 30 days, or a stated deadline that has not passed. A
  posting with neither is included and flagged "date unknown".
- **Season:** the posting must be for the coming summer (or undated). Drop postings for a
  season that has passed.
- **Language:** the Language Gate as usual.
