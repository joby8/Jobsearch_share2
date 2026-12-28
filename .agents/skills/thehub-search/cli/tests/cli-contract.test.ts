import { describe, expect, test } from "bun:test";
import { runCLI } from "./helpers";

describe("thehub CLI error contract", () => {
  test("search without any filter fails with JSON on stderr", async () => {
    const r = await runCLI(["search"]);
    expect(r.exitCode).toBe(1);
    expect(r.stdout).toBe("");
    expect(JSON.parse(r.stderr).code).toBe("NO_FILTER");
  });

  test("detail without an id fails before making a request", async () => {
    const r = await runCLI(["detail"]);
    expect(r.exitCode).toBe(1);
    expect(JSON.parse(r.stderr).code).toBe("NO_ID");
  });

  test("a bogus flag exits 1 rather than being silently ignored", async () => {
    const r = await runCLI(["search", "-q", "engineer", "--fresh", "7"]);
    expect(r.exitCode).toBe(1);
    expect(JSON.parse(r.stderr).code).toBe("UNKNOWN_FLAG");
  });

  test("an invalid numeric option fails before making a request", async () => {
    const r = await runCLI(["search", "-q", "engineer", "--page", "zero"]);
    expect(r.exitCode).toBe(1);
    expect(JSON.parse(r.stderr).code).toBe("BAD_ARG");
  });

  test("--jobage is accepted, because /scrape passes it to every portal", async () => {
    // Rejecting it would make this portal fail on every scheduled run. It is accepted,
    // ignored for filtering, and reported in meta so nothing is dropped in silence.
    const r = await runCLI(["search", "-q", "engineer", "--jobage", "14", "--limit", "1"]);
    expect(r.exitCode).toBe(0);
    const body = JSON.parse(r.stdout);
    expect(body.meta.jobageSupported).toBe(false);
    expect(body.meta.warning).toContain("no posting date");
  });

  test("an unknown --sort value is refused", async () => {
    const r = await runCLI(["search", "-q", "engineer", "--sort", "oldest"]);
    expect(r.exitCode).toBe(1);
    expect(JSON.parse(r.stderr).code).toBe("BAD_ARG");
  });
});
