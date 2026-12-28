# Jobindex URL Reference

## Base URL

```
https://www.jobindex.dk/jobsoegning
```

## Full URL Pattern

```
https://www.jobindex.dk/jobsoegning/{category-group}/{category-slug}/{area-slug}?q={query}&jobage={days}&page={num}
```

All path segments and query params are optional. Category MUST come before area in the path.

## Path Segments

### Areas (geography)

Area slug goes at the end of the path:

| Area | Slug |
|------|------|
| Storkøbenhavn | `storkoebenhavn` |
| Københavnsområdet | `storkoebenhavn` |
| Nordsjælland | `nordsjaelland` |
| Sjælland | `sjaelland` |
| Fyn | `fyn` |
| Nordjylland | `nordjylland` |
| Midtjylland | `midtjylland` |
| Sydjylland | `sydjylland` |
| Bornholm | `bornholm` |

**Note:** If the exact slug is unknown, use the Geografi filter UI instead:
1. Click the "Geografi" button
2. Click "Tilføj område"
3. Type city/region name in the textbox
4. Select from autocomplete (treeitem)
5. Click "Vis X job" button
6. Note the URL path that results

### Categories

Category uses a two-part path: `{group}/{slug}`:

| Category | Path |
|----------|------|
| IT-drift og support | `it/itdrift` |

**Note:** Category slugs are not fully mapped. To discover a category slug:
1. Click the "Kategorier" button
2. Type category name in the search field
3. Select from autocomplete (treeitem)
4. Click "Vis X job" button
5. Note the URL path that results

## Query Parameters

| Parameter | Description | Examples |
|-----------|-------------|----------|
| `q` | Search query | `q=data+engineer` (broad), `q=%27data+engineer%27` (exact match) |
| `jobage` | Max age in days | `jobage=1` (today), `jobage=3`, `jobage=7`, `jobage=30` |
| `page` | Page number (1-indexed) | `page=1`, `page=2` |

## Examples

```bash
# Basic keyword search
playwright-cli goto "https://www.jobindex.dk/jobsoegning?q=python+developer"

# Exact match search (single quotes around query)
playwright-cli goto "https://www.jobindex.dk/jobsoegning?q=%27python+developer%27"

# Search in Storkøbenhavn area
playwright-cli goto "https://www.jobindex.dk/jobsoegning/storkoebenhavn?q=python+developer"

# Search with category + area
playwright-cli goto "https://www.jobindex.dk/jobsoegning/it/itdrift/storkoebenhavn?q=data+engineer"

# Last 7 days only
playwright-cli goto "https://www.jobindex.dk/jobsoegning?q=data+engineer&jobage=7"

# Page 2 of results
playwright-cli goto "https://www.jobindex.dk/jobsoegning?q=data+engineer&page=2"

# Everything combined
playwright-cli goto "https://www.jobindex.dk/jobsoegning/storkoebenhavn?q=data+engineer&jobage=7&page=1"
```

## Filters Available via UI Only

These filters require clicking through the filter panel (not URL-constructable):

**Ansættelsestype (Employment type):**
Fastansættelse, Tidsbegrænset, Studiejob, Graduate/trainee, Freelance, etc.

**Arbejdstid (Working hours):**
Fuldtid, Deltid

**Hjemmearbejde (Remote work):**
Muligt, Tilbydes ikke, 100% hjemmearbejde

To use these: click "Filtre" button → check desired options → click "Vis X job".

## Job Card Extraction

CSS selectors for job cards: `div.PaidJob, div.jix_robotjob`

Each card contains:
- Title: `h4 a` (text + href)
- Company: first `a` link text
- Location: div after h4 (clean by removing "Se rejsetid")
- Posted date: `time` element (format: DD-MM-YYYY)
- Description: `p` elements
- Job URL: `h4 a` href (may be external or jobindex-hosted)

~20 results per page.

## Detail Page Shapes

`/jobannonce/<id>` serves **three** different documents. `parseDetailPage` branches
on them, and the health check in `/scrape` Step 4.75 reads a null here as possible
breakage — so which fields are legitimately null per shape matters.

| Shape | Recognised by | company | date | deadline |
|---|---|---|---|---|
| jobindex-native | `class="jd-` facts blocks | `<title>` prefix, "COMPANY - Job title" | `<time datetime>` | `jd-deadline` block |
| External ATS (hr-manager / Talentech) | `class="workplace"` / `class="frist"` widget rows | **null by design** | usually null | label + date in the widget |
| Emply career site (`*.career.emply.com`) | none of the above; `og:url` points at emply.com | **null, page has none** | **null, page has none** | prose only: "Ansøg … senest den 30. september 2026" |

**Null is not automatically breakage.** On the two ATS shapes the page genuinely
carries no company anchor and often no publication date. Reporting the ATS brand
("Talentech", "Career Site") as the employer would be worse than null, and a guessed
posted date defeats the freshness check `posted_date` exists for. Only treat a null
as a parser fault when the field is visibly present on the page.

Known traps, each one a bug that actually shipped:

- The deadline label appears inside a **CSS comment** on hr-manager pages; scan
  `visibleHtml()` only, never the raw document.
- Emply sets `og:title` to `"<job title> I Career Site"` — a capital **I**, not a
  pipe. `stripAtsSuffix()` removes it; without that the suffix reaches
  `seen_jobs.json` and every archive folder name derived from it.
- `og:url` on both ATS shapes is the **employer's ATS**, not the posting. Keep the
  caller's jobindex id and `/jobannonce/` URL.

Fixtures for all three shapes live in `cli/tests/detail-parsing.test.ts`; they are
trimmed from live pages, with the capture date in a comment above each.
