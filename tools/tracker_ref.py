#!/usr/bin/env python3
"""The tracker's `ref` column: which posting or outreach company a row belongs to.

Three files describe one application and none of them pointed at the others:
`job_search_tracker.csv` (the application), `job_scraper/seen_jobs.json` (the
posting that was found and scored) and `outreach/companies.json` (the company
researched for a speculative email). Every reader re-guessed the link - by URL
where the row had the posting's URL, otherwise by company and title. Many
rows had no `source` URL that a stored posting shared, and outreach names
drift from tracker names ("National Kitchen Board - Bread Group / Team-B" vs
"NKB Bread Group (Team-B)"), so the guesses missed or needed warnings.

`ref` stores the link once:

  <portal>:<id>      the posting's `ad_id` in seen_jobs.json ("jobbank:3100001").
                     The ad, not one listing: every portal's copy of the same ad
                     shares it (see ad_identity.py).
  outreach:<slug>    the key of the company in outreach/companies.json.
  (empty)            no stored posting or company - a pasted posting, an old row.

Empty is a valid value, never a placeholder to fill by guessing. The column is
the last one in the header, appended like `deadline` and `track` before it, so
rows written before it exist read as empty.

Usage:
  python3 tools/tracker_ref.py id <url>              # ref for a posting URL, if stored
  python3 tools/tracker_ref.py propose [--json]      # what each row's ref should be
  python3 tools/tracker_ref.py fill [--write]        # set every certain proposal
  python3 tools/tracker_ref.py set <row> <ref>       # set one row by hand (row = 1-based data row)
  python3 tools/tracker_ref.py check                 # refs that point at nothing

`fill` without --write only reports. Uncertain proposals are never written by
`fill`; confirm each with `set`. Exit 1 on a bad reference.
"""

import argparse
import csv
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ad_identity  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TRACKER = ROOT / "job_search_tracker.csv"
SEEN = ROOT / "job_scraper" / "seen_jobs.json"
OUTREACH = ROOT / "outreach" / "companies.json"
COLUMN = "ref"
REF_RE = re.compile(r"^(outreach:[a-z0-9][a-z0-9-]*|[a-z0-9.-]+:\S+)$")

# Words too common in company names to tie a tracker row to an outreach entry:
# "University History" and "University Music" share "university" and are different teams.
WEAK = {"uni", "university", "universitet", "institute", "dept", "department",
        "section", "copenhagen", "kobenhavn", "danish", "denmark", "danmark", "group", "lab",
        "labs", "technologies", "technology", "solutions", "systems", "engineering", "of",
        "and", "for", "the", "a", "s"}


# --------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------

class Changed(Exception):
    """The tracker changed between reading and writing."""


def read_tracker(path=TRACKER):
    """(header, rows) with every row padded to the header's length."""
    with open(path, encoding="utf-8", newline="") as fh:
        table = list(csv.reader(io.StringIO(fh.read(), newline="")))
    if not table:
        return [], []
    head = table[0]
    return head, [r + [""] * (len(head) - len(r)) for r in table[1:]]


def load_seen(path=SEEN):
    try:
        return ad_identity.load(Path(path))[1]
    except (OSError, ValueError):
        return {}


def load_outreach(path=OUTREACH):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8")).get("companies", {})
    except (OSError, ValueError, AttributeError):
        return {}
    return data if isinstance(data, dict) else {}


def ensure_column(head):
    """Append `ref` to a header that lacks it. Returns True when it changed."""
    if COLUMN in head:
        return False
    head.append(COLUMN)
    return True


def line_ending(path):
    """The file's own line ending. The tracker is CRLF; rewriting it as LF would
    change every line for a one-column edit."""
    try:
        with open(path, "rb") as fh:
            return "\r\n" if b"\r\n" in fh.read(4096) else "\n"
    except OSError:
        return "\n"


def snapshot(path):
    try:
        return Path(path).read_bytes()
    except OSError:
        return None


def write_tracker(path, head, rows, expect=None):
    """Write atomically. Rows keep their order, every other field and the line ending.

    Dashboard runs edit the tracker in parallel, one row at a time (agent_job.py,
    PARALLEL_NOTE). A whole-file write would silently drop such an edit, so with
    `expect` (the bytes this command read) the write is refused when the file
    changed in between - read again and repeat.
    """
    path = Path(path)
    if expect is not None and snapshot(path) != expect:
        raise Changed("%s changed while this command ran - run it again" % path.name)
    out = io.StringIO()
    csv.writer(out, lineterminator=line_ending(path)).writerows([head] + rows)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tracker.", suffix=".csv")
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
        fh.write(out.getvalue())
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# resolving and proposing
# --------------------------------------------------------------------------

def ad_of(entry):
    return entry.get("ad_id") or entry.get("listing_id") or ad_identity.listing_id(entry.get("url"))


