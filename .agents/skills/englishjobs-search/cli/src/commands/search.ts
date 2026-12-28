import {
  buildSearchUrl,
  mdFetch,
  parseSearchMarkdown,
  withinJobage,
  writeError,
  type JobResult,
} from "../helpers.js"

export interface SearchOpts {
  query?: string
  location?: string
  page: number
  limit?: number
  jobage?: number
  include?: string
  format: "json" | "table" | "plain"
}

export async function runSearch(opts: SearchOpts): Promise<number> {
  const url = buildSearchUrl({
    query: opts.query,
    location: opts.location,
    page: opts.page,
    include: opts.include,
  })

  let md: string
  try {
    md = await mdFetch(url)
  } catch (err) {
    writeError(err instanceof Error ? err.message : String(err), "API_ERROR")
    return 1
  }

  const page = parseSearchMarkdown(md)
  let results: JobResult[] = page.results
  if (opts.jobage !== undefined) results = withinJobage(results, opts.jobage)
  if (opts.limit !== undefined) results = results.slice(0, opts.limit)

  if (opts.format === "json") {
    const meta: Record<string, unknown> = {
      count: results.length,
      page: opts.page,
      total: page.total,
    }
    if (opts.jobage !== undefined) meta.jobage = opts.jobage
    if (opts.include) meta.include = opts.include
    if (page.noMatch) {
      meta.warning =
        "the portal found no match for this query and location; the unrelated " +
        "\"Alternative jobs in Denmark\" it shows instead were dropped"
    }
    process.stdout.write(JSON.stringify({ meta, results }, null, 2) + "\n")
    return 0
  }

  if (results.length === 0) {
    if (page.noMatch) {
      process.stdout.write(
        "No results: the portal has no match for this query in this location.\n" +
          "(It pads such pages with unrelated \"Alternative jobs in Denmark\"; those are dropped.)\n",
      )
      return 0
    }
    process.stdout.write(
      "No results.\nCheck that --location is one of the site's own ids (kobenhavn, lyngby-taarbaek, hovedstaden, ...); see url-reference.md.\n",
    )
    return 0
  }

  if (opts.format === "table") {
    const rows = results.map((r) => [
      r.id,
      (r.title ?? "").slice(0, 44),
      (r.company ?? "-").slice(0, 22),
      (r.location ?? "-").slice(0, 14),
      r.date ?? "-",
      r.tags.join(",").slice(0, 22) || "-",
    ])
    const head = ["ID", "TITLE", "COMPANY", "LOCATION", "DATE", "TAGS"]
    const widths = head.map((h, i) => Math.max(h.length, ...rows.map((r) => r[i].length)))
    const line = (cells: string[]) =>
      cells.map((c, i) => c.padEnd(widths[i])).join("  ").trimEnd()
    process.stdout.write(line(head) + "\n")
    process.stdout.write(widths.map((w) => "-".repeat(w)).join("  ") + "\n")
    for (const r of rows) process.stdout.write(line(r) + "\n")
    if (page.total !== null) {
      process.stdout.write(`\n${results.length} shown, ${page.total} total across all pages\n`)
    }
    return 0
  }

  for (const r of results) {
    process.stdout.write(
      `${r.title}\n  ${r.company ?? "-"} · ${r.location ?? "-"} · ${r.date ?? "no date"}` +
        `${r.tags.length ? " · " + r.tags.join(", ") : ""}\n  ${r.url}\n\n`,
    )
  }
  return 0
}
