# Company Sources for /outreach

<!-- Template. Companion to job-scraper/search-queries.md: that file finds postings, this one
     finds companies that are not posting. Fill the [PLACEHOLDERS], or let /outreach derive
     them from your profile on the first run and offer to save them here. -->

The target is deliberately different from `search-queries.md`: **smaller companies**. A
2000-person employer has an HR department, an ATS and a careers page. `/scrape` finds it, and
a speculative email there lands in the same queue as everyone else's. The sweet spot for this
channel is roughly **10-250 employees**: big enough to need help, small enough that the CTO
reads their own mail and can create a position without a budget process.

If the sectors or places below are still placeholders, derive them from
`01-candidate-profile.md`, the target sectors in `CLAUDE.md` and the Location Filter in
`search-queries.md`, and tell the user which ones you used.

---

## Sectors

**Core (your target sectors):**
- [YOUR_SECTOR_1]
- [YOUR_SECTOR_2]

**Widened (neighbouring fields where the same skills count):**
- [YOUR_SECTOR_3]
- Hardware or software startups and university spin-outs: small, technical, often with no HR
  function at all
- Consultancies and service companies that do your kind of work for others

---

## Where to find companies

Each source below is a **pattern to check, not a verified fact**. Confirm that a directory or
member list exists and is current before relying on it, and never treat a listing as proof
that a company is still at the address given.

- **Cluster and association member lists.** Industry associations publish member
  directories, the densest source of small named companies in a sector.
- **Science parks and incubators.** Tenant lists are the right company size and already
  filtered by location.
- **The national company register.** Often searchable by industry code, municipality and
  number of employees.
- **Conference and trade-fair exhibitor lists.** Public, and they name small companies that
  no job board covers.
- **Supplier and partner pages of the big employers** on your Target Companies list. Their
  suppliers are the right size and invisible to job boards.
- **University-adjacent.** Partner pages of departments, spin-out directories, companies
  named in press releases.

### Coverage rule: read before writing any query

**Cover the whole profile, not its headline.** Before searching, list the candidate's
competence areas from `01-candidate-profile.md` and make sure at least one query serves each.
The most *distinctive* item in a profile is not the same as its *largest* area. If most
queries carry the same keyword, the shortlist will be one-sided, and that says something
about the queries, not about the candidate. Query the breadth, then let scoring sort the fit.

**Search patterns** (WebSearch; one group per competence area, so a missing group is visible):

```
# [COMPETENCE_AREA_1]
[keyword] company [YOUR_CITY]
[keyword] startup [YOUR_CITY] spin-out

# [COMPETENCE_AREA_2]
[keyword] manufacturer [YOUR_COUNTRY] small company
[keyword in the local language] [YOUR_CITY]

# Cross-cutting
"[YOUR_SCIENCE_PARK]" companies [keyword] OR [keyword]
```

---

## The language angle

Worth a check on every candidate company if you speak a language few local candidates do.
Look for a parent company, customers, suppliers, documentation or a founder with that
language. Where it is true, it earns a sentence in the email. Where it is not, drop it
silently: a manufactured connection is worse than none.

---

## Location

Use the Location Filter tiers in `search-queries.md`; they are not repeated here, so the two
files cannot drift apart. A company's headquarters is not its local site: confirm the address
the user would actually travel to before assigning a tier.

---

## Already covered: do not re-propose

The companies in `search-queries.md` under **Target Companies** are monitored by `/scrape`.
They are usually large and they advertise, so a speculative email adds little. One exception
is worth making deliberately: a specific named team or lab inside one of them, where the user
has a concrete connection and a named person.

---

## Companies already contacted

Held in `outreach/companies.json`, not here. Never write a company name into this file as a
record of contact: this file is tracked in git, that state file is not.
