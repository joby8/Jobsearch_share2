import {
  buildSearchUrl,
  jsonFetch,
  parseSearchResponse,
  writeError,
  type JobCard,
  type SortMode,
} from "../helpers.js"

export interface SearchOpts {
  query?: string
  location?: string
  page: number
  limit?: number
  sort?: SortMode
  /** Accepted for caller compatibility and deliberately unused - see the warning below. */
  jobage?: number
  format: "json" | "table" | "plain"
}

const JOBAGE_WARNING =
  "thehub.io publishes no posting date, so --jobage cannot filter and every result is of " +
  "unknown age; use --sort new to put recently added listings first"

export async function runSearch(opts: SearchOpts): Promise<number> {
  const url = buildSearchUrl({
    query: opts.query,
    location: opts.location,
    page: opts.page,
    sort: opts.sort,
  })

  let body: unknown
  try {
    body = await jsonFetch(url)
  } catch (err) {
    writeError(err instanceof Error ? err.message : String(err), "API_ERROR")
    return 1
  }
  if (!body || typeof body !== "object" || !("jobs" in body)) {
    // A shape change on the portal's side must fail loudly, not look like an empty market.
    writeError("Search endpoint returned no `jobs` object - see url-reference.md", "PARSE_ERROR")
    return 1
  }

  const parsed = parseSearchResponse(body)
  let results: JobCard[] = parsed.results
  if (opts.limit !== undefined) results = results.slice(0, opts.limit)

  if (opts.format === "json") {
    const meta: Record<string, unknown> = {
      count: results.length,
      page: opts.page,
      total: parsed.total,
      pages: parsed.pages,
      // Machine-readable notice so a caller that scopes runs by recency can detect that
      // this portal cannot be scoped, instead of silently assuming a date window held.
      jobageSupported: false,
    }
    if (opts.jobage !== undefined) meta.warning = JOBAGE_WARNING
    process.stdout.write(JSON.stringify({ meta, results }, null, 2) + "\n")
    return 0
  }

  if (results.length === 0) {
    process.stdout.write(
      "No results.\nAn unknown location returns zero results rather than an error - check the --location spelling.\n",
    )
    return 0
  }

  if (opts.format === "table") {
    const rows = results.map((r) => [
      r.id,
      (r.title ?? "").slice(0, 46),
      (r.company ?? "-").slice(0, 24),
      (r.location ?? "-").slice(0, 18),
      (r.employmentType ?? "-").slice(0, 22),
    ])
    const head = ["ID", "TITLE", "COMPANY", "LOCATION", "TYPE"]
    const widths = head.map((h, i) =>
      Math.max(h.length, ...rows.map((r) => r[i].length)),
    )
    const line = (cells: string[]) =>
      cells.map((c, i) => c.padEnd(widths[i])).join("  ").trimEnd()
    process.stdout.write(line(head) + "\n")
    process.stdout.write(widths.map((w) => "-".repeat(w)).join("  ") + "\n")
    for (const r of rows) process.stdout.write(line(r) + "\n")
    if (opts.jobage !== undefined) process.stderr.write(JOBAGE_WARNING + "\n")
    return 0
  }

  for (const r of results) {
    process.stdout.write(
      `${r.title}\n  ${r.company ?? "-"} · ${r.location ?? "-"} · ${r.employmentType ?? "-"}\n  ${r.url}\n\n`,
    )
  }
  if (opts.jobage !== undefined) process.stderr.write(JOBAGE_WARNING + "\n")
  return 0
}