def by_ad(seen):
    """{ad_id or listing_id: [keys]} - a ref may name either."""
    out = {}
    for k, e in seen.items():
        for ident in {ad_of(e), e.get("listing_id") or ad_identity.listing_id(e.get("url"))}:
            if ident:
                out.setdefault(ident, []).append(k)
    return out


def resolve(ref, seen, outreach, index=None):
    """("outreach", slug) or ("seen", [keys]), or None when the ref names nothing."""
    ref = (ref or "").strip()
    if not ref:
        return None
    if ref.startswith("outreach:"):
        slug = ref.split(":", 1)[1]
        return ("outreach", slug) if slug in outreach else None
    keys = (index if index is not None else by_ad(seen)).get(ref)
    return ("seen", keys) if keys else None


def ref_for_url(url, seen, index=None):
    """The ad a posting URL belongs to, if a stored listing has that URL's id."""
    lid = ad_identity.listing_id(url)
    if not lid:
        return ""
    ads = {ad_of(seen[k]) for k in (index if index is not None else by_ad(seen)).get(lid, [])}
    return ads.pop() if len(ads) == 1 else ""


def name_words(name):
    return set(ad_identity.company_norm(name).split())


def outreach_candidates(company, outreach):
    """([certain slug] or [], [uncertain slugs]) for a speculative row's company."""
    mine = name_words(company)
    if not mine:
        return [], []
    sure, maybe = [], []
    for slug, c in outreach.items():
        theirs = name_words(c.get("name")) | set(slug.split("-"))
        small, big = sorted((mine, name_words(c.get("name"))), key=len)
        if small and (small == big or (small <= big and small - WEAK)):
            sure.append(slug)
            continue
        shared = (mine & theirs) - WEAK
        if len(shared) >= 2 or (shared and (len(mine - WEAK) == 1)):
            maybe.append(slug)
    if len(sure) == 1:
        return sure, []
    return [], sure + maybe


def posting_candidates(company, role, seen):
    """Stored postings at the same company whose title shares a distinctive word."""
    mine = ad_identity.company_norm(company)
    words = ad_identity.distinctive_words(role)
    if not mine:
        return []
    scored = {}
    for k, e in seen.items():
        theirs = ad_identity.company_norm(e.get("company"))
        if not theirs or not (theirs.startswith(mine[:8]) or mine.startswith(theirs[:8])):
            continue
        overlap = len(words & ad_identity.distinctive_words(e.get("title")))
        if overlap:
            ad = ad_of(e)
            if overlap > scored.get(ad, (0, ""))[0]:
                scored[ad] = (overlap, "%s - %s" % (e.get("company"), e.get("title")))
    best = sorted(scored.items(), key=lambda kv: -kv[1][0])[:3]
    return [{"ref": ad, "label": label} for ad, (_, label) in best]


def propose(head, rows, seen, outreach):
    """One entry per data row: what its ref is or should be, and how sure that is.

    kind: "set" (already has one), "certain" (fill writes it), "uncertain"
    (needs a human), "none" (stays empty).
    """
    col = {name: i for i, name in enumerate(head)}
    index = by_ad(seen)
    out = []
    for n, row in enumerate(rows, 1):
        get = lambda name: row[col[name]] if name in col and col[name] < len(row) else ""
        item = {"row": n, "company": get("company"), "role": get("role"), "status": get("status"),
                "ref": get(COLUMN), "kind": "none", "proposal": "", "candidates": [], "why": ""}
        if item["ref"]:
            item["kind"] = "set"
            item["why"] = "resolves" if resolve(item["ref"], seen, outreach, index) else "points at nothing"
        elif get("channel") == "speculative":
            sure, maybe = outreach_candidates(get("company"), outreach)
            if sure:
                item.update(kind="certain", proposal="outreach:" + sure[0], why="outreach name matches")
            elif maybe:
                item.update(kind="uncertain", why="outreach name only similar",
                            candidates=[{"ref": "outreach:" + s, "label": outreach[s].get("name")} for s in maybe])
            else:
                item["why"] = "no outreach entry"
        else:
            ref = ref_for_url(get("source"), seen, index)
            if ref:
                item.update(kind="certain", proposal=ref, why="source URL is a stored listing")
            else:
                cands = posting_candidates(get("company"), get("role"), seen)
                if cands:
                    item.update(kind="uncertain", candidates=cands,
                                why="same company, similar title - source URL not stored")
                else:
                    item["why"] = "no stored posting" if get("source") else "no source URL"
        out.append(item)
    return out


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_id(args):
    ref = ref_for_url(args.url, load_seen(args.seen))
    if ref:
        print(ref)
    return 0


