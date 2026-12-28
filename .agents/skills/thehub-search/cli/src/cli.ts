#!/usr/bin/env bun
// Self-contained CLI for searching jobs on The Hub (thehub.io), the Nordic startup and
// scale-up job board. Public pages, no authentication, no external CLI framework, so it
// runs anywhere `bun` is available with nothing installed beyond the repo clone.
//
// Personal use only. Keep volume low: this is a job search, not a crawler.

import { runSearch, type SearchOpts } from "./commands/search.js"
import { runDetail, type DetailOpts } from "./commands/detail.js"

interface Flags {
  _: string[]
  [k: string]: string | boolean | string[]
}

function parseFlags(argv: string[]): Flags {
  const flags: Flags = { _: [] }
  const alias: Record<string, string> = { q: "query", l: "location", n: "limit" }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a.startsWith("--") || a.startsWith("-")) {
      const key = alias[a.replace(/^-+/, "")] ?? a.replace(/^-+/, "")
      const next = argv[i + 1]
      if (next === undefined || next.startsWith("-")) {
        flags[key] = true
      } else {
        flags[key] = next
        i++
      }
    } else {
      ;(flags._ as string[]).push(a)
    }
  }
  return flags
}

const HELP = `thehub-cli — search jobs on The Hub (thehub.io), the Nordic startup job board

USAGE
  bun run src/cli.ts search [flags]
  bun run src/cli.ts detail <id|url> [--format json|plain]

SEARCH FLAGS
  --query, -q <text>      Keywords (job title, skill, role). Recommended.
  --location, -l <text>   Location in The Hub's own spelling, e.g. "Copenhagen, Denmark",
                          "Aarhus, Denmark", "Stockholm, Sweden". The country picks the
                          board (DK/SE/NO/FI/IS); without one, Denmark is assumed. An
                          unknown city returns ZERO results, not an error.
  --page <n>              1-indexed page (15 results/page). Default 1. JSON meta reports
                          total and pages.
  --limit, -n <n>         Cap results emitted (client-side).
  --sort <mode>           new | relevance. "new" puts recently added listings first.
  --jobage <days>         Accepted and IGNORED — the portal publishes no dates, so no
                          recency filter is possible. See --help note below.
  --format <fmt>          json (default) | table | plain.

EXAMPLES
  bun run src/cli.ts search -q "student assistant" -l "Copenhagen, Denmark" --sort new --format table
  bun run src/cli.ts search -q "engineer" -l "Copenhagen, Denmark" --page 2 --format table
  bun run src/cli.ts search -q "data" -n 10
  bun run src/cli.ts detail 6a8c5a1cd3cc31755eb77a0c --format plain

NOTE ON DATES
  The search endpoint carries no posting date, so every search result has date: null and
  --jobage cannot filter. JSON output reports meta.jobageSupported: false so a caller can
  detect it rather than assume a date window was applied. detail does report the date,
  the listing status (ACTIVE / EXPIRED) and when the listing expires.

Personal use only — keep volume low.
`

const KNOWN_FLAGS: Record<string, Set<string>> = {
  // `jobage` is listed deliberately: /scrape passes it to every portal, and an unknown
  // flag must exit 1, which would make this portal fail on every run. It is accepted,
  // ignored for filtering, and reported back in meta so nothing is silently dropped.
  search: new Set(["query", "location", "page", "limit", "sort", "jobage", "format", "help", "h"]),
  detail: new Set(["format", "help", "h"]),
}

async function main(): Promise<number> {
  const argv = process.argv.slice(2)
  const flags = parseFlags(argv)
  const cmd = (flags._ as string[])[0]

  if (!cmd || flags.help || flags.h) {
    process.stdout.write(HELP)
    return cmd ? 0 : 1
  }

  // Reject unknown flags rather than silently discarding them: a discarded filter
  // changes what the search returns with no error at all.
  const knownFlags = KNOWN_FLAGS[cmd]
  if (knownFlags) {
    for (const key of Object.keys(flags)) {
      if (key === "_" || knownFlags.has(key)) continue
      process.stderr.write(
        JSON.stringify({
          error: `unknown flag --${key} for '${cmd}' - flags are never silently ignored, because a discarded filter changes what the search returns; see --help`,
          code: "UNKNOWN_FLAG",
        }) + "\n",
      )
      return 1
    }
  }

  const parseIntFlag = (name: string, raw: string | boolean | string[]): number | null => {
    const val = typeof raw === "string" ? Number(raw.trim()) : NaN
    if (!Number.isInteger(val) || val < 1) {
      process.stderr.write(
        JSON.stringify({
          error: `--${name} must be a whole number of at least 1, got "${String(raw)}"`,
          code: "BAD_ARG",
        }) + "\n",
      )
      return null
    }
    return val
  }

  if (cmd === "search") {
    const query = typeof flags.query === "string" ? flags.query : undefined
    const location = typeof flags.location === "string" ? flags.location : undefined
    if (!query && !location) {
      process.stderr.write(
        JSON.stringify({
          error:
            'give at least --query/-q or --location/-l; an unfiltered listing rotates its featured cards between requests and is not a useful result set',
          code: "NO_FILTER",
        }) + "\n",
      )
      return 1
    }

    let page = 1
    if (flags.page !== undefined) {
      const v = parseIntFlag("page", flags.page)
      if (v === null) return 1
      page = v
    }
    let limit: number | undefined
    if (flags.limit !== undefined) {
      const v = parseIntFlag("limit", flags.limit)
      if (v === null) return 1
      limit = v
    }
    let jobage: number | undefined
    if (flags.jobage !== undefined) {
      const v = parseIntFlag("jobage", flags.jobage)
      if (v === null) return 1
      jobage = v
    }

    const sortRaw = typeof flags.sort === "string" ? flags.sort.toLowerCase() : undefined
    if (sortRaw && sortRaw !== "new" && sortRaw !== "relevance") {
      process.stderr.write(
        JSON.stringify({ error: `--sort must be "new" or "relevance", got "${sortRaw}"`, code: "BAD_ARG" }) + "\n",
      )
      return 1
    }

    const fmt = (flags.format as string) || "json"
    const opts: SearchOpts = {
      query,
      location,
      page,
      limit,
      jobage,
      sort: sortRaw as SearchOpts["sort"],
      format: (["json", "table", "plain"].includes(fmt) ? fmt : "json") as SearchOpts["format"],
    }
    return runSearch(opts)
  }

  if (cmd === "detail") {
    const id = (flags._ as string[])[1]
    if (!id) {
      process.stderr.write(JSON.stringify({ error: "detail requires an <id|url>", code: "NO_ID" }) + "\n")
      return 1
    }
    const fmt = (flags.format as string) || "json"
    const opts: DetailOpts = { id, format: fmt === "plain" ? "plain" : "json" }
    return runDetail(opts)
  }

  process.stderr.write(JSON.stringify({ error: `Unknown command "${cmd}"`, code: "BAD_CMD" }) + "\n")
  return 1
}

main()
  .then((code) => process.exit(code))
  .catch((e) => {
    process.stderr.write(
      JSON.stringify({
        error: e instanceof Error ? e.message : String(e),
        code: "INTERNAL_ERROR",
      }) + "\n",
    )
    process.exit(1)
  })
