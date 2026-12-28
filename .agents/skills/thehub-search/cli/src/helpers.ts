// Data source: thehub.io public job pages and the JSON endpoints its own front end calls.
// No authentication required.
//
// Search goes through /api/v2/jobsandfeatured, the request the /jobs page makes in the
// browser. The server-rendered /jobs HTML stopped carrying the result list (measured
// 2026-10-12: a query with 28 matches rendered "No search results" plus a handful of
// featured cards), so scraping the listing HTML now returns near-empty results.
// Detail still parses the server-rendered job page, which carries the full text, and adds
// status and dates from /api/jobs/single/<id>. Anchors are documented in
// ../../url-reference.md.

export const BASE_URL = "https://thehub.io"
export const API_URL = `${BASE_URL}/api`

export function writeError(error: string, code: string): void {
  process.stderr.write(JSON.stringify({ error, code }) + "\n")
}

const UA = "Mozilla/5.0 (compatible; thehub-search-cli/1.0)"

/** Fetch HTML with exponential backoff on 429/5xx. Returns "" on a 404. */
export async function htmlFetch(
  url: string,
  accept = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
): Promise<string> {
  const maxRetries = 6
  let delay = 500
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const response = await fetch(url, {
      headers: {
        "User-Agent": UA,
        Accept: accept,
        "Accept-Language": "en;q=0.9,da;q=0.8",
      },
      redirect: "follow",
      // The search endpoint answers in 2-4 s normally but took >15 s under concurrent load
      // (2026-10-12), so the cap is generous.
      signal: AbortSignal.timeout(25000),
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

/** Fetch and parse JSON with the same backoff. Returns null on a 404. */
export async function jsonFetch(url: string): Promise<unknown | null> {
  const text = await htmlFetch(url, "application/json")
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch {
    throw new Error(`Expected JSON from ${url}, got something else`)
  }
}

export interface JobCard {
  id: string
  title: string
  company: string | null
  location: string | null
  /**
   * Posting date (YYYY-MM-DD). Always null in search: the listing endpoint carries no
   * date. `detail` fills it from the job's `publishedAt` when the status endpoint answers.
   */
  date: string | null
  employmentType: string | null
  url: string
}

export interface JobDetail extends JobCard {
  /**
   * The portal's listing status, e.g. "ACTIVE" or "EXPIRED". The job page keeps rendering
   * after a listing expires, with nothing on the page to say so, so this is the only way
   * to tell a live posting from a dead one (2026-10-12: an EXPIRED listing was surfaced
   * by /scrape as a fresh lead). null when the status endpoint could not be read.
   */
  status: string | null
  /** When the listing itself expires (YYYY-MM-DD). Not an application deadline. */
  expiresAt: string | null
  companyUrl: string | null
  description: string | null
  companyAbout: string | null
  /** Always null: the portal states no deadline. */
  deadline: string | null
  /** Always null: the apply button is client-side, no outbound link exists in the HTML. */
  applyUrl: string | null
}

function numericEntity(cp: number): string {
  return cp >= 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : ""
}

export function decodeHtmlEntities(text: string): string {
  return text
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&apos;/g, "'")
    .replace(/&oslash;/g, "ø")
    .replace(/&Oslash;/g, "Ø")
    .replace(/&aelig;/g, "æ")
    .replace(/&AElig;/g, "Æ")
    .replace(/&aring;/g, "å")
    .replace(/&Aring;/g, "Å")
    // Punctuation the portal's own editors paste into titles and body text. A missed
    // one survives as literal "&mdash;" in a CV or a tracker row.
    .replace(/&mdash;/g, "—")
    .replace(/&ndash;/g, "–")
    .replace(/&hellip;/g, "…")
    .replace(/&rsquo;/g, "’")
    .replace(/&lsquo;/g, "‘")
    .replace(/&ldquo;/g, "“")
    .replace(/&rdquo;/g, "”")
    .replace(/&#(\d+);/g, (_, dec) => numericEntity(parseInt(dec, 10)))
    .replace(/&#[xX]([0-9a-fA-F]+);/g, (_, hex) => numericEntity(parseInt(hex, 16)))
    .replace(/&nbsp;/g, " ")
}

export function stripTags(html: string): string {
  return html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim()
}

/**
 * Inner HTML of the <div> carrying `className`, tracking nesting depth so the slice
 * stops at the element's own closing tag.
 *
 * Slicing from the class match instead ran two ways wrong at once: it started inside the
 * opening tag, so the rest of that tag ("style=... >") survived tag-stripping and rode
 * along into the text, and it never stopped, so the job description ran on into the
 * company blurb that follows it.
 */
export function extractDivContent(html: string, className: string): string | null {
  const escaped = className.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
  const openRe = new RegExp(`<div[^>]*class="[^"]*${escaped}[^"]*"[^>]*>`, "i")
  const open = openRe.exec(html)
  if (!open) return null

  let i = open.index + open[0].length
  let depth = 1
  while (depth > 0 && i < html.length) {
    const nextOpen = html.indexOf("<div", i)
    const nextClose = html.indexOf("</div>", i)
    if (nextClose === -1) return null
    if (nextOpen !== -1 && nextOpen < nextClose) {
      depth++
      i = nextOpen + 4
    } else {
      depth--
      i = nextClose + 6
    }
  }
  return html.slice(open.index + open[0].length, i - 6)
}

function clean(html: string): string {
  return decodeHtmlEntities(stripTags(html))
}

export type SortMode = "new" | "relevance"

/** The Hub's job-type ids, from the site's own meta payload (measured 2026-10-12). */
export const POSITION_TYPES: Record<string, string> = {
  "5b8e46b3853f039706b6ea70": "Full-time",
  "5b8e46b3853f039706b6ea71": "Part-time",
  "5b8e46b3853f039706b6ea72": "Student",
  "5b8e46b3853f039706b6ea73": "Internship",
  "5b8e46b3853f039706b6ea74": "Cofounder",
  "5b8e46b3853f039706b6ea75": "Freelance",
  "62e28180d8cca695ee60c98e": "Advisory board",
}

const COUNTRY_CODES: Record<string, string> = {
  denmark: "DK",
  sweden: "SE",
  norway: "NO",
  finland: "FI",
  iceland: "IS",
}

/**
 * The country code the search endpoint needs alongside a location.
 *
 * Without `countryCode` the endpoint only searches listings that carry no country at
 * all, so "student assistant" returned 0 instead of 10. The country is read from the
 * last comma-separated part of "<City>, <Country>"; a bare city falls back to DK, which
 * is also what the site's own front end defaults to.
 */
export function countryCodeFor(location?: string): string {
  if (!location) return "DK"
  const parts = location.split(",").map((s) => s.trim().toLowerCase())
  for (const part of parts.reverse()) {
    if (COUNTRY_CODES[part]) return COUNTRY_CODES[part]
  }
  return "DK"
}

/** Build a search-endpoint URL. Only parameters the portal actually honours are emitted. */
export function buildSearchUrl(opts: {
  query?: string
  location?: string
  page?: number
  sort?: SortMode
}): string {
  const params = new URLSearchParams()
  // `search` is the real keyword parameter; `q` and `query` are silently ignored.
  if (opts.query) params.set("search", opts.query)
  params.set("countryCode", countryCodeFor(opts.location))
  if (opts.location) params.set("location", opts.location)
  if (opts.page && opts.page > 1) params.set("page", String(opts.page))
  if (opts.sort === "new") params.set("sorting", "newJobs")
  return `${API_URL}/v2/jobsandfeatured?${params.toString()}`
}

export interface SearchPage {
  results: JobCard[]
  /** Total matches across all pages, as the portal reports it. */
  total: number | null
  pages: number | null
}

interface ApiJob {
  id?: unknown
  title?: unknown
  location?: { locality?: unknown; address?: unknown } | null
  isRemote?: unknown
  jobPositionTypes?: unknown
  company?: { name?: unknown } | null
}

const str = (v: unknown): string | null =>
  typeof v === "string" && v.trim() ? decodeHtmlEntities(v.trim()) : null

/**
 * Parse the search endpoint's JSON into cards.
 *
 * Only `jobs.docs` is read. `featuredJobs` is the same search's featured subset, and every
 * featured id also appears in `jobs.docs` (checked 2026-10-12), so reading both would
 * duplicate results. One malformed entry is skipped rather than failing the page.
 */
export function parseSearchResponse(body: unknown): SearchPage {
  const jobs = (body as { jobs?: { docs?: unknown; total?: unknown; pages?: unknown } } | null)
    ?.jobs
  const docs = Array.isArray(jobs?.docs) ? (jobs!.docs as ApiJob[]) : []
  const results: JobCard[] = []
  const seen = new Set<string>()

  for (const doc of docs) {
    if (!doc || typeof doc !== "object") continue
    const id = typeof doc.id === "string" && /^[0-9a-f]{24}$/i.test(doc.id) ? doc.id : null
    if (!id || seen.has(id)) continue
    const title = str(doc.title)
    if (!title) continue
    seen.add(id)

    const types = Array.isArray(doc.jobPositionTypes)
      ? doc.jobPositionTypes.map((t) => POSITION_TYPES[String(t)]).filter(Boolean)
      : []

    results.push({
      id,
      title,
      company: str(doc.company?.name),
      // A remote listing can come without a location object at all.
      location: str(doc.location?.locality) ?? (doc.isRemote === true ? "Remote" : null),
      date: null,
      employmentType: types.length ? types.join(", ") : null,
      url: `${BASE_URL}/jobs/${id}`,
    })
  }

  return {
    results,
    total: typeof jobs?.total === "number" ? jobs.total : null,
    pages: typeof jobs?.pages === "number" ? jobs.pages : null,
  }
}

export interface JobMeta {
  status: string | null
  date: string | null
  expiresAt: string | null
}

/** Status and dates from /api/jobs/single/<id>. */
export function parseJobMeta(body: unknown): JobMeta {
  const b = (body ?? {}) as Record<string, unknown>
  const day = (v: unknown): string | null =>
    typeof v === "string" && /^\d{4}-\d{2}-\d{2}/.test(v) ? v.slice(0, 10) : null
  return {
    status: typeof b.status === "string" ? b.status : null,
    date: day(b.publishedAt) ?? day(b.approvedAt),
    expiresAt: day(b.expirationDate),
  }
}

/** Parse one detail page. */
export function parseJobDetail(html: string, id: string): JobDetail {
  const h2 = html.match(/class="view-job-details__title"[^>]*>([\s\S]*?)<\/h2>/i)
  let title = h2 ? clean(h2[1]) : ""

  // og:title is "The Hub | <title> | <company>" and serves as the fallback for both.
  const og = html.match(/<meta[^>]+property="og:title"[^>]+content="([^"]*)"/i)
  const ogParts = og
    ? decodeHtmlEntities(og[1]).split("|").map((s) => s.trim()).filter(Boolean)
    : []
  if (!title && ogParts.length >= 2) title = ogParts[1]

  // The three links directly after the title: company, location, employment type.
  let company: string | null = null
  let companyUrl: string | null = null
  let location: string | null = null
  let employmentType: string | null = null
  const afterTitle = h2 ? html.slice(html.indexOf(h2[0]) + h2[0].length) : html
  const bulletBlock = afterTitle.match(/class="bullet-inline-list[^"]*"[^>]*>([\s\S]*?)<\/div>/i)
  if (bulletBlock) {
    const links = [...bulletBlock[1].matchAll(/<a[^>]+href="([^"]*)"[^>]*>([\s\S]*?)<\/a>/gi)]
    for (const [, href, text] of links) {
      const value = clean(text)
      if (!value) continue
      if (href.startsWith("/startups/")) {
        company = value
        companyUrl = `${BASE_URL}${href}`
      } else if (href.includes("location=")) {
        location = value
      } else if (href.includes("positionTypes=")) {
        employmentType = value
      }
    }
  }
  if (!company && ogParts.length >= 3) company = ogParts[2]

  const bodyText = (cls: string): string | null => {
    const inner = extractDivContent(html, cls)
    if (inner === null) return null
    const withBreaks = inner
      .replace(/<\s*br\s*\/?>/gi, "\n")
      .replace(/<\/(p|li|ul|ol|div|h\d)>/gi, "\n")
    const text = decodeHtmlEntities(withBreaks.replace(/<[^>]+>/g, ""))
      .split("\n")
      .map((line) => line.replace(/\s+/g, " ").trim())
      .filter(Boolean)
      .join("\n")
    return text || null
  }

  return {
    id,
    title: title || "(untitled)",
    company,
    companyUrl,
    location,
    date: null,
    employmentType,
    url: `${BASE_URL}/jobs/${id}`,
    status: null,
    expiresAt: null,
    description: bodyText("view-job-details__body"),
    companyAbout: bodyText("view-job-details__company__text"),
    deadline: null,
    applyUrl: null,
  }
}

/**
 * Resolve a detail argument into a fetch target, or null.
 *
 * A stored URL is untrusted input, so a URL form must be on thehub.io and carry a
 * /jobs/<24-hex> path; the fetch URL is rebuilt from the extracted id rather than used
 * verbatim. A bare id must look like a Hub id - the portal 404s anything else loudly,
 * which is the honest failure.
 */
export function buildDetailUrl(idOrUrl: string): { url: string; id: string } | null {
  const trimmed = idOrUrl.trim()
  if (/^https?:\/\//i.test(trimmed)) {
    let host: string
    try {
      host = new URL(trimmed).hostname.toLowerCase()
    } catch {
      return null
    }
    if (host !== "thehub.io" && !host.endsWith(".thehub.io")) return null
    const m = trimmed.match(/\/jobs\/([0-9a-f]{24})/i)
    if (!m) return null
    return { url: `${BASE_URL}/jobs/${m[1].toLowerCase()}`, id: m[1].toLowerCase() }
  }
  if (/^[0-9a-f]{24}$/i.test(trimmed)) {
    return { url: `${BASE_URL}/jobs/${trimmed.toLowerCase()}`, id: trimmed.toLowerCase() }
  }
  return null
}
