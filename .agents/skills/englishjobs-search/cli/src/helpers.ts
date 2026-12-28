// Data source: englishjobs.dk, through the Markdown interface the site documents for
// automated clients in its own /llms.txt. Not scraped HTML - the site publishes these URL
// patterns and a `format=markdown` mode for exactly this use.
//
// What this deliberately does NOT touch: /clickout/ and /clickout_alt/, the redirectors
// that lead to the employer's ad. robots.txt disallows them, and they sit behind a bot
// challenge that returns 403 even to a link issued seconds earlier with a valid
// signature. See ../../url-reference.md.

export const BASE_URL = "https://englishjobs.dk"

export function writeError(error: string, code: string): void {
  process.stderr.write(JSON.stringify({ error, code }) + "\n")
}

const UA = "Mozilla/5.0 (compatible; englishjobs-search-cli/1.0)"

/** Fetch with exponential backoff on 429/5xx. Returns "" on a 404. */
export async function mdFetch(url: string): Promise<string> {
  const maxRetries = 6
  let delay = 500
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const response = await fetch(url, {
      headers: {
        "User-Agent": UA,
        Accept: "text/markdown,text/plain;q=0.9,*/*;q=0.8",
        "Accept-Language": "en;q=0.9,da;q=0.8",
      },
      redirect: "follow",
      signal: AbortSignal.timeout(15000),
    })
    if (response.status === 429 || response.status >= 500) {
      if (attempt === maxRetries) {
        throw new Error(`Request failed: ${response.status} ${response.statusText}`)
      }
      const jitter = Math.floor(Math.random() * 500)
      await new Promise((r) => setTimeout(r, delay + jitter))
      delay = Math.min(delay * 2, 8000)
      continue
    }
    if (response.status === 404) return ""
    if (!response.ok) {
      throw new Error(`Request failed: ${response.status} ${response.statusText}`)
    }
    return response.text()
  }
  throw new Error("Request failed after max retries")
}

export interface JobResult {
  id: string
  title: string
  company: string | null
  location: string | null
  /** ISO date. The portal prints "Month Day" with no year; see isoFromPortalDate. */
  date: string | null
  tags: string[]
  summary: string | null
  url: string
}

export interface JobDetail extends JobResult {
  /**
   * The signed redirector link, for a PERSON to open in a browser.
   *
   * Never store it and never fetch it from code: the `e=` token is reissued on every
   * request, so a stored link is dead, robots.txt disallows the path, and a bot challenge
   * answers 403 regardless. A human browser resolves the challenge normally.
   */
  applyUrl: string | null
}

/** Strip the `*emphasis*` the portal wraps around matched query terms. */
export function stripEmphasis(text: string): string {
  let out = text
  for (let i = 0; i < 4; i++) {
    const next = out.replace(/\*([^*\n]{1,120})\*/g, "$1")
    if (next === out) break
    out = next
  }
  return out.replace(/\\\*/g, "*").replace(/\s+/g, " ").trim()
}

const MONTHS: Record<string, number> = {
  january: 1, february: 2, march: 3, april: 4, may: 5, june: 6,
  july: 7, august: 8, september: 9, october: 10, november: 11, december: 12,
}

/**
 * "September 5" -> "2026-09-05".
 *
 * The portal prints no year. Assume the current one, and step back a year when that would
 * put the posting more than a month into the future - which is what a December date read
 * in January actually means.
 */
export function isoFromPortalDate(text: string, today: Date = new Date()): string | null {
  const m = text.trim().match(/^([A-Za-z]+)\s+(\d{1,2})$/)
  if (!m) return null
  const month = MONTHS[m[1].toLowerCase()]
  if (!month) return null
  const day = parseInt(m[2], 10)
  if (day < 1 || day > 31) return null

  let year = today.getUTCFullYear()
  const candidate = Date.UTC(year, month - 1, day)
  const cutoff = today.getTime() + 31 * 24 * 60 * 60 * 1000
  if (candidate > cutoff) year -= 1

  const pad = (n: number) => String(n).padStart(2, "0")
  return `${year}-${pad(month)}-${pad(day)}`
}

/** Is this line a Markdown list item, rather than a line opening with emphasis? */
function isBullet(line: string): boolean {
  // "* Grundfos GmbH" is a bullet. "*assistant*, Operational Excellence" is a summary
  // line that happens to start with emphasis - the space is the whole distinction, and
  // missing it drops the description of every listing that matched the query.
  return /^\*\s/.test(line)
}

// Everything from here on is page furniture, not part of the listing.
const BLOCK_END = /(^|\n)\s*(report probem|Email me future jobs)/i

// A search with no matches does not come back empty. The page says "No jobs currently
// available", then lists "Alternative jobs in Denmark": the latest listings from anywhere
// in the country, in the same block format as real results. Measured 2026-10-12:
// `engineer` in a small municipality had no match and returned 20 jobs from Vejle, Horsens,
// Aarhus and elsewhere, which read as a location filter being ignored.
const NO_MATCH = /^No jobs currently available\b/m
const ALTERNATIVES = /^Alternative jobs in\b/m

