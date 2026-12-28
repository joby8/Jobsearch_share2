---
name: englishjobs-search
version: 1.0.0
description: >
  Searches English Jobs Denmark (englishjobs.dk), an aggregator of roles in Denmark that
  do not require Danish. Covers Copenhagen and every Danish municipality and region, with
  an optional filter for extra languages the candidate speaks. Triggers on: english jobs,
  englishjobs, englishjobs.dk, jobs without Danish, english speaking jobs Denmark,
  jobs uden dansk, engelsksprogede job.
context: fork
enabled: false  # covers Denmark; /setup turns it on if that is your market
allowed-tools: Bash(bun run .agents/skills/englishjobs-search/cli/src/cli.ts *)
---

# English Jobs Denmark Search Skill

Searches [englishjobs.dk](https://englishjobs.dk) through the **Markdown interface the site
documents for automated clients** in its own `/llms.txt`. No authentication, no API key,
zero runtime dependencies beyond `bun`.

## Why this portal

It is the one installed portal that filters for roles that do not require Danish. 3487 listings in Copenhagen when this skill was
written (2026-09-15), but only 49 on 2026-10-12, so the inventory swings widely; small
result sets are often the portal's real count, not a parser fault. It is an **aggregator**, so many listings also appear on other boards; `/scrape`
deduplicates by URL, and the portal's own ids are stable, so that works as intended.

It also publishes a **posting date** on every result, which `thehub-search` does not, so
the 14-day window in `/scrape` applies here normally.

## What this skill does not do, and why

**It never fetches the posting's full text from the employer.** There is no job-detail page
on englishjobs.dk at all: every route to the employer's own ad goes through
`/clickout/...` or `/clickout_alt/...`, and

- the site's `robots.txt` disallows both paths, and
- they sit behind a bot challenge. A link fetched seconds after it was issued, with a
  valid signature, returned **HTTP 403** and "Enable JavaScript and cookies to continue"
  (measured 2026-09-15).

Getting through would need full browser impersonation with a cookie jar, which the
portal-skill contract in `/add-portal` forbids outright. So this skill stays on the paths
the site documents for machines, and `detail` returns everything the portal itself
publishes: title, company, location, date, contract tags and the description summary the
site writes for each listing.

The employer's full ad stays one click away: `detail` prints an `applyUrl` for **a person
to open in a browser**, where the bot challenge resolves normally. That link is
short-lived and signed per request, so it is deliberately left out of `search` output and
must never be stored.

## Commands

### Search

```bash
bun run .agents/skills/englishjobs-search/cli/src/cli.ts search [flags]
```

| Flag | Meaning |
|---|---|
| `--query`, `-q <text>` | Keyword search. |
| `--location`, `-l <id>` | A location **id** from the site's own list: `kobenhavn`, `lyngby-taarbaek`, `frederiksberg`, `horsholm`, `rudersdal`, `hovedstaden`, … See `url-reference.md` for the full list. |
| `--jobage <days>` | Keep only postings dated within N days. Filtered client-side from the date the portal prints. |
| `--include <langs>` | Extra languages you speak, dot-separated (`german`, `german.french`). Adds roles needing English **plus** that language. The effect is small: `engineer` in Copenhagen went from 689 to 690. |
| `--page <n>` | 1-indexed, 20 results per page. |
| `--limit`, `-n <n>` | Cap results emitted (client-side). |
| `--format <fmt>` | `json` (default), `table`, `plain`. |

At least one of `--query` or `--location` is required.

### Detail

```bash
bun run .agents/skills/englishjobs-search/cli/src/cli.ts detail <id|url> [--format json|plain]
```

`id` is the 16-character hex id from a search result, or a
`https://englishjobs.dk/jobs/<id>` URL.

Returns the same fields plus `summary` (the portal's description of the listing) and
`applyUrl` (browser-only, see above). A listing that has expired returns `NOT_FOUND`,
which makes `detail` a usable liveness check.

## Examples

```bash
# Student jobs in Copenhagen, last 14 days
bun run .agents/skills/englishjobs-search/cli/src/cli.ts search -q "student assistant" -l kobenhavn --jobage 14 --format table

# Engineering roles in a small municipality (often 0: widen to -l hovedstaden)
bun run .agents/skills/englishjobs-search/cli/src/cli.ts search -q engineer -l horsholm --format table

# Everything in one municipality, no keyword
bun run .agents/skills/englishjobs-search/cli/src/cli.ts search -l horsholm --format table

# Roles that may also ask for German
bun run .agents/skills/englishjobs-search/cli/src/cli.ts search -q engineer -l kobenhavn --include german

# One listing in full
bun run .agents/skills/englishjobs-search/cli/src/cli.ts detail d04e5aadc181cc25 --format plain
```

## Output

```json
{
  "meta": { "count": 2, "page": 1, "total": 448, "jobage": 14 },
  "results": [
    {
      "id": "d04e5aadc181cc25",
      "title": "Student assistant, Operational Excellence (Service & Solutions)",
      "company": "Grundfos GmbH",
      "location": "Copenhagen",
      "date": "2026-09-05",
      "tags": ["student", "part-time", "no experience"],
      "url": "https://englishjobs.dk/jobs/d04e5aadc181cc25"
    }
  ]
}
```

`url` is the portal's own listing URL: stable, fetchable, and on a permitted path, so a
later `/rank` or `/apply` run can read it without hitting the blocked redirector.

Errors go to **stderr** as `{"error": "...", "code": "..."}` with exit code 1.

## Notes and quirks

- **A search with no match is padded with unrelated jobs.** The portal answers "No jobs
  currently available" and then lists "Alternative jobs in Denmark" - the latest listings
  from anywhere in the country, in the same format as real results. The parser drops that
  section, reports `meta.total: 0`, and adds a `meta.warning`. Before this was handled,
  `engineer` in a small municipality returned jobs in Vejle, Horsens and Aarhus and looked like
  a location filter being ignored (2026-10-12). The location filter itself works.
- **A one-word query that is also a tag redirects to a tag filter.** `/in/kobenhavn/student`
  answers 301 to `/in/kobenhavn?tags=student` (keeping `format=markdown`), so it filters on
  the `student` tag rather than the keyword. Use a two-word query (`"student assistant"`)
  when you want keyword matching.
- **Search terms come back wrapped in `*` emphasis** (`*Student* *assistant*`). The parser
  strips it, so titles and summaries are clean.
- **`detail` returns a better summary than a keyword search does.** With `--query`, the
  portal replaces its editorial summary with keyword-in-context extracts, which drag in
  navigation text from the employer's page ("Language View profile Employee Login …").
  A location-only search, and `detail` on any id, return the clean written summary
  instead. So when a search result reads like scraped furniture, run `detail` on that id
  before judging the listing.
- **Two redirector spellings** exist, `/clickout/` and `/clickout_alt/`, mixed within one
  page. Both carry the same 16-hex id, which is what this skill keys on.
- **Location casing varies** in the data itself: `Copenhagen`, `København` and
  `københavn` all appear. Do not match on it; match on the location id you searched.
- **Dates carry no year** ("September 5"). The year is inferred, and a date that would
  land more than a month in the future is read as last year's.
- A page holds 20 results. The header states the true total, which `meta.total` reports.
- Parsing anchors are in `url-reference.md`. Check there first if results start coming
  back empty or with null fields.
