import { describe, expect, test } from "bun:test";
import { runCLI } from "./helpers";

describe("englishjobs CLI error contract", () => {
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

  test("an unsupported --include language is refused, not sent", async () => {
    // A typo would otherwise come back as an ordinary empty page, which reads like
    // "no such jobs" rather than "no such language".
    const r = await runCLI(["search", "-q", "engineer", "--include", "klingon"]);
    expect(r.exitCode).toBe(1);
    expect(JSON.parse(r.stderr).code).toBe("BAD_ARG");
    expect(r.stderr).toContain("klingon");
  });

  test("a bad detail id fails before making a request", async () => {
    const r = await runCLI(["detail", "not-an-id"]);
    expect(r.exitCode).toBe(1);
    expect(JSON.parse(r.stderr).code).toBe("BAD_ID");
  });
});
