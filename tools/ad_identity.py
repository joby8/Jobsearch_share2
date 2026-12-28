#!/usr/bin/env python3
"""Stable identities for scraped postings: one per listing, one per ad.

Two questions kept getting answered from titles, and titles are descriptions,
not identities:

  * "Is this the listing I already stored?" - `/scrape` compared raw URLs, so
    https://www.linkedin.com/jobs/view/4400000003 and
    https://dk.linkedin.com/jobs/view/data-engineer-...-4400000003 were
    stored as two jobs although LinkedIn says they are one (same id).
  * "Have I already applied to this ad?" - the tracker holds one `source` URL
    per application. An ad listed on Jobbank *and* LinkedIn and applied to
    through Jobbank would stay on the dashboard as an open job through its
    LinkedIn listing.

So every seen_jobs.json entry carries two ids:

  listing_id  The portal's own id for the page, derived from the URL alone
              ("linkedin:4400000003", "jobbank:3100001", "jobindex:h1000001").
              A pure function of the URL, so it is safe to backfill: it is
              computed, never guessed.
  ad_id       Shared by every listing of the same ad. It is the listing_id of
              the earliest-seen listing in the group, so it reads as a real
              posting a human can open.

Listings are grouped automatically only when it is unambiguous:

  1. Same listing_id (the same page under two URL spellings) - always.
  2. Same company (legal suffixes like A/S, ApS, Inc. ignored) and the same
     title (a trailing "(Denmark - Odense)" / "(m/f/d)" ignored), where the title
     has at least two distinctive words, and no portal contributes two
     different listings to the group.

The last condition is the two-requisitions rule from /scrape: one employer can
run the same title as several live requisitions, for two different teams. Two ids on one
portal mean two requisitions, and a third listing elsewhere cannot be assigned
to either, so the whole group stays apart. Generic titles ("Student
Assistant") never group: they say nothing about which role is meant. A false
split costs one extra row on the dashboard; a false merge hides a job.

Everything automatic can be overridden by hand (`link`, `unlink`); a manual
decision is stored as `ad_id_source: "manual"` and the automatic pass never
touches it again.

Usage:
  python3 tools/ad_identity.py id <url>                  # listing_id of one URL
  python3 tools/ad_identity.py sync [--write]            # backfill listing_id, regroup ad_id
  python3 tools/ad_identity.py show <url|key|listing_id> # an entry's group
  python3 tools/ad_identity.py link <ref> <ref> [...]    # same ad, by hand
  python3 tools/ad_identity.py unlink <ref>              # its own ad, by hand
  python3 tools/ad_identity.py applied                   # ad_ids the tracker covers

`sync` without --write only reports. Exit 1 on an unknown reference.
"""

import argparse
import csv
import json
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "job_scraper" / "seen_jobs.json"
TRACKER = ROOT / "job_search_tracker.csv"

# --------------------------------------------------------------------------
# listing_id
# --------------------------------------------------------------------------

# Query parameters that only say where a click came from. Everything else in a
# query string is kept, because some ATS put the requisition id there
# (hr-manager.net: ProjectId).
_TRACKING = re.compile(
    r"^(utm_.*|trk|trkemail|trackingid|refid|lipi|midtoken|midsig|eid|otptoken|"
    r"fromjobs|geoid|ref|source|src|gh_src|lever-origin|lever-source.*|"
    r"originaltojobpostings|origin)$",
    re.I,
)

_PORTALS = [
    # (host suffix, prefix, regex over the path; group 1 is the id)
    ("linkedin.com", "linkedin", re.compile(r"/jobs/view/(?:[^/]*?-)?(\d{8,})(?:/|$)")),
    ("jobbank.dk", "jobbank", re.compile(r"/job/(\d+)(?:/|$)")),
    ("jobindex.dk", "jobindex", re.compile(r"/jobannonce/([a-z]?\d+)(?:/|$)", re.I)),
    ("englishjobs.dk", "englishjobs", re.compile(r"/jobs/([0-9a-f]{12,})(?:/|$)", re.I)),
    ("thehub.io", "thehub", re.compile(r"/jobs/([0-9a-f]{24})(?:/|$)", re.I)),
    ("jobnet.dk", "jobnet", re.compile(r"/Details/([0-9a-f-]{36})(?:/|$)", re.I)),
    ("jobteaser.com", "jobteaser", re.compile(r"/job-offers/([0-9a-f-]{36})", re.I)),
]


