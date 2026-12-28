# English Jobs Denmark URL and Parsing Reference

Measured against live pages on **2026-09-15**; the no-match padding, tag redirects and
sorting were added on **2026-10-12**. Check this file first when results start coming back
empty, with null fields, or from the wrong place.

## The site documents its own machine interface

`https://englishjobs.dk/llms.txt` sets out the URL patterns and the Markdown mode. This
skill follows it rather than scraping the HTML. Re-read it when something breaks: it is
the site's own contract with automated clients, and it changes before the markup does.

## Search URLs

| Shape | Use |
|---|---|
| `/jobs/{query}` | keyword only |
| `/in/{location}` | location only |
| `/in/{location}/{query}` | both |

Append `?format=markdown` (or `format=md`) to every request. Per `llms.txt`: *"The format
parameter must be appended to every request. Links inside a Markdown response point at the
canonical HTML URLs, so when following a link you must re-append the parameter yourself."*

| Parameter | Verified behaviour |
|---|---|
| `page` | 1-indexed, 20 results per page. Page 2 returned 20 ids, all new. |
| `include` | Dot-separated languages, max 4, e.g. `german.french`. Adds roles requiring English **plus** that language. Effect measured as small: `engineer` in Copenhagen, 689 → 690. |
| `format` | `markdown` / `md`. Returns `text/markdown; charset=utf-8`. |

Spaces in `{query}` are percent-encoded. The site's own pagination links use underscores
(`student_assistant`); both forms work.

**There is no machine-readable feed.** `?format=json`, `.json`, `?format=rss` and `/feed`
all return the ordinary HTML page (~200 KB, `text/html`). The `.xml/.json/.txt` sentence in
`llms.txt` refers to static assets, not to result feeds.

## Result block structure (Markdown)

Blocks start at `\n[### `. One block:

```
[### *Student* *assistant*, Operational Excellence (Service & Solutions)](/clickout/d04e5aadc181cc25?ql=…&sig=…&e=…)

* Grundfos GmbH
* Copenhagen
* September 5
* student
* part-time
* no experience

*assistant*, Operational Excellence … Job Description *Student* *assistant* …

report probem
```

| Field | Rule |
|---|---|
| `id` | the 16-hex segment of the redirector path, `/clickout/` **or** `/clickout_alt/` |
| `title` | everything before `](`, with `*` emphasis stripped |
| `company` | first bullet |
| `location` | second bullet |
| `date` | the bullet matching `Month Day` — **found by pattern, not position** |
| `tags` | the remaining bullets (`student`, `part-time`, `no experience`, `visa sponsorship`, …) |
| `summary` | the free line that is neither a bullet nor `report probem` |

**The summary has two different characters, and the query decides which.** A location-only
search (and `/jobs/{id}`, which `detail` uses) returns the portal's own written summary:
*"Support influencer and PR activities across Nordic markets. Responsibilities include
ledgerting seedings…"*. A keyword search returns keyword-in-context extracts joined by
`...`, which pull in navigation text from the employer's page: *"… Language View profile
Employee Login … Careers Contact Get Notified for Similar Jobs"*. Both are what the portal
sent; neither is a parsing fault. It is the strongest practical reason to run `detail` on
anything a keyword search makes look unreadable.

### Four traps, each one a real defect avoided

1. **A summary line can begin with `*`.** Query terms come back emphasised, so a summary
   starts `*assistant*, Operational Excellence …`. A bullet is `*` followed by a **space**;
   emphasis is `*` followed by a word character. Filtering on a leading `*` silently drops
   the description of every matched listing.
2. **The date is not at a fixed index.** Bullet counts run 3 to 6 because tags are
   optional. Reading index 2 as the date puts a tag there whenever a listing has none.
3. **The last block swallows the page footer** — "Email me future jobs like these", the
   `OK` button, pagination bullets (`* 1`, `* [2](…)`) and the country links. Cut each
   block at `report probem` or `Email me future jobs` **before** reading bullets, or
   page numbers and `[Austria](https://englishjobsearch.at)` end up in the fields.

4. **A no-match search is padded with "alternatives".** Measured 2026-10-12 on
   `/in/<small-municipality>/engineer`: the header has **no number**
   (`# engineer English-speaking jobs in <place>`), the body says
   `No jobs currently available`, and after the footer comes a plain line
   `Alternative jobs in Denmark` followed by 20 ordinary result blocks from all over the
   country (Vejle, Horsens, Aarhus, ...). Cut the Markdown at `^Alternative jobs in` before
   splitting into blocks, and treat `No jobs currently available` as total 0. Otherwise the
   location filter looks ignored when it is not.

