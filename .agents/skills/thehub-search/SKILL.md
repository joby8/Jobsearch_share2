---
name: thehub-search
version: 1.0.0
description: >
  Searches job listings on The Hub (thehub.io), the Nordic startup and scale-up job
  board, covering Denmark, Sweden, Norway and Finland. Postings are in English.
  Strongest for small employers (roughly 10-250 people) that the large Danish boards
  miss. Triggers on: the hub, thehub, thehub.io, startup jobs Copenhagen, scale-up
  jobs, nordic startup jobs, startup stillinger, jobs at Danish startups.
context: fork
enabled: false  # covers the Nordic countries; /setup turns it on if that is your market
allowed-tools: Bash(bun run .agents/skills/thehub-search/cli/src/cli.ts *)
---

# The Hub Search Skill

Searches [thehub.io](https://thehub.io), the Nordic startup/scale-up job board. Public
pages and the public JSON endpoint the site's own job search calls; no authentication, no
API key, zero runtime dependencies beyond `bun`.

## Why this portal

It fills a gap the other installed portals leave open. Jobindex and Jobbank skew to
large employers and public-sector listings; The Hub is almost entirely startups and
scale-ups, which is where a part-time student role is often created rather than
advertised at scale. Expect software, product and commercial roles to dominate, with
fewer laboratory and hardware positions than Jobindex returns.

## ⚠️ Read this before trusting a result: search results carry no date

**The search endpoint returns no posting date**, and the job page shows none either. So:

- `date` is **always `null` in search output.** That is the portal's honest answer, not a
  parser gap. Never infer one.
- **There is no recency filter.** `--jobage` is accepted so that callers passing it to
  every portal do not crash, but it filters nothing. The response says so in
  `meta.jobageSupported: false` and `meta.warning`, so a caller can detect it.
- `/scrape` scopes runs to the last 14 days using each portal's `date` field. That scoping
  **cannot** be applied to search results here. Use `--sort new` to put the most recently
  added listings first.
- **`detail` does know the date and whether the listing is still live**: it adds `date`
  (publication day), `status` (`ACTIVE` / `EXPIRED`) and `expiresAt`. An expired job page
  still renders normally with no hint that it is dead, so run `detail` on any Hub link that
  did not come from a fresh search (a web search hit, a freehire copy, an old tracker row)
  before treating it as open.

## Commands

### Search

```bash
bun run .agents/skills/thehub-search/cli/src/cli.ts search [flags]
```

| Flag | Meaning |
|---|---|
| `--query`, `-q <text>` | Keyword search (maps to `?search=`). Recommended. |
| `--location`, `-l <text>` | Location, in The Hub's own spelling: `"Copenhagen, Denmark"`, `"Aarhus, Denmark"`, `"Stockholm, Sweden"`. The country part selects the national board (DK/SE/NO/FI/IS); a bare city is searched in Denmark. See the trap below. |
| `--page <n>` | 1-indexed page, 15 results per page. JSON `meta` reports `total` and `pages`. |
| `--limit`, `-n <n>` | Cap results emitted (client-side). |
| `--sort <mode>` | `new` (most recently added first) or `relevance` (portal default). |
| `--jobage <days>` | **Accepted and ignored** — the portal has no date to filter on. |
| `--format <fmt>` | `json` (default), `table`, `plain`. |

**Location trap:** an unrecognised city returns **zero results, not an error**. A sudden
empty result set usually means the location string is wrong, not that the market is empty.
Prefer `"<City>, <Country>"` exactly as The Hub writes it.

**Keyword search is fuzzy.** The portal ranks loosely related listings in as well, so
`"student assistant"` also returns a few full-time roles from the same companies. Read the
`employmentType` column (`Student`, `Part-time`, `Internship`, ...) rather than trusting the
query alone.

### Detail

```bash
bun run .agents/skills/thehub-search/cli/src/cli.ts detail <id|url> [--format json|plain]
```

`id` is the 24-character hex id from a search result (e.g. `6a8c5a1cd3cc31755eb77a0c`), or
a full `https://thehub.io/jobs/<id>` URL.

Detail adds `description`, `companyUrl`, `companyAbout`, and from the job's JSON record
`status` (`ACTIVE` / `EXPIRED`), `date` (publication day) and `expiresAt` (when the listing
expires - not an application deadline). It does **not** add a deadline or an apply URL: the
portal states no deadline, and the apply button is rendered client-side, so no outbound
link exists in the HTML. Both come back `null`.

## Examples

```bash
# Student jobs in Copenhagen, newest first
bun run .agents/skills/thehub-search/cli/src/cli.ts search -q "student assistant" -l "Copenhagen, Denmark" --sort new --format table

# Engineering roles in Copenhagen, page 2
bun run .agents/skills/thehub-search/cli/src/cli.ts search -q "engineer" -l "Copenhagen, Denmark" --page 2 --format table

# Data roles anywhere on the board, capped at 10
bun run .agents/skills/thehub-search/cli/src/cli.ts search -q "data" -n 10

# Full text of one posting
bun run .agents/skills/thehub-search/cli/src/cli.ts detail 6a8c5a1cd3cc31755eb77a0c --format plain
```

## Output

```json
{
  "meta": { "count": 9, "page": 1, "total": 149, "pages": 10, "jobageSupported": false, "warning": "..." },
  "results": [
    {
      "id": "6a8c5a1cd3cc31755eb77a0c",
      "title": "Senior Engineer",
      "company": "Embankment",
      "location": "Copenhagen",
      "date": null,
      "employmentType": "Full-time",
      "url": "https://thehub.io/jobs/6a8c5a1cd3cc31755eb77a0c"
    }
  ]
}
```

| Format | Best for |
|---|---|
| `json` | Default. Machine use, feeding ids to `detail`. |
| `table` | Scanning results by eye. |
| `plain` | Reading one posting's full text (`detail`). |

Errors go to **stderr** as `{"error": "...", "code": "..."}` with exit code 1.

## Notes and quirks

- **Search reads JSON, detail reads HTML.** Since about October 2026 the server-rendered
  `/jobs` page no longer contains the result list (it renders "No search results" plus a
  few featured cards and fills the list in the browser), so search calls the same
  `/api/v2/jobsandfeatured` endpoint the page does. The job page is still fully
  server-rendered and remains the source for the description.
- **Employment type** comes from the portal's job-type ids, mapped to their labels
  (`Full-time`, `Part-time`, `Student`, `Internship`, `Freelance`, ...). A listing can
  carry several, joined with `, `.
- **robots.txt permits this.** Only `/startups/joblistwidget/` is disallowed; the job
  listing, detail and `/api/` paths are not. A sitemap is published at
  `https://thehub.io/sitemap.xml`. Keep volume low regardless: this is a personal job
  search, not a crawler.
- Parsing anchors are documented in `url-reference.md`. Check there first when results
  start coming back empty or with null fields.