def listing_id(url: str) -> str:
    """The portal's own id for the page a URL points at.

    Known portals give "<portal>:<id>". Anything else gives "url:<host><path>"
    with the scheme, a leading "www.", a trailing slash and tracking parameters
    dropped - stable for one page, distinct for any other. Empty for no URL.
    """
    url = (url or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    path = unquote(parts.path or "")
    query = dict(parse_qsl(parts.query, keep_blank_values=False))
    for suffix, prefix, pattern in _PORTALS:
        if host == suffix or host.endswith("." + suffix):
            match = pattern.search(path)
            if match:
                return f"{prefix}:{match.group(1).lower()}"
            if prefix == "linkedin" and query.get("currentJobId", "").isdigit():
                return f"linkedin:{query['currentJobId']}"
            break
    host = host[4:] if host.startswith("www.") else host
    kept = sorted((k, v) for k, v in query.items() if not _TRACKING.match(k))
    tail = ("?" + urlencode(kept)) if kept else ""
    return f"url:{host}{path.rstrip('/')}{tail}"


def portal_of(lid: str) -> str:
    """The namespace of a listing_id: the portal, or the host for plain URLs."""
    if lid.startswith("url:"):
        return lid[4:].split("/", 1)[0]
    return lid.split(":", 1)[0]


# --------------------------------------------------------------------------
# grouping
# --------------------------------------------------------------------------

_LEGAL = {"as", "aps", "a", "s", "inc", "ltd", "llc", "gmbh", "ag", "ab", "oy", "plc",
          "bv", "nv", "sa", "se", "co", "kg", "group", "the", "denmark", "danmark", "dk"}
# A trailing parenthesis that names a place or a gender marker, the parts that
# differ between portals for one ad: "(Denmark - Odense)", "(Canada - Toronto)", "(m/f/d)".
_COUNTRY = ("denmark|danmark|danemark|sweden|sverige|norway|norge|finland|iceland|germany|deutschland|austria|"
            "\u00f6sterreich|switzerland|schweiz|suisse|netherlands|nederland|belgium|belgique|luxembourg|france|"
            "spain|espa\u00f1a|portugal|italy|italia|ireland|united kingdom|uk|england|scotland|wales|poland|polska|"
            "czech republic|czechia|slovakia|hungary|romania|bulgaria|greece|croatia|slovenia|estonia|latvia|"
            "lithuania|canada|united states|usa|us|mexico|brazil|australia|new zealand|india|singapore|japan")
_TRAILING_QUALIFIER = re.compile(
    r"\s*\((?:[^()]*\b(?:denmark|danmark|danemark)\b[^()]*|(?:" + _COUNTRY + r")(?:\s*[-,\u2013]\s*[^()]+)?|[mwfd]\s*/\s*[mwfd]\s*/\s*[mwfdx])\)\s*$",
    re.I,
)
_STOP = {"a", "an", "and", "at", "for", "in", "of", "on", "the", "to", "with", "across",
         "og", "til", "i", "af", "und", "im", "der", "die", "das", "w", "m", "d"}
# Words nearly every student job carries. They say nothing about which role.
GENERIC = {"student", "students", "studentermedhjaelper", "studentermedhjaelpere",
           "studentermedarbejder", "assistant", "intern", "internship", "praktikant",
           "trainee", "werkstudent", "working", "worker", "junior", "senior", "job",
           "position", "role", "part", "time", "parttime", "fulltime", "full", "hour",
           "hours", "engineer", "engineering", "studiejob", "copenhagen", "kobenhavn"}


def _ascii(text: str) -> str:
    lowered = str(text or "").lower().replace("æ", "ae").replace("ø", "oe").replace("å", "aa")
    folded = unicodedata.normalize("NFKD", lowered)
    return folded.encode("ascii", "ignore").decode("ascii")


def company_norm(company: str) -> str:
    text = _ascii(str(company or "").replace("A/S", " ").replace("a/s", " "))
    words = [w for w in re.findall(r"[a-z0-9]+", text) if w not in _LEGAL]
    return " ".join(words)


def title_norm(title: str) -> str:
    text = str(title or "")
    while True:
        stripped = _TRAILING_QUALIFIER.sub("", text)
        if stripped == text:
            break
        text = stripped
    return " ".join(re.findall(r"[a-z0-9]+", _ascii(text)))


def distinctive_words(title: str) -> set:
    words = set()
    for word in title_norm(title).split():
        if word in _STOP:
            continue
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        if word not in GENERIC:
            words.add(word)
    return words


def _canonical(keys, seen):
    """The group's ad_id: listing_id of the earliest-seen listing, ties by id."""
    def order(k):
        e = seen[k]
        return (e.get("first_seen") or "9999", e.get("listing_id") or "")
    return seen[min(keys, key=order)]["listing_id"]


def compute_ad_ids(seen: dict) -> tuple[dict, list]:
    """Automatic ad_id for every entry not grouped by hand.

    Returns ({key: ad_id}, ambiguous) where `ambiguous` lists the company+title
    groups left apart because one portal holds two different listings.
    """
    lids = {k: (e.get("listing_id") or listing_id(e.get("url"))) for k, e in seen.items()}
    for k, lid in lids.items():
        seen[k]["listing_id"] = lid

    # Union-find over entry keys.
    parent = {k: k for k in seen}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    manual = {k for k, e in seen.items() if e.get("ad_id_source") == "manual"}
    auto = [k for k in seen if k not in manual]

    # Rule 1: one page under two URL spellings.
    by_lid = {}
    for k in auto:
        if lids[k]:
            by_lid.setdefault(lids[k], []).append(k)
    for keys in by_lid.values():
        for other in keys[1:]:
            union(keys[0], other)

    # Rule 2: one ad on several portals, only when unambiguous.
    by_name = {}
    for k in auto:
        e = seen[k]
        c, t = company_norm(e.get("company")), title_norm(e.get("title"))
        if c and t and len(distinctive_words(e.get("title"))) >= 2:
            by_name.setdefault((c, t), []).append(k)
    ambiguous = []
    for (c, t), keys in by_name.items():
        distinct = {lids[k] for k in keys if lids[k]}
        if len(distinct) < 2:
            continue
        portals = [portal_of(l) for l in distinct]
        if len(portals) != len(set(portals)):
            ambiguous.append({"company": c, "title": t, "listings": sorted(distinct)})
            continue
        for other in keys[1:]:
            union(keys[0], other)

    groups = {}
    for k in auto:
        groups.setdefault(find(k), []).append(k)
    result = {}
    for keys in groups.values():
        ad = _canonical(keys, seen) if any(lids[k] for k in keys) else ""
        for k in keys:
            result[k] = ad or lids[k]
    for k in manual:
        result[k] = seen[k].get("ad_id") or lids[k]
    return result, ambiguous


# --------------------------------------------------------------------------
# tracker
# --------------------------------------------------------------------------

def tracker_rows(path: Path = TRACKER) -> list:
    if not Path(path).is_file():
        return []
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def applied_ids(seen: dict, rows: list) -> set:
    """Every listing_id and ad_id an application in the tracker covers.

    A row's `source` URL names one listing. Its listing_id is covered, and so is
    the ad_id of whichever stored entry that listing belongs to - which is what
    carries "applied" across to the other portals' listings of the same ad.
    """
    by_lid = {}
    for entry in seen.values():
        lid = entry.get("listing_id") or listing_id(entry.get("url"))
        if lid:
            by_lid.setdefault(lid, set()).add(entry.get("ad_id") or lid)
    covered = set()
    for row in rows:
        # The row's `ref` names its ad directly (tools/tracker_ref.py). It is what
        # links an application to a posting whose `source` URL is a careers page
        # or a portal listing that was never stored.
        # A ref stored before a regrouping can be a plain listing_id now; mapping
        # it through by_lid, like `source`, still covers every listing of its ad.
        ref = (row.get("ref") or "").strip()
        if ref and not ref.startswith("outreach:"):
            covered.add(ref)
            covered |= by_lid.get(ref, set())
        lid = listing_id(row.get("source"))
        if not lid:
            continue
        covered.add(lid)
        covered |= by_lid.get(lid, set())
    return covered


def is_applied(entry: dict, covered: set) -> bool:
    lid = entry.get("listing_id") or listing_id(entry.get("url"))
    return bool(covered) and (lid in covered or (entry.get("ad_id") or lid) in covered)


# --------------------------------------------------------------------------
# state I/O
# --------------------------------------------------------------------------

def load(path: Path):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    seen = doc.get("seen", doc)
    return doc, seen


def save(path: Path, doc: dict) -> None:
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".seen_jobs.", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def resolve(seen: dict, ref: str) -> list:
    """Entry keys a reference names: a key, a URL, or a listing_id."""
    if ref in seen:
        return [ref]
    lid = ref if re.match(r"^[a-z]+:", ref) and "://" not in ref else listing_id(ref)
    return [k for k, e in seen.items()
            if (e.get("listing_id") or listing_id(e.get("url"))) == lid]


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_id(args) -> int:
    print(listing_id(args.url))
    return 0


def cmd_sync(args) -> int:
    doc, seen = load(args.state)
    before = {k: (e.get("listing_id"), e.get("ad_id")) for k, e in seen.items()}
    ads, ambiguous = compute_ad_ids(seen)
    changed = 0
    for k, ad in ads.items():
        if seen[k].get("ad_id") != ad:
            seen[k]["ad_id"] = ad
        if before[k] != (seen[k].get("listing_id"), seen[k].get("ad_id")):
            changed += 1
    groups = {}
    for k, e in seen.items():
        groups.setdefault(e["ad_id"], []).append(k)
    multi = {ad: ks for ad, ks in groups.items() if len(ks) > 1}
    if args.write and changed:
        save(args.state, doc)
    print(json.dumps({
        "entries": len(seen),
        "changed": changed,
        "written": bool(args.write and changed),
        "ads_with_several_listings": len(multi),
        "listings_in_those_ads": sum(len(v) for v in multi.values()),
        "ambiguous_left_apart": ambiguous if args.verbose else len(ambiguous),
    }, indent=2, ensure_ascii=False))
    return 0


def cmd_show(args) -> int:
    _, seen = load(args.state)
    keys = resolve(seen, args.ref)
    if not keys:
        print(f"no entry for {args.ref}", file=sys.stderr)
        return 1
    ads = {seen[k].get("ad_id") or seen[k].get("listing_id") or listing_id(seen[k].get("url"))
           for k in keys}
    out = []
    for k, e in seen.items():
        if (e.get("ad_id") or e.get("listing_id")) in ads:
            out.append({"key": k, "listing_id": e.get("listing_id"), "ad_id": e.get("ad_id"),
                        "ad_id_source": e.get("ad_id_source", "auto"), "status": e.get("status"),
                        "title": e.get("title"), "company": e.get("company"), "url": e.get("url")})
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


def cmd_link(args) -> int:
    doc, seen = load(args.state)
    keys = []
    for ref in args.refs:
        found = resolve(seen, ref)
        if not found:
            print(f"no entry for {ref}", file=sys.stderr)
            return 1
        keys += found
    for k in keys:
        seen[k].setdefault("listing_id", listing_id(seen[k].get("url")))
    ad = _canonical(keys, seen)
    for k in keys:
        seen[k]["ad_id"] = ad
        seen[k]["ad_id_source"] = "manual"
    save(args.state, doc)
    print(json.dumps({"ad_id": ad, "linked": keys}, indent=2, ensure_ascii=False))
    return 0


def cmd_unlink(args) -> int:
    doc, seen = load(args.state)
    keys = resolve(seen, args.ref)
    if not keys:
        print(f"no entry for {args.ref}", file=sys.stderr)
        return 1
    for k in keys:
        lid = seen[k].get("listing_id") or listing_id(seen[k].get("url"))
        seen[k]["listing_id"] = lid
        seen[k]["ad_id"] = lid
        seen[k]["ad_id_source"] = "manual"
    save(args.state, doc)
    print(json.dumps({"unlinked": keys}, indent=2, ensure_ascii=False))
    return 0


def cmd_applied(args) -> int:
    _, seen = load(args.state)
    covered = applied_ids(seen, tracker_rows(args.tracker))
    hits = sorted(k for k, e in seen.items() if is_applied(e, covered))
    print(json.dumps({"covered_ids": sorted(covered), "entries_covered": hits},
                     indent=2, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--state", type=Path, default=STATE)
    ap.add_argument("--tracker", type=Path, default=TRACKER)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("id"); p.add_argument("url"); p.set_defaults(fn=cmd_id)
    p = sub.add_parser("sync"); p.add_argument("--write", action="store_true")
    p.add_argument("--verbose", action="store_true"); p.set_defaults(fn=cmd_sync)
    p = sub.add_parser("show"); p.add_argument("ref"); p.set_defaults(fn=cmd_show)
    p = sub.add_parser("link"); p.add_argument("refs", nargs="+"); p.set_defaults(fn=cmd_link)
    p = sub.add_parser("unlink"); p.add_argument("ref"); p.set_defaults(fn=cmd_unlink)
    p = sub.add_parser("applied"); p.set_defaults(fn=cmd_applied)
    args = ap.parse_args()
    if args.cmd == "link" and len(args.refs) < 2:
        ap.error("link needs at least two references")
    return args.fn(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileNotFoundError as exc:
        sys.exit("%s not found - run /scrape first" % exc.filename)