def cmd_propose(args):
    head, rows = read_tracker(args.tracker)
    items = propose(head, rows, load_seen(args.seen), load_outreach(args.outreach))
    if args.json:
        print(json.dumps(items, indent=2, ensure_ascii=False))
        return 0
    counts = {}
    for it in items:
        counts[it["kind"]] = counts.get(it["kind"], 0) + 1
        if it["kind"] == "uncertain":
            print("%3d  %s / %s  (%s)" % (it["row"], it["company"], it["role"], it["why"]))
            for c in it["candidates"]:
                print("       ? %-40s %s" % (c["ref"], c["label"]))
    print(json.dumps(counts))
    return 0


def cmd_fill(args):
    before = snapshot(args.tracker)
    head, rows = read_tracker(args.tracker)
    items = propose(head, rows, load_seen(args.seen), load_outreach(args.outreach))
    certain = [it for it in items if it["kind"] == "certain"]
    added = ensure_column(head)
    if added:
        rows = [r + [""] for r in rows]
    for it in certain:
        rows[it["row"] - 1][head.index(COLUMN)] = it["proposal"]
    if args.write and (certain or added):
        write_tracker(args.tracker, head, rows, expect=before)
    print(json.dumps({"header_column_added": added, "filled": len(certain),
                      "uncertain": sum(1 for it in items if it["kind"] == "uncertain"),
                      "written": bool(args.write and (certain or added))}))
    return 0


def canonical(ref, seen, outreach, index=None):
    """The ref as it should be stored: an outreach ref as is, a posting ref as the
    current ad_id of its listing. "" when it names nothing or several ads."""
    hit = resolve(ref, seen, outreach, index)
    if not hit:
        return ""
    if hit[0] == "outreach":
        return ref
    ads = {ad_of(seen[k]) for k in hit[1]}
    return ads.pop() if len(ads) == 1 else ""


def cmd_set(args):
    before = snapshot(args.tracker)
    head, rows = read_tracker(args.tracker)
    if not 1 <= args.row <= len(rows):
        print("no data row %d" % args.row, file=sys.stderr)
        return 1
    ref = args.ref.strip()
    if ref:
        # A listing id of one portal's copy is stored as the ad it belongs to.
        ref = canonical(ref, load_seen(args.seen), load_outreach(args.outreach)) if REF_RE.match(ref) else ""
        if not ref:
            print("%s names no stored posting or outreach company" % args.ref, file=sys.stderr)
            return 1
    if ensure_column(head):
        rows = [r + [""] for r in rows]
    rows[args.row - 1][head.index(COLUMN)] = ref
    write_tracker(args.tracker, head, rows, expect=before)
    print(json.dumps({"row": args.row, "company": rows[args.row - 1][head.index("company")], COLUMN: ref},
                     ensure_ascii=False))
    return 0


def cmd_check(args):
    head, rows = read_tracker(args.tracker)
    seen, outreach = load_seen(args.seen), load_outreach(args.outreach)
    index = by_ad(seen)
    bad, stale, used = [], [], {}
    if COLUMN in head:
        i, c = head.index(COLUMN), head.index("company")
        for n, r in enumerate(rows, 1):
            if not r[i]:
                continue
            used.setdefault(r[i], []).append(n)
            if not resolve(r[i], seen, outreach, index):
                bad.append({"row": n, "company": r[c], COLUMN: r[i]})
            elif canonical(r[i], seen, outreach, index) != r[i]:
                # Still resolves, but the ad was regrouped since: `set` it again.
                stale.append({"row": n, "company": r[c], COLUMN: r[i],
                              "now": canonical(r[i], seen, outreach, index)})
    # Two rows on one ref is allowed (a re-application next to a closed row,
    # /apply Step 6b.2), so it is reported, not an error.
    shared = {ref: ns for ref, ns in used.items() if len(ns) > 1}
    print(json.dumps({"dangling": bad, "not_canonical": stale, "shared": shared}, indent=2, ensure_ascii=False))
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tracker", type=Path, default=TRACKER)
    ap.add_argument("--seen", type=Path, default=SEEN)
    ap.add_argument("--outreach", type=Path, default=OUTREACH)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("id"); p.add_argument("url"); p.set_defaults(fn=cmd_id)
    p = sub.add_parser("propose"); p.add_argument("--json", action="store_true"); p.set_defaults(fn=cmd_propose)
    p = sub.add_parser("fill"); p.add_argument("--write", action="store_true"); p.set_defaults(fn=cmd_fill)
    p = sub.add_parser("set"); p.add_argument("row", type=int); p.add_argument("ref"); p.set_defaults(fn=cmd_set)
    p = sub.add_parser("check"); p.set_defaults(fn=cmd_check)
    args = ap.parse_args()
    try:
        return args.fn(args)
    except Changed as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileNotFoundError as exc:
        sys.exit("%s not found - record a first application with /apply or /outcome" % exc.filename)
