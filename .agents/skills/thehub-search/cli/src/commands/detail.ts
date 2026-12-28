import {
  API_URL,
  buildDetailUrl,
  htmlFetch,
  jsonFetch,
  parseJobDetail,
  parseJobMeta,
  writeError,
} from "../helpers.js"

export interface DetailOpts {
  id: string
  format: "json" | "plain"
}

export async function runDetail(opts: DetailOpts): Promise<number> {
  const parsed = buildDetailUrl(opts.id)
  if (!parsed) {
    writeError(
      `Could not read a thehub.io job id from "${opts.id}" - expected a 24-character hex id or a https://thehub.io/jobs/<id> URL`,
      "BAD_ID",
    )
    return 1
  }

  let html: string
  try {
    html = await htmlFetch(parsed.url)
  } catch (err) {
    writeError(err instanceof Error ? err.message : String(err), "API_ERROR")
    return 1
  }

  if (!html) {
    writeError("Job not found", "NOT_FOUND")
    return 1
  }

  const data = parseJobDetail(html, parsed.id)
  if (data.title === "(untitled)" && !data.description) {
    writeError("Failed to parse job listing HTML", "PARSE_ERROR")
    return 1
  }

  // The page renders the same whether the listing is live or expired; only the JSON
  // endpoint says which. Best effort: a failure here leaves the fields null rather than
  // failing a detail call whose text was read fine.
  try {
    const meta = parseJobMeta(await jsonFetch(`${API_URL}/jobs/single/${parsed.id}`))
    data.status = meta.status
    data.date = meta.date
    data.expiresAt = meta.expiresAt
  } catch {
    // leave status/date/expiresAt null
  }

  if (opts.format === "json") {
    process.stdout.write(JSON.stringify(data, null, 2) + "\n")
    return 0
  }

  process.stdout.write(`id: ${data.id}\n`)
  process.stdout.write(`title: ${data.title}\n`)
  process.stdout.write(`company: ${data.company ?? "-"}\n`)
  process.stdout.write(`location: ${data.location ?? "-"}\n`)
  process.stdout.write(`employmentType: ${data.employmentType ?? "-"}\n`)
  process.stdout.write(`status: ${data.status ?? "-"}${data.status === "EXPIRED" ? " (listing has expired)" : ""}\n`)
  process.stdout.write(`date: ${data.date ?? "-"}\n`)
  process.stdout.write(`expiresAt: ${data.expiresAt ?? "-"}\n`)
  process.stdout.write(`deadline: - (thehub.io publishes none)\n`)
  process.stdout.write(`url: ${data.url}\n\n`)
  if (data.description) process.stdout.write(data.description + "\n")
  return 0
}
