#!/usr/bin/env python3
"""State writer for /scrape: store a run's finds and mark digest mails processed.

/scrape used to persist its results by hand-editing seen_jobs.json (1.8 MB, too
big to Read and Edit comfortably) or by writing a one-off script such as
job_scraper/_add_<date>.py and running it. A headless run (dashboard button,
weekly launchd routine) may run neither: `python3 job_scraper/_add_*.py` is not
on its allow list, so finds were reported but never stored
and showed up as new again on the next run. This is the one sanctioned
write path, allowed in both headless entry points as
`Bash(python3 tools/scrape_state.py:*)`.

  candidates   filter this run's search hits against the history BEFORE any
               detail fetch (read-only)
  history      count prior entries of one portal, for the health check (read-only)
  add          store this run's entries (JSON array file) in seen_jobs.json
  gmail-mark   add message ids to job_scraper/gmail_state.json

`candidates` and `history` exist so the agent never loads seen_jobs.json into
its context and never spends a detail request on a posting already stored
(upstream #710). `candidates` drops only what the fork's dedup rule allows to be
dropped silently: a listing_id already stored, or repeated within this run.
Company plus title is not an identity (one title, two requisitions), so an exact
company+title match in the tracker is only flagged (`tracker_match`) for the
agent to judge against the archive, never dropped here.

`add` applies Step 2 and Step 4 of the skill in code: the key comes from
tools/job_key.py (the `--distinct` form only when the plain key is taken by a
different URL), an entry whose listing_id is already stored is skipped (so a
re-run is idempotent and nothing is overwritten), `first_seen` and `listing_id`
are filled here, and `ad_id` is regrouped like `ad_identity.py sync --write`.
It shares rank_state.py's lock and atomic save, so it cannot drop scores a
parallel /rank writes.

Usage:
  python3 tools/scrape_state.py candidates --results logs/agent/scrape-hits-2026-11-02.json
  python3 tools/scrape_state.py history --portal jobindex-search --domain jobindex.dk
  python3 tools/scrape_state.py add --entries logs/agent/scrape-2026-11-02.json [--dry-run]
  python3 tools/scrape_state.py gmail-mark <message_id> [<message_id> ...]

Entry fields (JSON objects): title, company, url, fit (high|medium|low) are
required; status (new|skipped|expired, default new), posted_date, deadline
(YYYY-MM-DD or null), portal, source, skip_reason (required when skipped), track
("summer" only), kind ("summer_school" only: a course, kept visible in the
dashboard at any score), the summer extras location, dates, pay, cost (free text, own cost estimate), visa_note, and
needs_login (true) with a note are optional. `needs_login` marks a fitting
posting whose only link sits behind a login (a university career portal): it is
stored for the user to open by hand instead of dropped, and requires a `note` saying
what to check. Unknown fields are dropped with a warning.

Prints JSON. Exit 0 on success, 1 when any entry was rejected (the valid ones
are still written).
"""

import argparse
import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ad_identity  # noqa: E402
import job_key  # noqa: E402
import rank_state  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "job_scraper" / "seen_jobs.json"
GMAIL_STATE = ROOT / "job_scraper" / "gmail_state.json"

REQUIRED = ("title", "company", "url", "fit")
OPTIONAL = ("status", "posted_date", "deadline", "portal", "source", "skip_reason", "track", "kind",
            "location", "dates", "pay", "cost", "visa_note", "needs_login", "note")
FITS = ("high", "medium", "low")
STATUSES = ("new", "skipped", "expired")
# Field order of the stored entry, as in the Step 4 schema.
ORDER = ("title", "company", "url", "first_seen", "posted_date", "deadline", "fit", "status",
         "portal", "source", "listing_id", "skip_reason", "needs_login", "note", "track", "kind", "location", "dates", "pay", "cost",
         "visa_note")


def _iso_or_none(value):
    if value is None:
        return True
    return isinstance(value, str) and rank_state.ISO.match(value) is not None


