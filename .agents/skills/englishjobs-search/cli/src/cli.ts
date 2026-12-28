#!/usr/bin/env bun
// Self-contained CLI for searching English Jobs Denmark (englishjobs.dk) through the
// Markdown interface the site documents for automated clients in its own /llms.txt.
// No external CLI framework, so it runs anywhere `bun` is available.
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

const HELP = `englishjobs-cli — search English Jobs Denmark (roles that do not require Danish)

USAGE
  bun run src/cli.ts search [flags]
  bun run src/cli.ts detail <id|url> [--format json|plain]

SEARCH FLAGS
  --query, -q <text>      Keywords (job title, skill, role).
  --location, -l <id>     Location id from the site's own list: kobenhavn, frederiksberg,
                          lyngby-taarbaek, horsholm, rudersdal, hovedstaden, ...
  --jobage <days>         Keep only postings dated within N days (client-side).
  --include <langs>       Extra languages you speak, dot-separated: german, german.french.
                          Adds roles needing English PLUS that language.
  --page <n>              1-indexed page (20 results/page). Default 1.
  --limit, -n <n>         Cap results emitted (client-side).
  --format <fmt>          json (default) | table | plain.

  At least one of --query or --location is required.

EXAMPLES
  bun run src/cli.ts search -q "student assistant" -l kobenhavn --jobage 14 --format table
  bun run src/cli.ts search -q engineer -l horsholm --format table
  bun run src/cli.ts search -q engineer -l kobenhavn --include german
  bun run src/cli.ts detail d04e5aadc181cc25 --format plain

THE EMPLOYER'S FULL AD
  englishjobs.dk has no job-detail page: every route to the employer's own ad goes through
  a /clickout redirector that robots.txt disallows and a bot challenge blocks. detail
  prints that link for a PERSON to open in a browser; it is never fetched here and must
  never be stored, since its token is reissued on every request.

Personal use only — keep volume low.
`

const KNOWN_FLAGS: Record<string, Set<string>> = {
  search: new Set([
    "query", "location", "jobage", "include", "page", "limit", "format", "help", "h",
  ]),
  detail: new Set(["format", "help", "h"]),
}

// From llms.txt. Validated locally so a typo fails loudly instead of returning an empty
// page that reads like "no jobs here".
const LANGUAGES = new Set([
  "arabic", "bulgarian", "catalan", "chinese", "croatian", "czech", "danish", "dutch",
  "estonian", "finnish", "french", "german", "greek", "hindi", "hungarian", "irish",
  "italian", "japanese", "korean", "latvian", "lithuanian", "luxembourgish", "maltese",
  "norwegian", "polish", "portuguese", "romanian", "russian", "slovenian", "spanish",
  "swedish", "turkish", "ukrainian",
])

async function main(): Promise<number> {
  const argv = process.argv.slice(2)
  const flags = parseFlags(argv)
  const cmd = (flags._ as string[])[0]

  if (!cmd || flags.help || flags.h) {
    process.stdout.write(HELP)
    return cmd ? 0 : 1
  }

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
          error: "give at least --query/-q or --location/-l",
          code: "NO_FILTER",
        }) + "\n",
      )
      return 1
    }

    let include: string | undefined
    if (flags.include !== undefined) {
      if (typeof flags.include !== "string") {
        process.stderr.write(
          JSON.stringify({ error: "--include needs a value, e.g. --include german", code: "BAD_ARG" }) + "\n",
        )
        return 1
      }
      const langs = flags.include.toLowerCase().split(".").filter(Boolean)
      const bad = langs.filter((l) => !LANGUAGES.has(l))
      if (bad.length) {
        process.stderr.write(
          JSON.stringify({
            error: `--include: unsupported language(s) ${bad.join(", ")}; the portal accepts a dot-separated list from its own set (german, french, spanish, ...)`,
            code: "BAD_ARG",
          }) + "\n",
        )
        return 1
      }
      if (langs.length > 4) {
        process.stderr.write(
          JSON.stringify({ error: "--include accepts at most 4 languages", code: "BAD_ARG" }) + "\n",
        )
        return 1
      }
      include = langs.join(".")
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

    const fmt = (flags.format as string) || "json"
    const opts: SearchOpts = {
      query,
      location,
      page,
      limit,
      jobage,
      include,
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
