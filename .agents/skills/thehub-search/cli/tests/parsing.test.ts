import { describe, expect, test } from "bun:test";
import {
  buildDetailUrl,
  buildSearchUrl,
  countryCodeFor,
  parseJobDetail,
  parseJobMeta,
  parseSearchResponse,
} from "../src/helpers";

// Fixtures trimmed from live responses: the search endpoint's JSON (captured 2026-10-12)
// and one detail page (captured 2026-09-14). The search fixture includes a remote job
// with no location object and a duplicated id, the two shapes most likely to break it.

const SEARCH = {
  jobs: {
    total: 28,
    limit: 15,
    page: 1,
    pages: 2,
    docs: [
      {
        id: "6aba7aebc0690bd68b9d6dae",
        title: "Founders Associate (Part-time/Student Assistant)",
        location: { country: "Denmark", locality: "Copenhagen", address: "Copenhagen, Denmark" },
        isRemote: false,
        jobPositionTypes: ["5b8e46b3853f039706b6ea72"],
        isFeatured: true,
        company: { id: "x", key: "levitate", name: "Levitate" },
      },
      {
        id: "6a917fadea9070db04dc909f",
        title: "Full-Stack Engineer &mdash; Backend &amp; Cloud ",
        location: { country: "Denmark", locality: "København", address: "København, Denmark" },
        isRemote: false,
        jobPositionTypes: ["5b8e46b3853f039706b6ea70", "5b8e46b3853f039706b6ea71"],
        company: { name: "Envira " },
      },
      {
        id: "6aba7aebc0690bd68b9d6dae",
        title: "Founders Associate (Part-time/Student Assistant)",
        company: { name: "Levitate" },
      },
      {
        id: "6ac0000000000000000000aa",
        title: "Remote Analyst",
        isRemote: true,
        jobPositionTypes: [],
        company: { name: "Somewhere" },
      },
      { id: "not-an-id", title: "Broken" },
      { id: "6ac0000000000000000000bb", title: "" },
    ],
  },
  featuredJobs: { docs: [] },
};

const DETAIL = `<html><head>
<meta property="og:title" content="The Hub | Senior Engineer | Embankment">
<meta property="og:url" content="https://thehub.io/jobs/6a8c5a1cd3cc31755eb77a0c">
</head><body>
<h2 class="view-job-details__title">Senior Engineer</h2> <div class="bullet-inline-list text-gray-700">
<a href="/startups/embankment">Embankment
</a> <a href="/jobs?location=Copenhagen,%20Denmark">Copenhagen</a> <a href="/jobs?positionTypes=5b8e46b3853f039706b6ea70">Full-time</a>
</div>
<div class="view-job-details__body"><p>About Embankment</p><p>Fund operations still run on manual processes and spreadsheets.</p><p>We are expanding our engineering team.</p></div>
<div class="view-job-details__company__text"><div>Embankment wish to change the level of services available to fund managers.</div></div>
</body></html>`;

describe("parseSearchResponse", () => {
  const page = parseSearchResponse(SEARCH);
  const cards = page.results;

  test("keeps valid entries once each and skips malformed ones", () => {
    expect(cards.map((c) => c.id)).toEqual([
      "6aba7aebc0690bd68b9d6dae",
      "6a917fadea9070db04dc909f",
      "6ac0000000000000000000aa",
    ]);
  });

  test("maps title, company, location and employment type", () => {
    expect(cards[0]).toMatchObject({
      title: "Founders Associate (Part-time/Student Assistant)",
      company: "Levitate",
      location: "Copenhagen",
      employmentType: "Student",
      url: "https://thehub.io/jobs/6aba7aebc0690bd68b9d6dae",
    });
  });

  test("decodes entities, trims, and joins several job types", () => {
    expect(cards[1].title).toBe("Full-Stack Engineer — Backend & Cloud");
    expect(cards[1].company).toBe("Envira");
    expect(cards[1].location).toBe("København");
    expect(cards[1].employmentType).toBe("Full-time, Part-time");
  });

  test("a remote job without a location object is labelled Remote", () => {
    expect(cards[2].location).toBe("Remote");
    expect(cards[2].employmentType).toBeNull();
  });

  test("date is null on every search result, because the endpoint carries none", () => {
    for (const c of cards) expect(c.date).toBeNull();
  });

  test("reports total and pages", () => {
    expect(page.total).toBe(28);
    expect(page.pages).toBe(2);
  });

  test("an unexpected shape yields no results rather than throwing", () => {
    expect(parseSearchResponse(null).results).toEqual([]);
    expect(parseSearchResponse({ jobs: { docs: "x" } }).results).toEqual([]);
  });
});