def check(raw) -> tuple[dict | None, str | None, list]:
    """(clean entry without first_seen/listing_id, error, dropped field names)."""
    if not isinstance(raw, dict):
        return None, "not an object", []
    missing = [f for f in REQUIRED if not (isinstance(raw.get(f), str) and raw[f].strip())]
    if missing:
        return None, "missing " + ", ".join(missing), []
    if not raw["url"].startswith(("http://", "https://")):
        return None, "url is not http(s)", []
    entry = {f: raw[f].strip() for f in REQUIRED}
    entry["fit"] = entry["fit"].lower()
    if entry["fit"] not in FITS:
        return None, "fit must be high, medium or low", []
    entry["status"] = (raw.get("status") or "new").lower()
    if entry["status"] not in STATUSES:
        return None, "status must be new, skipped or expired", []
    for f in ("posted_date", "deadline"):
        if not _iso_or_none(raw.get(f)):
            return None, f + " must be YYYY-MM-DD or null", []
        entry[f] = raw.get(f)
    if entry["status"] == "skipped" and not (raw.get("skip_reason") or "").strip():
        return None, "skipped needs a skip_reason", []
    if raw.get("needs_login") not in (None, False, True):
        return None, "needs_login must be true or false", []
    if raw.get("needs_login") and not (isinstance(raw.get("note"), str) and raw["note"].strip()):
        return None, "needs_login needs a note (what the user must check by hand)", []
    if raw.get("note") is not None and not isinstance(raw.get("note"), str):
        return None, "note must be a string", []
    if raw.get("track") not in (None, "summer"):
        return None, "track is only ever \"summer\"", []
    if raw.get("kind") not in (None, "summer_school"):
        return None, "kind is only ever \"summer_school\"", []
    for f in OPTIONAL:
        if f not in entry and raw.get(f) not in (None, "", False):
            entry[f] = raw[f]
    if entry["status"] != "skipped":
        entry.pop("skip_reason", None)
    if "note" in entry:
        entry["note"] = entry["note"].strip()
    dropped = sorted(set(raw) - set(REQUIRED) - set(OPTIONAL) - {"first_seen", "listing_id", "ad_id", "key"})
    return entry, None, dropped


