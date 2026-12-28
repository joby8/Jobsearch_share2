import {
  BASE_URL,
  idFromArg,
  mdFetch,
  parseApplyUrl,
  parseSearchMarkdown,
  writeError,
  type JobDetail,
} from "../helpers.js"

export interface DetailOpts {
  id: string
  format: "json" | "plain"
}

export async function runDetail(opts: DetailOpts): Promise<number> {
  const id = idFromArg(opts.id)
  if (!id) {
    writeError(
      `Could not read an englishjobs.dk listing id from "${opts.id}" - expected 16 hex characters or a https://englishjobs.dk/jobs/<id> URL`,
      "BAD_ID",
    )
    return 1
  }

  // /jobs/<id> is a search for the id string, which returns exactly that listing. It is
  // the only route to a single listing the site offers on a permitted path - there is no
  // job-detail page at all (see ../../url-reference.md). A listing that has expired drops
  // out of the index, so an empty result here is a real "gone", which makes this a
  // usable liveness check.
  const url = `${BASE_URL}/jobs/${id}?format=markdown`
  let md: string
  try {
    md = await mdFetch(url)
  } catch (err) {
    writeError(err instanceof Error ? err.message : String(err), "API_ERROR")
    return 1
  }

  const { results } = parseSearchMarkdown(md)
  const hit = results.find((r) => r.id === id) ?? results[0]
  if (!hit) {
    writeError("Job not found - it may have expired and left the index", "NOT_FOUND")
    return 1
  }

  const data: JobDetail = { ...hit, applyUrl: parseApplyUrl(md, id) }

  if (opts.format === "json") {
    process.stdout.write(JSON.stringify(data, null, 2) + "\n")
    return 0
  }

  process.stdout.write(`id: ${data.id}\n`)
  process.stdout.write(`title: ${data.title}\n`)
  process.stdout.write(`company: ${data.company ?? "-"}\n`)
  process.stdout.write(`location: ${data.location ?? "-"}\n`)
  process.stdout.write(`date: ${data.date ?? "-"}\n`)
  process.stdout.write(`tags: ${data.tags.join(", ") || "-"}\n`)
  process.stdout.write(`url: ${data.url}\n`)
  process.stdout.write("\n")
  process.stdout.write(`${data.summary ?? "(no summary published)"}\n`)
  process.stdout.write("\n")
  if (data.applyUrl) {
    process.stdout.write(
      "Full ad: open this in a browser. It is a signed, short-lived redirect that only\n" +
        "resolves for a person, and it must not be stored or fetched from code.\n" +
        data.applyUrl +
        "\n",
    )
  } else {
    process.stdout.write("Full ad: no apply link published for this listing.\n")
  }
  return 0
}