export interface SearchPage {
  total: number | null
  results: JobResult[]
  /** True when the portal reported no match and padded the page with alternatives. */
  noMatch: boolean
}

export function parseSearchMarkdown(md: string): SearchPage {
  const noMatch = NO_MATCH.test(md)
  // Read only what precedes the alternatives section; those listings never matched.
  const alt = md.search(ALTERNATIVES)
  if (alt !== -1) md = md.slice(0, alt)

  const totalMatch = md.match(/^#\s+([\d.,]+)\s+.*English-speaking jobs/mi)
  const total = totalMatch
    ? parseInt(totalMatch[1].replace(/[.,]/g, ""), 10)
    : noMatch
      ? 0
      : null

  const results: JobResult[] = []
  const seen = new Set<string>()
  const blocks = ("\n" + md).split(/\n\[###\s+/).slice(1)

  for (const raw of blocks) {
    // Cut the footer off before reading anything: the final block otherwise carries the
    // pagination bullets and the country links straight into the fields.
    const end = raw.search(BLOCK_END)
    const block = end === -1 ? raw : raw.slice(0, end)

    const head = block.split("\n")[0] ?? ""
    const idMatch = head.match(/\]\(\/clickout(?:_alt)?\/([0-9a-f]{16})/i)
    if (!idMatch) continue
    const id = idMatch[1].toLowerCase()
    if (seen.has(id)) continue
    seen.add(id)

    const title = stripEmphasis(head.split("](")[0] ?? "")
    if (!title) continue

    const lines = block.split("\n").slice(1).map((l) => l.trim()).filter(Boolean)
    const bullets = lines.filter(isBullet).map((l) => stripEmphasis(l.replace(/^\*\s+/, "")))
    const free = lines.filter((l) => !isBullet(l) && !l.startsWith("["))

    // The date is found by shape, never by index: tags are optional, so bullet counts run
    // 3 to 6 and a fixed position lands on a tag whenever a listing carries no date.
    let date: string | null = null
    const rest: string[] = []
    for (const b of bullets) {
      const iso: string | null = date === null ? isoFromPortalDate(b) : null
      if (iso) date = iso
      else rest.push(b)
    }

    results.push({
      id,
      title,
      company: rest[0] ?? null,
      location: rest[1] ?? null,
      date,
      tags: rest.slice(2),
      summary: free.length ? stripEmphasis(free.join(" ")).slice(0, 600) || null : null,
      url: `${BASE_URL}/jobs/${id}`,
    })
  }

  return { total, results, noMatch }
}

/** The signed redirector for one listing, for a person to open. */
export function parseApplyUrl(md: string, id: string): string | null {
  const re = new RegExp(`\\]\\((/clickout(?:_alt)?/${id}\\?[^)]+)\\)`, "i")
  const m = md.match(re)
  return m ? `${BASE_URL}${m[1].replace(/&amp;/g, "&")}` : null
}

export interface SearchUrlOpts {
  query?: string
  location?: string
  page?: number
  include?: string
}

/** Build a search URL following the patterns llms.txt documents. */
export function buildSearchUrl(opts: SearchUrlOpts): string {
  const q = opts.query ? encodeURIComponent(opts.query.trim()) : ""
  const loc = opts.location ? opts.location.trim().toLowerCase() : ""

  let path: string
  if (loc && q) path = `/in/${loc}/${q}`
  else if (loc) path = `/in/${loc}`
  else path = `/jobs/${q}`

  const params = new URLSearchParams({ format: "markdown" })
  if (opts.page && opts.page > 1) params.set("page", String(opts.page))
  if (opts.include) params.set("include", opts.include)
  return `${BASE_URL}${path}?${params.toString()}`
}

/** Resolve a detail argument to a listing id, or null. */
export function idFromArg(idOrUrl: string): string | null {
  const trimmed = idOrUrl.trim()
  if (/^https?:\/\//i.test(trimmed)) {
    let host: string
    try {
      host = new URL(trimmed).hostname.toLowerCase()
    } catch {
      return null
    }
    if (host !== "englishjobs.dk" && !host.endsWith(".englishjobs.dk")) return null
    const m = trimmed.match(/\/(?:jobs|clickout|clickout_alt)\/([0-9a-f]{16})/i)
    return m ? m[1].toLowerCase() : null
  }
  return /^[0-9a-f]{16}$/i.test(trimmed) ? trimmed.toLowerCase() : null
}

/** Drop postings older than `days`, keeping any whose date the portal omitted. */
export function withinJobage(results: JobResult[], days: number, today = new Date()): JobResult[] {
  const cutoff = today.getTime() - days * 24 * 60 * 60 * 1000
  return results.filter((r) => {
    if (!r.date) return true
    const t = Date.parse(`${r.date}T00:00:00Z`)
    return Number.isNaN(t) || t >= cutoff
  })
}