describe("parseJobMeta", () => {
  test("reads status, posting date and listing expiry", () => {
    expect(
      parseJobMeta({
        status: "EXPIRED",
        publishedAt: "2025-12-16T16:27:23.985Z",
        expirationDate: "2026-01-27",
      }),
    ).toEqual({ status: "EXPIRED", date: "2025-12-16", expiresAt: "2026-01-27" });
  });

  test("missing fields come back null", () => {
    expect(parseJobMeta(null)).toEqual({ status: null, date: null, expiresAt: null });
  });
});

describe("parseJobDetail", () => {
  const job = parseJobDetail(DETAIL, "6a8c5a1cd3cc31755eb77a0c");

  test("reads title, company and the company URL from the links under the title", () => {
    expect(job.title).toBe("Senior Engineer");
    expect(job.company).toBe("Embankment");
    expect(job.companyUrl).toBe("https://thehub.io/startups/embankment");
    expect(job.location).toBe("Copenhagen");
    expect(job.employmentType).toBe("Full-time");
  });

  test("description is the job body, not the company blurb", () => {
    expect(job.description).toContain("expanding our engineering team");
    expect(job.description).not.toContain("wish to change the level of services");
    expect(job.companyAbout).toContain("wish to change the level of services");
  });

  test("deadline and applyUrl are null because the portal has none", () => {
    expect(job.deadline).toBeNull();
    expect(job.applyUrl).toBeNull();
  });

  test("falls back to og:title when the heading is missing", () => {
    const noHeading = DETAIL.replace(
      '<h2 class="view-job-details__title">Senior Engineer</h2>',
      "",
    );
    expect(parseJobDetail(noHeading, "x").title).toBe("Senior Engineer");
  });
});

describe("buildSearchUrl", () => {
  test("targets the search endpoint with `search`, the only keyword parameter honoured", () => {
    const url = buildSearchUrl({ query: "student assistant" });
    expect(url).toStartWith("https://thehub.io/api/v2/jobsandfeatured?");
    expect(url).toContain("search=student+assistant");
  });

  test("always sends a countryCode - without one the endpoint finds almost nothing", () => {
    expect(buildSearchUrl({ query: "x" })).toContain("countryCode=DK");
    expect(buildSearchUrl({ query: "x", location: "Stockholm, Sweden" })).toContain(
      "countryCode=SE",
    );
  });

  test("composes location, page and sorting", () => {
    const url = buildSearchUrl({
      query: "engineer",
      location: "Copenhagen, Denmark",
      page: 2,
      sort: "new",
    });
    expect(url).toContain("search=engineer");
    expect(url).toContain("location=Copenhagen%2C+Denmark");
    expect(url).toContain("page=2");
    expect(url).toContain("sorting=newJobs");
  });

  test("omits page 1, which the portal does not need", () => {
    expect(buildSearchUrl({ query: "x", page: 1 })).not.toContain("page=");
  });
});

describe("countryCodeFor", () => {
  test("reads the country from the last part, falling back to DK", () => {
    expect(countryCodeFor("Copenhagen, Denmark")).toBe("DK");
    expect(countryCodeFor("Oslo, Norway")).toBe("NO");
    expect(countryCodeFor("Odense")).toBe("DK");
    expect(countryCodeFor(undefined)).toBe("DK");
  });
});

describe("buildDetailUrl", () => {
  test("accepts a bare 24-hex id", () => {
    expect(buildDetailUrl("6a8c5a1cd3cc31755eb77a0c")?.id).toBe("6a8c5a1cd3cc31755eb77a0c");
  });

  test("accepts a thehub.io job URL and rebuilds the canonical form", () => {
    const got = buildDetailUrl("https://thehub.io/jobs/6a8c5a1cd3cc31755eb77a0c?utm=x");
    expect(got?.url).toBe("https://thehub.io/jobs/6a8c5a1cd3cc31755eb77a0c");
  });

  test("refuses a look-alike host, so a stored URL cannot redirect the fetch", () => {
    expect(buildDetailUrl("https://thehub.io.evil.test/jobs/6a8c5a1cd3cc31755eb77a0c")).toBeNull();
  });

  test("refuses junk", () => {
    expect(buildDetailUrl("not-an-id")).toBeNull();
    expect(buildDetailUrl("")).toBeNull();
  });
});
