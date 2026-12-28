# The Hub URL and Parsing Reference

Measured against live pages on **2026-09-14**; the search section was re-measured on
**2026-10-12** after the HTML listing stopped carrying results. When results start coming
back empty or with null fields, this is the file to check first.

## Base

```
https://thehub.io
```

## Search (JSON endpoint)

```
https://thehub.io/api/v2/jobsandfeatured?search={query}&countryCode={CC}&location={City, Country}&page={n}&sorting={mode}
```

This is the request the `/jobs` page itself makes in the browser (Nuxt store action
`jobs/getJobsAndFeatured` → `$axios.get("/v2/jobsandfeatured", {params})`, axios base
`/api`). Found by grepping the page's `/_nuxt/*.modern.js` bundles when the HTML went empty.

| Parameter | Verified behaviour (2026-10-12) |
|---|---|
| `search` | The keyword parameter. Matching is fuzzy: `engineer` in Copenhagen → 149 of 318 listings, `student assistant` → 8 including some full-time roles at the same companies. |
| `countryCode` | **Required in practice.** Without it the endpoint searches only listings with no country: `student assistant` → 0, with `DK` → 10. The site's front end always sends it (default `DK`). Values: `DK`, `SE`, `NO`, `FI`, `IS`. `REMOTE` is a front-end alias the store rewrites to `isRemote=true`; sent raw it returns 0. |
| `location` | `"<City>, <Country>"`, used together with `countryCode`. `Copenhagen, Denmark` → 318, `Aarhus, Denmark` + `engineer` → 14 (all Aarhus). A bare `Copenhagen` behaves the same as `Copenhagen, Denmark`. |
| `page` | 1-indexed, 15 per page. Response reports `jobs.total` and `jobs.pages`. |
| `sorting` | `newJobs` re-sorts by recency. |
| `positionTypes` | Job-type id filter (not used by the CLI). |

### Response shape

```json
{
  "jobs": {
    "total": 28, "limit": 15, "page": 1, "pages": 2,
    "suggestions": { "jobPositionTypes": {...}, "jobRoles": {...} },
    "docs": [
      {
        "id": "6aba7aebc0690bd68b9d6dae",
        "title": "Founders Associate (Part-time/Student Assistant)",
        "location": { "country": "Denmark", "locality": "Copenhagen", "address": "Copenhagen, Denmark" },
        "isRemote": false,
        "jobPositionTypes": ["5b8e46b3853f039706b6ea72"],
        "isFeatured": true,
        "company": { "id": "...", "key": "levitate", "name": "Levitate", ... }
      }
    ]
  },
  "featuredJobs": { "docs": [ ... ] }
}
```

| Field | Source |
|---|---|
| `id` + `url` | `docs[].id` → `https://thehub.io/jobs/{id}` |
| `title` | `docs[].title` |
| `company` | `docs[].company.name` |
| `location` | `docs[].location.locality`; a remote job can come with no `location` object at all |
| `employmentType` | `docs[].jobPositionTypes[]`, ids mapped to labels (table below) |
| `date` | **not in the listing** - no date field on `docs[]` |

`featuredJobs.docs` is the featured subset of the same search; every featured id also
appears in `jobs.docs`, so the CLI reads `jobs.docs` only.

Job-type ids (from the `positionTypes` list in the page's `window.__NUXT__` payload):

| id | label |
|---|---|
| `5b8e46b3853f039706b6ea70` | Full-time |
| `5b8e46b3853f039706b6ea71` | Part-time |
| `5b8e46b3853f039706b6ea72` | Student |
| `5b8e46b3853f039706b6ea73` | Internship |
| `5b8e46b3853f039706b6ea74` | Cofounder |
| `5b8e46b3853f039706b6ea75` | Freelance |
| `62e28180d8cca695ee60c98e` | Advisory board |

### Why not the HTML listing any more

Until about October 2026 `/jobs?search=...&location=...` rendered the result cards
server-side (`class="card card-job-find-list"`). On 2026-10-12 the same URL rendered
`<div class="no-results ...">No search results</h4>` followed by "Showing latest jobs" and
a few featured cards - for a query the endpoint answers with 28 matches. That is why the
SKILL.md test query returned 0 and a retry returned 1. The card markup itself is unchanged,
so the HTML still *looks* parseable; it just no longer holds the list.

### Trap

**An unknown city returns zero results, not an error.** An empty result set is more often
a wrong location string than an empty market.

## Job status endpoint

```
https://thehub.io/api/jobs/single/{24-hex-id}
```

Used by `detail` for three fields the job page does not show:

| Field | Source |
|---|---|
| `status` | `status` - `ACTIVE` or `EXPIRED` (others possible) |
| `date` | `publishedAt` (fallback `approvedAt`), first 10 characters |
| `expiresAt` | `expirationDate` - when the listing expires, **not** an application deadline |

The job page (`/jobs/{id}`) keeps rendering normally after a listing expires. Measured
2026-10-12 on `694185071cd59309d1a2eca2` (Interhuman AI, "Student ML Engineer Assistant"):
page renders in full, endpoint says `status: EXPIRED`, published 2025-12-16, expired
2026-01-27. That posting was absent from search because it was expired, not because search
was broken.

## Detail page

```
https://thehub.io/jobs/{24-hex-id}
```

| Field | Anchor |
|---|---|
| `title` | `<h2 class="view-job-details__title">` |
| `company`, `location`, `employmentType` | the three `<a>` elements in the `bullet-inline-list` directly after the title. Company links to `/startups/{slug}`, location to `/jobs?location=...`, type to `/jobs?positionTypes=...` |
| `description` | `class="view-job-details__body"` — the job text |
| `companyAbout` | `class="view-job-details__company__text"` — a blurb about the **company**, not the job. Do not confuse the two. |
| fallback title/company | `og:title` is `The Hub \| {title} \| {company}` |
| `deadline`, `applyUrl` | **do not exist** — see below |

## What the portal does not publish

Measured on both the listing and a detail page, and worth restating because a `null` here
is the portal's answer rather than a broken parser:

- **No posting date in the HTML or in search results.** No `<time>` element, no
  `datetime` attribute, no "posted N days ago", and no date field on the search
  endpoint's `docs[]`. Search `date` is always `null`, and no recency filter is possible.
  `--jobage` is accepted and ignored; the response reports `meta.jobageSupported: false`.
  Only the per-job status endpoint above has dates, which `detail` reports.
- **No application deadline.**
- **No apply URL.** The apply button is rendered client-side; the only outbound links in
  the HTML are Google Maps and The Hub's own social accounts.

## robots.txt

```
User-agent: *
Disallow: /startups/joblistwidget/

Sitemap: https://thehub.io/sitemap.xml
```

The job listing, detail and `/api/` paths are not disallowed. Only the embeddable widget is.
