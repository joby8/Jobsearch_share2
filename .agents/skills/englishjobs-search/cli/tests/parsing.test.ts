import { describe, expect, test } from "bun:test";
import {
  buildSearchUrl,
  idFromArg,
  isoFromPortalDate,
  parseApplyUrl,
  parseSearchMarkdown,
  stripEmphasis,
  withinJobage,
} from "../src/helpers";

// Fixture trimmed from a live Markdown response captured 2026-09-15. It deliberately
// carries the three shapes that broke earlier drafts of this parser:
//   1. a summary line that OPENS with emphasis (*assistant*, ...), which a naive
//      "skip lines starting with *" rule silently drops;
//   2. a listing with no tags at all, so the date is not at a fixed bullet index;
//   3. the page footer glued onto the final block.
const PAGE = `[![English Jobs Logo](/public/img/logo100.png "English Jobs Logo")

### ENGLISH JOBS DENMARK](/) [post a job](/publish-job)

search

# 448 student assistant English-speaking jobs in Copenhagen

[### *Student* *assistant*, Operational Excellence (Service & Solutions)](/clickout/d04e5aadc181cc25?ql=ql&sig=abc123&e=ROTATING1)

* Grundfos GmbH
* Copenhagen
* September 5
* student
* part-time
* no experience

*assistant*, Operational Excellence (Service & Solutions) Job Description *Student* *assistant*, Operational Excellence.

report probem

[### Senior Jewelry Designer - Interim](/clickout_alt/b696b17b103b195d?ql=l&sig=def456&e=ROTATING2)

* leManoosh
* københavn
* September 14

Senior Jewelry Designer needed for a 12-month interim role.

report probem

Email me future jobs like these → Email me future jobs like these:

OK

* 1
* [2](/in/kobenhavn/student_assistant?page=2)
* [»](/in/kobenhavn/student_assistant?page=2)
[next page](/in/kobenhavn/student_assistant?page=2)

* [Austria](https://englishjobsearch.at)
* [Germany](https://englishjobs.de)
* [FAQ](/faq)
* [Sitemap](/sitemap)
`;

describe("parseSearchMarkdown", () => {
  const page = parseSearchMarkdown(PAGE);

  test("reads the true total from the header, not the page size", () => {
    expect(page.total).toBe(448);
  });

  test("returns both listings and nothing from the footer", () => {
    expect(page.results).toHaveLength(2);
    expect(page.results.map((r) => r.id)).toEqual([
      "d04e5aadc181cc25",
      "b696b17b103b195d",
    ]);
  });

  test("accepts both redirector spellings for the id", () => {
    // /clickout/ and /clickout_alt/ are mixed within one page.
    expect(page.results[0].id).toBe("d04e5aadc181cc25");
    expect(page.results[1].id).toBe("b696b17b103b195d");
  });

  test("strips the emphasis the portal wraps around matched terms", () => {
    expect(page.results[0].title).toBe(
      "Student assistant, Operational Excellence (Service & Solutions)",
    );
    expect(page.results[0].title).not.toContain("*");
  });

  test("maps company, location and tags", () => {
    expect(page.results[0]).toMatchObject({
      company: "Grundfos GmbH",
      location: "Copenhagen",
      tags: ["student", "part-time", "no experience"],
    });
  });

  test("finds the date by shape, so a listing without tags still parses", () => {
    expect(page.results[1]).toMatchObject({
      company: "leManoosh",
      location: "københavn",
      date: "2026-09-14",
      tags: [],
    });
  });

  test("keeps a summary line that opens with emphasis", () => {
    // The trap: "*assistant*, Operational Excellence ..." starts with an asterisk but is
    // prose, not a bullet. Dropping it loses the description of every matched listing.
    expect(page.results[0].summary).toContain("Operational Excellence");
    expect(page.results[0].summary).not.toContain("report probem");
  });

  test("stores the portal's own listing URL, never the redirector", () => {
    for (const r of page.results) {
      expect(r.url).toBe(`https://englishjobs.dk/jobs/${r.id}`);
      expect(r.url).not.toContain("clickout");
    }
  });

  test("no footer text leaks into any field", () => {
    const blob = JSON.stringify(page.results);
    for (const junk of ["Austria", "Sitemap", "next page", "Email me future jobs"]) {
      expect(blob).not.toContain(junk);
    }
  });
});

// A no-match page, trimmed from the live response for `engineer` in a small municipality (name replaced) on
// 2026-10-12. The header carries no number, and the "alternatives" that follow are the
// latest listings from all over Denmark in the ordinary block format.
const NO_MATCH_PAGE = `# engineer English-speaking jobs in Smallville

Include languages [+]sorted by: relevance · [newest](/in/smallville/engineer?sort=date)

No jobs currently available

Try another search or provide your email below to get notified when results become available.

Email me future jobs like these → Email me future jobs like these:

OK

Alternative jobs in Denmark

[### Back-End Developer](/clickout/b7630dae606bb620?ql=ql&sig=x&e=y)

* PrimeEstate
* Vejle
* October 10
* part-time

A backend role.

report probem

[### Welder](/clickout/eb45f2fe2cb92308?ql=ql&sig=x&e=y)

* PrimeDefense USA
* Horsens
* October 10

report probem
`;

