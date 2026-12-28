import { describe, expect, test } from "bun:test";
import { parseJSON, runCLI } from "./helpers";

// Live smoke tests. They hit englishjobs.dk and assert on shape rather than on specific
// postings, since listings change daily.

interface SearchResponse {
  meta: { count: number; page: number; total: number | null };
  results: Array<{
    id: string;
    title: string;
    company: string | null;
    location: string | null;
    date: string | null;
    tags: string[];
    url: string;
  }>;
}

interface DetailResponse {
  id: string;
  title: string;
  summary: string | null;
  applyUrl: string | null;
  url: string;
}

describe("live search", () => {
  test("returns usable results for a real query", async () => {
    const body = parseJSON<SearchResponse>(
      await runCLI(["search", "-q", "engineer", "-l", "kobenhavn", "--limit", "5"]),
    );
    expect(body.results.length).toBeGreaterThan(0);
    expect(body.meta.total).toBeGreaterThan(0);
    for (const r of body.results) {
      expect(r.id).toMatch(/^[0-9a-f]{16}$/);
      expect(r.title.length).toBeGreaterThan(0);
      expect(r.title).not.toContain("*");
      expect(r.url).toBe(`https://englishjobs.dk/jobs/${r.id}`);
    }
  });

  test("company and date are populated on real listings", async () => {
    const body = parseJSON<SearchResponse>(
      await runCLI(["search", "-q", "engineer", "-l", "kobenhavn", "--limit", "10"]),
    );
    const withCompany = body.results.filter((r) => r.company);
    const withDate = body.results.filter((r) => r.date && /^\d{4}-\d{2}-\d{2}$/.test(r.date));
    expect(withCompany.length).toBe(body.results.length);
    expect(withDate.length).toBeGreaterThan(body.results.length / 2);
  });

  test("no footer text leaks into the fields", async () => {
    const body = parseJSON<SearchResponse>(
      await runCLI(["search", "-l", "kobenhavn", "--limit", "20"]),
    );
    const blob = JSON.stringify(body.results);
    for (const junk of ["Austria", "next page", "Sitemap", "llms.txt"]) {
      expect(blob).not.toContain(junk);
    }
  });

  test("--jobage narrows the set rather than being ignored", async () => {
    const wide = parseJSON<SearchResponse>(
      await runCLI(["search", "-l", "kobenhavn", "-q", "assistant"]),
    );
    const narrow = parseJSON<SearchResponse>(
      await runCLI(["search", "-l", "kobenhavn", "-q", "assistant", "--jobage", "3"]),
    );
    expect(narrow.results.length).toBeLessThanOrEqual(wide.results.length);
    for (const r of narrow.results) {
      if (!r.date) continue;
      const age = (Date.now() - Date.parse(`${r.date}T00:00:00Z`)) / 86400000;
      expect(age).toBeLessThan(5);
    }
  });

  test("a location filter never returns jobs from elsewhere in the country", async () => {
    // The 2026-10-12 regression: `engineer` in a small municipality had no match, and the
    // portal's "Alternative jobs in Denmark" (Vejle, Horsens, Aarhus) came back as results.
    const body = parseJSON<SearchResponse & { meta: { warning?: string } }>(
      await runCLI(["search", "-q", "engineer", "-l", "horsholm"]),
    );
    if (body.meta.total === 0) {
      expect(body.results).toHaveLength(0);
      expect(body.meta.warning).toContain("no match");
    }
    const far = body.results.filter((r) => /Vejle|Horsens|Aarhus|Kolding|Odense/i.test(r.location ?? ""));
    expect(far).toHaveLength(0);
  });

  test("detail returns the listing plus a browser-only apply link", async () => {
    const body = parseJSON<SearchResponse>(
      await runCLI(["search", "-q", "engineer", "-l", "kobenhavn", "--limit", "1"]),
    );
    const id = body.results[0]?.id;
    expect(id).toBeDefined();

    const detail = parseJSON<DetailResponse>(await runCLI(["detail", id!]));
    expect(detail.id).toBe(id);
    expect(detail.title.length).toBeGreaterThan(0);
    expect(detail.url).toBe(`https://englishjobs.dk/jobs/${id}`);
    // The redirector is handed to the user, never stored as the listing URL.
    if (detail.applyUrl) expect(detail.applyUrl).toContain("/clickout");
  });
});