def cmd_add(args) -> int:
    try:
        raw = json.loads(Path(args.entries).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        sys.exit(f"cannot read entries file {args.entries}: {exc}")
    if isinstance(raw, dict) and isinstance(raw.get("entries"), list):
        raw = raw["entries"]
    if not isinstance(raw, list):
        sys.exit("entries file must hold a JSON array of entries")
    doc, seen = rank_state.load_state(args.state) if args.state.is_file() else ({"seen": {}}, None)
    if seen is None:
        rank_state._hold_lock(args.state)
        seen = doc["seen"]
    stored = {e.get("listing_id") or ad_identity.listing_id(e.get("url")) for e in seen.values()}
    out = {"added": [], "already_seen": [], "errors": [], "dropped_fields": []}
    for i, item in enumerate(raw):
        entry, error, dropped = check(item)
        if error:
            out["errors"].append({"index": i, "url": (item or {}).get("url") if isinstance(item, dict) else None,
                                  "error": error})
            continue
        if dropped:
            out["dropped_fields"].append({"url": entry["url"], "fields": dropped})
        lid = ad_identity.listing_id(entry["url"])
        if lid in stored:
            out["already_seen"].append({"url": entry["url"], "listing_id": lid})
            continue
        key = job_key.make_key(entry["company"], entry["title"], entry["url"])
        if key in seen:
            key = job_key.make_key(entry["company"], entry["title"], entry["url"], distinct=True)
        if key in seen:
            out["errors"].append({"index": i, "url": entry["url"], "error": "key %s already taken" % key})
            continue
        entry.update(first_seen=args.today.isoformat(), listing_id=lid)
        seen[key] = {f: entry[f] for f in ORDER if f in entry}
        stored.add(lid)
        out["added"].append({"key": key, "listing_id": lid, "status": entry["status"], "fit": entry["fit"]})
    if out["added"]:
        ads, _ = ad_identity.compute_ad_ids(seen)
        for k, ad in ads.items():
            seen[k]["ad_id"] = ad
        if not args.dry_run:
            args.state.parent.mkdir(parents=True, exist_ok=True)
            rank_state.save_state(args.state, doc)
    out["written"] = bool(out["added"]) and not args.dry_run
    out["entries"] = len(seen)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 1 if out["errors"] else 0


def _read_state(path: Path) -> dict:
    """seen map of the state file, or {} when there is none yet (read-only)."""
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        sys.exit(f"cannot read {path}: {exc}")
    seen = doc.get("seen", {}) if isinstance(doc, dict) else None
    if not isinstance(seen, dict):
        sys.exit(f"{path}: expected an object of job entries under \"seen\"")
    return seen


def cmd_candidates(args) -> int:
    """Which search hits still need a detail fetch. Never writes anything."""
    try:
        raw = json.loads(Path(args.results).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        sys.exit(f"cannot read results file {args.results}: {exc}")
    if isinstance(raw, dict) and isinstance(raw.get("results"), list):
        raw = raw["results"]
    if not isinstance(raw, list):
        sys.exit("results file must hold a JSON array of search hits")
    seen = _read_state(args.state)
    stored = {}
    for key, e in seen.items():
        if isinstance(e, dict):
            lid = e.get("listing_id") or ad_identity.listing_id(e.get("url"))
            if lid:
                stored.setdefault(lid, key)
    tracker = rank_state.tracker_pairs(args.tracker)
    out = {"selected": [], "already_seen": [], "repeated_in_batch": 0, "tracker_matches": 0, "invalid": []}
    batch = set()
    for i, hit in enumerate(raw):
        if not isinstance(hit, dict):
            out["invalid"].append({"index": i, "error": "not an object"})
            continue
        missing = [f for f in ("title", "company", "url") if not (isinstance(hit.get(f), str) and hit[f].strip())]
        if missing:
            out["invalid"].append({"index": i, "url": hit.get("url"), "error": "missing " + ", ".join(missing)})
            continue
        url = hit["url"].strip()
        if not url.startswith(("http://", "https://")):
            out["invalid"].append({"index": i, "url": url, "error": "url is not http(s)"})
            continue
        lid = ad_identity.listing_id(url)
        if lid in stored:
            out["already_seen"].append({"url": url, "listing_id": lid, "key": stored[lid],
                                        "status": seen[stored[lid]].get("status")})
            continue
        if lid in batch:
            out["repeated_in_batch"] += 1
            continue
        batch.add(lid)
        hit = dict(hit, listing_id=lid)
        if (rank_state.norm(hit["company"]), rank_state.norm(hit["title"])) in tracker:
            hit["tracker_match"] = True
            out["tracker_matches"] += 1
        out["selected"].append(hit)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


def cmd_history(args) -> int:
    """Prior entries of one portal: by `portal`, or by URL host for entries
    written before that field existed. Never writes anything."""
    from urllib.parse import urlsplit

    domain = args.domain.lower().strip(".")
    count = 0
    for e in _read_state(args.state).values():
        if not isinstance(e, dict):
            continue
        if e.get("portal") == args.portal:
            count += 1
        elif not e.get("portal"):
            try:
                host = (urlsplit(e.get("url") if isinstance(e.get("url"), str) else "").hostname or "").lower()
            except ValueError:
                continue
            if host == domain or host.endswith("." + domain):
                count += 1
    print(json.dumps({"portal": args.portal, "prior_entries": count}))
    return 0


def cmd_gmail_mark(args) -> int:
    path = args.gmail_state
    path.parent.mkdir(parents=True, exist_ok=True)
    rank_state._hold_lock(path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except json.JSONDecodeError as exc:
        sys.exit(f"{path} is not valid JSON: {exc}")
    ids = doc.setdefault("processed_message_ids", [])
    if not isinstance(ids, list):
        sys.exit(f"{path}: processed_message_ids is not a list")
    have = set(ids)
    new = [m for m in dict.fromkeys(a.strip() for a in args.ids) if m and m not in have]
    ids.extend(new)
    if new:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".gmail_state.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2, ensure_ascii=False)
                fh.write("\n")
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    print(json.dumps({"marked": len(new), "already": len(args.ids) - len(new), "total": len(ids)}))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    cand = sub.add_parser("candidates", help="filter search hits against the history before detail fetches")
    cand.add_argument("--results", required=True, help="JSON array of search hits")
    cand.add_argument("--state", type=Path, default=STATE)
    cand.add_argument("--tracker", type=Path, default=rank_state.TRACKER)
    cand.set_defaults(func=cmd_candidates)
    hist = sub.add_parser("history", help="count one portal's prior entries (health check)")
    hist.add_argument("--portal", required=True, help="portal skill name, e.g. jobindex-search")
    hist.add_argument("--domain", required=True, help="the portal's host, e.g. jobindex.dk")
    hist.add_argument("--state", type=Path, default=STATE)
    hist.set_defaults(func=cmd_history)
    add = sub.add_parser("add", help="store this run's entries in seen_jobs.json")
    add.add_argument("--entries", required=True, help="JSON array of entries (see module doc)")
    add.add_argument("--state", type=Path, default=STATE)
    add.add_argument("--today", type=date.fromisoformat, default=date.today())
    add.add_argument("--dry-run", action="store_true")
    add.set_defaults(func=cmd_add)
    gm = sub.add_parser("gmail-mark", help="mark digest mails processed in gmail_state.json")
    gm.add_argument("ids", nargs="+", help="Gmail message ids")
    gm.add_argument("--gmail-state", type=Path, default=GMAIL_STATE)
    gm.set_defaults(func=cmd_gmail_mark)
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
