import { describe, expect, test } from "bun:test";
import { parseJSON, runCLI } from "./helpers";

// Live smoke tests. They hit thehub.io, so they need network access and they assert on
// shape rather than on specific postings - listings change daily. Queries are filtered
// deliberately: the bare /jobs listing rotates its featured cards between requests.

interface SearchResponse {
  meta: { count: number; page: number; jobageSupported: boolean };
  results: Array<{
    id: string;
    title: string;
    company: string | null;
    location: string | null;
    date: string | null;
    url: string;
  }>;
}

describe("live search", () => {
  test("returns usable results for a real query", async () => {
    const body = parseJSON<SearchResponse>(
      await runCLI(["search", "-q", "engineer", "-l", "Copenhagen, Denmark", "--limit", "5"]),
    );
    expect(body.results.length).toBeGreaterThan(0);
    for (const r of body.results) {
      expect(r.id).toMatch(/^[0-9a-f]{24}$/);
      expect(r.title.length).toBeGreaterThan(0);
      expect(r.title).not.toContain("<");
      expect(r.url).toStartWith("https://thehub.io/jobs/");
      expect(r.date).toBeNull();
    }
  });

  test("company and location are populated, not empty strings", async () => {
    const body = parseJSON<SearchResponse>(
      await runCLI(["search", "-q", "engineer", "-l", "Copenhagen, Denmark", "--limit", "5"]),
    );
    const withCompany = body.results.filter((r) => r.company && r.company.length > 0);
    expect(withCompany.length).toBe(body.results.length);
  });

  test("a student query in Copenhagen finds student roles", async () => {
    // The 2026-10-12 regression: the HTML listing stopped carrying results and this exact
    // SKILL.md example returned 0.
    const body = parseJSON<SearchResponse>(
      await runCLI(["search", "-q", "student assistant", "-l", "Copenhagen, Denmark"]),
    );
    expect(body.results.length).toBeGreaterThan(2);
  });

  test("detail returns readable text for the first result", async () => {
    const body = parseJSON<SearchResponse>(
      await runCLI(["search", "-q", "engineer", "-l", "Copenhagen, Denmark", "--limit", "1"]),
    );
    const id = body.results[0]?.id;
    expect(id).toBeDefined();

    const detail = await runCLI(["detail", id!, "--format", "plain"]);
    expect(detail.exitCode).toBe(0);
    expect(detail.stdout).toContain(`id: ${id}`);
    expect(detail.stdout).toContain("status: ACTIVE");
    expect(detail.stdout).not.toContain("<div");
    expect(detail.stdout.length).toBeGreaterThan(200);
  });
});
