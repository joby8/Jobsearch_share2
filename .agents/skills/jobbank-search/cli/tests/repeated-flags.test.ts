import { describe, expect, test } from "bun:test";
import { mergeRepeatedFlags, REPEATABLE_FLAGS } from "../src/helpers";
import { runCLI } from "./helpers";

// Regression: bunli keeps only the last occurrence of a repeated flag, so
// `--education 1 --education 2 --education 3 --education 4` searched
// udd=4 alone and dropped the other three without an error.

describe("mergeRepeatedFlags", () => {
  test("joins repeated repeatable flags into one comma list", () => {
    expect(
      mergeRepeatedFlags(
        ["search", "--type", "4", "--education", "1", "--education", "2", "--education", "3", "--education", "4", "--since", "2026-01-05"],
        REPEATABLE_FLAGS,
      ),
    ).toEqual(["search", "--type", "4", "--education", "1,2,3,4", "--since", "2026-01-05"]);
  });

  test("handles --flag=value and mixed forms", () => {
    expect(
      mergeRepeatedFlags(["search", "--type=4", "--type", "13", "--location=2", "--location=8"], REPEATABLE_FLAGS),
    ).toEqual(["search", "--type", "4,13", "--location", "2,8"]);
  });

  test("leaves non-repeatable flags, single flags and tokens after -- untouched", () => {
    const argv = ["search", "--key", "a", "--key", "b", "--work-area", "42", "--limit", "5", "--", "--education", "1"];
    expect(mergeRepeatedFlags(argv, REPEATABLE_FLAGS)).toEqual(argv);
  });

  test("a flag with no value is passed through for bunli to report", () => {
    expect(mergeRepeatedFlags(["search", "--education"], REPEATABLE_FLAGS)).toEqual(["search", "--education"]);
  });
});

describe("CLI still validates after merging (offline)", () => {
  test("unknown flag is still rejected", async () => {
    const result = await runCLI(["search", "--education", "47", "--education", "46", "--bogus", "1"]);
    expect(result.exitCode).toBe(1);
    expect(JSON.parse(result.stderr).code).toBe("UNKNOWN_FLAG");
  });

  test("merged repeated flags still reach schema validation", async () => {
    const result = await runCLI(["search", "--education", "47", "--education", "46", "--limit=0"]);
    expect(result.exitCode).toBe(1);
    expect(JSON.parse(result.stderr).error.option).toBe("limit");
  });
});