## Tag redirects

A single-word query that matches one of the portal's tags is redirected to a tag filter:

```
/in/kobenhavn/student?format=markdown  ->  301  /in/kobenhavn?format=markdown&tags=student
```

`format`, `page` and `include` are carried over, so the Markdown parse still works, but the
search becomes a tag filter (4 results) rather than a keyword search. `/jobs/student` (no
location) is not redirected. Multi-word queries are never redirected.

## Sorting

The page now offers `?sort=date` ("newest") next to the default relevance order. The CLI
does not use it yet; `--jobage` filters client-side on the page it fetched.

## Header

```
# 3487 English-speaking jobs in Copenhagen
# 448 student assistant English-speaking jobs in Copenhagen
```

The number directly after `# ` is the true total across all pages. On a no-match page the
number is missing (`# engineer English-speaking jobs in <place>`); see trap 4.

## There is no job-detail page

Every route to an employer's ad goes through `/clickout/{id}` or `/clickout_alt/{id}`.
Confirmed dead ends, each probed on 2026-09-15:

| Probe | Result |
|---|---|
| `/job/{id}` | 404 |
| `/jobs/{id}` | a **search** for the id string, one result, links back to the redirector |
| `/j/{id}`, `/listing/{id}`, `/{id}` | soft 404: the generic homepage text under HTTP 200 |
| `itemprop="url"` in the HTML | the redirector itself, `rel="nofollow" source="jobleads"` |
| `/sitemap` | popular **searches**, no individual listings |

`source="jobleads"` also shows the site is an aggregator: the redirector's destination is a
third party, not englishjobs.dk.

## The redirector is blocked, twice over

```
User-agent: *
Disallow: /subredirect/*
Disallow: /clickout/*
Disallow: /clickout_alt/*
Disallow: /_debug/*
…
```

Beyond robots.txt, the path is behind a bot challenge. A link fetched **seconds** after it
was issued, carrying a valid `sig`, returned HTTP 403 and "Enable JavaScript and cookies to
continue". The `sig` value is stable per listing; the accompanying `e=` token is reissued
on every request, and neither `sig` alone nor the bare path is accepted.

So the redirector is unusable from a CLI on its own terms, independently of the robots
rule, and nothing short of browser impersonation would change that. It is left to the
human: `detail` prints the link for a person to open, where the challenge resolves.

**Never store a redirector URL.** The `e=` token rotates, so a stored link is dead on the
next fetch, and `/rank` and `/apply` fetch stored URLs automatically. This skill stores
`https://englishjobs.dk/jobs/{id}` instead, which is permitted, stable and resolvable.

## Allowed location ids

From `llms.txt`. The Greater Copenhagen area:

`kobenhavn` (Copenhagen) · `frederiksberg` · `lyngby-taarbaek` (Kongens Lyngby) ·
`rudersdal` · `horsholm` · `fredensborg` · `allerod` · `egedal` · `frederikssund` ·
`helsingor` · `hillerod` · `roskilde` · `koge` · `halsnaes` · `holbaek` · `ringsted` ·
`slagelse` · `naestved` · `vordingborg` · `kalundborg` · `bornholm`

Regions: `hovedstaden` (Capital Region) · `sjaelland` · `syddanmark` · `midtjylland` ·
`nordjylland`

The rest of the country: `aalborg`, `arhus`, `odense`, `esbjerg`, `randers`, `kolding`,
`horsens`, `vejle`, `herning`, `silkeborg`, `viborg`, `holstebro`, `skive`, `thisted`,
`morso`, `jammerbugt`, `hjorring`, `frederikshavn`, `mariagerfjord`, `vesthimmerland`,
`norddjurs`, `odder`, `skanderborg`, `hedensted`, `ikast-brande`, `billund`, `varde`,
`fredericia`, `middelfart`, `assens`, `faaborg-midtfyn`, `nyborg`, `kerteminde`,
`nordfyns`, `svendborg`, `aero`, `langeland`, `haderslev`, `aabenraa`, `sonderborg`,
`tonder`, `lemvig`, `ringkobing-skjern`, `struer`, `lolland`, `guldborgsund`,
`ringkobing-skjern`

## Allowed `include` languages

`arabic` `bulgarian` `catalan` `chinese` `croatian` `czech` `danish` `dutch` `estonian`
`finnish` `french` `german` `greek` `hindi` `hungarian` `irish` `italian` `japanese`
`korean` `latvian` `lithuanian` `luxembourgish` `maltese` `norwegian` `polish`
`portuguese` `romanian` `russian` `slovenian` `spanish` `swedish` `turkish` `ukrainian`