describe("parseSearchMarkdown on a no-match page", () => {
  const page = parseSearchMarkdown(NO_MATCH_PAGE);

  test("drops the alternative jobs, which never matched the search", () => {
    expect(page.results).toHaveLength(0);
  });

  test("reports zero matches and flags the page", () => {
    expect(page.total).toBe(0);
    expect(page.noMatch).toBe(true);
  });

  test("an ordinary page is not flagged", () => {
    expect(parseSearchMarkdown(PAGE).noMatch).toBe(false);
  });
});

describe("isoFromPortalDate", () => {
  const today = new Date("2026-09-15T00:00:00Z");

  test("resolves a same-year date", () => {
    expect(isoFromPortalDate("September 5", today)).toBe("2026-09-05");
    expect(isoFromPortalDate("July 25", today)).toBe("2026-07-25");
  });

  test("reads a far-future month as last year", () => {
    // "December 20" seen in September 2026 is 2025, not a posting three months out.
    expect(isoFromPortalDate("December 20", today)).toBe("2025-12-20");
  });

  test("allows the near future, where the portal is simply ahead by a day", () => {
    expect(isoFromPortalDate("September 20", today)).toBe("2026-09-20");
  });

  test("refuses anything that is not a Month Day", () => {
    expect(isoFromPortalDate("student", today)).toBeNull();
    expect(isoFromPortalDate("part-time", today)).toBeNull();
    expect(isoFromPortalDate("Septober 5", today)).toBeNull();
    expect(isoFromPortalDate("September 45", today)).toBeNull();
  });
});

describe("withinJobage", () => {
  const today = new Date("2026-09-15T00:00:00Z");
  const rows = [
    { date: "2026-09-14" },
    { date: "2026-08-01" },
    { date: null },
  ] as Parameters<typeof withinJobage>[0];

  test("drops postings older than the window", () => {
    const kept = withinJobage(rows, 14, today).map((r) => r.date);
    expect(kept).toContain("2026-09-14");
    expect(kept).not.toContain("2026-08-01");
  });

  test("keeps a posting whose date the portal omitted", () => {
    // Dropping it would hide a job for a reason that says nothing about the job.
    expect(withinJobage(rows, 14, today).some((r) => r.date === null)).toBe(true);
  });
});

describe("buildSearchUrl", () => {
  test("uses the three shapes llms.txt documents", () => {
    expect(buildSearchUrl({ query: "engineer" })).toBe(
      "https://englishjobs.dk/jobs/engineer?format=markdown",
    );
    expect(buildSearchUrl({ location: "kobenhavn" })).toBe(
      "https://englishjobs.dk/in/kobenhavn?format=markdown",
    );
    expect(buildSearchUrl({ location: "kobenhavn", query: "student assistant" })).toBe(
      "https://englishjobs.dk/in/kobenhavn/student%20assistant?format=markdown",
    );
  });

  test("carries page and include", () => {
    const url = buildSearchUrl({ location: "kobenhavn", page: 2, include: "german" });
    expect(url).toContain("page=2");
    expect(url).toContain("include=german");
  });

  test("omits page 1", () => {
    expect(buildSearchUrl({ location: "kobenhavn", page: 1 })).not.toContain("page=");
  });
});

describe("idFromArg", () => {
  test("accepts a bare 16-hex id and a listing URL", () => {
    expect(idFromArg("d04e5aadc181cc25")).toBe("d04e5aadc181cc25");
    expect(idFromArg("https://englishjobs.dk/jobs/d04e5aadc181cc25")).toBe(
      "d04e5aadc181cc25",
    );
  });

  test("refuses a look-alike host", () => {
    expect(idFromArg("https://englishjobs.dk.evil.test/jobs/d04e5aadc181cc25")).toBeNull();
  });

  test("refuses junk", () => {
    expect(idFromArg("not-an-id")).toBeNull();
    expect(idFromArg("")).toBeNull();
  });
});

describe("parseApplyUrl", () => {
  test("returns the signed redirector for a person to open", () => {
    const url = parseApplyUrl(PAGE, "d04e5aadc181cc25");
    expect(url).toBe(
      "https://englishjobs.dk/clickout/d04e5aadc181cc25?ql=ql&sig=abc123&e=ROTATING1",
    );
  });

  test("returns null when the id is not on the page", () => {
    expect(parseApplyUrl(PAGE, "0000000000000000")).toBeNull();
  });
});

describe("stripEmphasis", () => {
  test("removes emphasis and collapses whitespace", () => {
    expect(stripEmphasis("*Student* *assistant* in Group FP&A")).toBe(
      "Student assistant in Group FP&A",
    );
  });

  test("leaves an escaped asterisk as a literal", () => {
    expect(stripEmphasis("5 \\* 3")).toBe("5 * 3");
  });
});
