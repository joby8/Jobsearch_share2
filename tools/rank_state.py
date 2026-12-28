#!/usr/bin/env python3
"""State helper for /rank: select candidates and write results back.

/rank reads the whole of seen_jobs.json into the model's context to filter it
by eye (Step 1), then re-emits the whole file to record scores (Step 4). That
cost is paid on every run regardless of how many jobs are actually scored, and
it grows for the life of the workspace, since seen_jobs.json is append-only by
design and most stored entries are `skipped`.

This moves the state-file traffic into code. Three state subcommands, plus
`score`, which touches no state:

  candidates   select the eligible entries for this run and project only the
               fields a scoring agent needs
  sweep        rule 6's expiry pass over entries this run did not re-score -
               a stored-date comparison, no fetch, no agent
  apply        write scoring results back to seen_jobs.json and print the
               ranked/vetoed/expired/unreachable/gave_up rows Step 5's
               report is built from
  skip         mark an ad as decided against, with the reason on record
  unskip       undo a skip (back to `ranked` if it has a score, else `new`)

Selection and projection follow Step 1's existing rules exactly (status
filter, tracker exclusion, focus filter, `--limit`/`--all`); the write-back
follows Step 4's existing rules exactly (the `location` -> `location_verdict`
legacy migration, the deadline null-is-not-a-correction rule, verbatim
strengths/gaps persistence, idempotent skip of already-ranked entries); the
sweep follows rule 6 exactly (defensive date parsing, an absent deadline left
alone, `--all` making a retired entry revivable).

Nothing here fetches a posting or judges a fit. Scoring stays with the model;
this only removes the state file from the conversation.

Both tracks share the state file. An entry carrying `"track": "summer"` (written
only by `/scrape summer`) is scored against the Summer Track Gate; every other
entry belongs to the main track. `candidates --track` keeps the two apart so a
summer internship is never scored against the main track's gates, and `apply`
persists the summer gate's fields and vetoes on its FAIL.

Usage:
  python3 tools/rank_state.py candidates [--all] [--focus TEXT] [--limit N] [--track main|summer]
  python3 tools/rank_state.py sweep [--write] [--exclude KEY,KEY]
  python3 tools/rank_state.py apply --results results.json [--dry-run] [--now ISO-DATETIME]
  python3 tools/rank_state.py score --technical N --experience N --behavioral N --career N
  python3 tools/rank_state.py skip <url|key|listing_id> [...] --reason TEXT [--listing-only]
  python3 tools/rank_state.py unskip <url|key|listing_id> [...] [--listing-only]

Identity comes from tools/ad_identity.py: a posting listed on several portals is
one ad (`ad_id`), so `candidates` never offers a second listing of an ad that is
already applied to or already ranked, and `skip` retires every listing of the
ad unless `--listing-only` says otherwise.

`score` gives /apply's single-posting evaluation the same weighted average and
verdict band that `apply` writes for /rank, so the two can never disagree.

Both subcommands print JSON on stdout. Exit 0 on success, 1 on a usage or
state error, or on `apply` when any result could not be written.
"""

import argparse
import json
import os
import re
import sys
import tempfile
import unicodedata
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ad_identity  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "job_scraper" / "seen_jobs.json"
TRACKER = ROOT / "job_search_tracker.csv"

# 04-job-evaluation.md
WEIGHTS = {"technical": 0.30, "experience": 0.25, "behavioral": 0.15, "career": 0.30}
BANDS = ((75, "Strong Fit"), (60, "Good Fit"), (45, "Moderate Fit"), (30, "Weak Fit"), (0, "Poor Fit"))

DEFAULT_LIMIT = 10
TRACKS = ("main", "summer")
PAY = ("paid", "unpaid", "unknown")
URGENT_DAYS = 7
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# The statuses a /rank scoring agent may return (rank.md Step 2). This module
# owns the set; tests/test_rank_command.py asserts rank.md's JSON contract
# names exactly these, so the spec and the tool cannot drift apart.
AGENT_STATUSES = ("scored", "expired", "unreachable")

# The values the two veto gates may take (rank.md Step 2). Step 5's veto is an
# exact match on "FAIL", so any other spelling would shortlist a deal-breaker.
GATE_VERDICTS = ("PASS", "FAIL", "FLAG")

# A posting that could not be fetched is `unreachable`, not `expired`, and is
# retried on later runs (#534). It gives up to `expired` only after this many
# failed attempts with at least this long between the first and the last, so a
# scheduled run plus a manual one on the same day cannot burn every attempt on
# one outage.
UNREACHABLE_MAX_ATTEMPTS = 3
UNREACHABLE_MIN_SPAN = timedelta(hours=48)
FETCH_ERROR_MAX = 200
RETRY_FIELDS = ("fetch_attempts", "first_unreachable", "last_fetch_error")
TIMESTAMP = "%Y-%m-%dT%H:%M:%SZ"


_LOCKS = []


def _hold_lock(path: Path) -> None:
    """Exclusive lock on <state>.lock until this process exits.

    The dashboard starts several /rank runs at once; each ends in `apply`, a
    read-modify-write of the whole file. Without the lock the second write
    silently drops the first run's scores. Every command is a short process,
    so holding the lock to exit covers load through save.
    """
    try:
        import fcntl
    except ImportError:  # Windows: no parallel dashboard runs there
        return
    fh = open(str(path) + ".lock", "a")
    fcntl.flock(fh, fcntl.LOCK_EX)
    _LOCKS.append(fh)


def load_state(path: Path) -> tuple[dict, dict]:
    """Return (document, seen-map). The map is mutated in place by callers."""
    if path.is_file():
        _hold_lock(path)
    if not path.is_file():
        sys.exit(f"{path} not found - run /scrape first")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        sys.exit(f"{path} is not valid JSON: {exc}")
    seen = doc.get("seen") if isinstance(doc, dict) and "seen" in doc else doc
    if not isinstance(seen, dict):
        sys.exit(f"{path}: expected an object of job entries")
    return doc, seen


def save_state(path: Path, doc: dict) -> None:
    """Atomic replace: a half-written seen_jobs.json loses the scrape history."""
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".seen_jobs.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def parse_timestamp(value) -> datetime | None:
    """A stored UTC timestamp, or None for anything else (absent, malformed, a
    bare date) - the defensive-parse rule again: never compared, never guessed."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.strptime(value.strip(), TIMESTAMP)
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc)


def parse_now(value: str) -> datetime:
    """--now: an ISO 8601 date-time; a naive value is taken as UTC."""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def parse_iso(value) -> date | None:
    """Rule 6's defensive-parse rule: anything that is not YYYY-MM-DD is treated
    exactly like an absent value - never compared, never guessed at."""
    if not isinstance(value, str) or not ISO.match(value.strip()):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def norm(text) -> str:
    """Ignore case and separators without discarding non-Latin identity."""
    text = unicodedata.normalize("NFC", str(text or "").casefold())
    # Combining marks can distinguish names even after NFC (e.g. Indic vowels).
    return "".join(
        char for char in text
        if char.isalnum() or unicodedata.category(char).startswith("M")
    )


def tracker_pairs(path: Path) -> set[tuple[str, str]]:
    """company+role pairs already in the tracker - out of scope for ranking."""
    if not path.is_file():
        return set()
    import csv

    pairs = set()
    try:
        with path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                company, role = norm(row.get("company")), norm(row.get("role"))
                if company:
                    pairs.add((company, role))
    except UnicodeDecodeError:
        # A spreadsheet's plain "CSV" save writes the ANSI code page (cp1252 on
        # most Western installs), so any accented company name stops decoding.
        sys.exit(f"{path} is not UTF-8 text - re-save it as CSV UTF-8")
    return pairs


def entry_location_verdict(entry: dict) -> str | None:
    """location_verdict, falling back to a legacy verdict stored under `location`
    (Step 4: "an entry ranked before this rename may carry a legacy PASS/FAIL/
    FLAG string in `location`")."""
    verdict = entry.get("location_verdict")
    if verdict:
        return verdict
    legacy = entry.get("location")
    return legacy if legacy in ("PASS", "FAIL", "FLAG") else None


def entry_track(entry: dict) -> str:
    """Only /scrape summer writes `track`; an entry without it is a main-track entry."""
    return "summer" if entry.get("track") == "summer" else "main"


def cmd_candidates(args) -> int:
    _, seen = load_state(args.state)
    excluded = tracker_pairs(args.tracker)
    # The tracker's source URL names one listing; ad_identity carries "applied"
    # to the same ad's listings on other portals.
    # Grouped fresh in memory (never written here), so a /scrape run that forgot
    # `ad_identity.py sync` cannot let a second listing of an ad through.
    ads, _ = ad_identity.compute_ad_ids(seen)
    for key, ad in ads.items():
        seen[key]["ad_id"] = ad
    covered = ad_identity.applied_ids(seen, ad_identity.tracker_rows(args.tracker))

    def ad_of(entry):
        return entry.get("ad_id") or entry.get("listing_id") or ad_identity.listing_id(entry.get("url"))

    ranked_ads = {ad_of(e) for e in seen.values() if e.get("status") == "ranked" and ad_of(e)}
    chosen_ads = set()

    selected, skipped_tracker, duplicates = [], 0, 0
    for key, entry in seen.items():
        status = entry.get("status")
        if args.all:
            if status == "skipped":
                continue
        elif status not in ("new", "unreachable"):
            continue
        if entry_track(entry) != args.track:
            continue
        # The dashboard's rank buttons name exact entries.
        if args.key and key not in args.key:
            continue
        if (norm(entry.get("company")), norm(entry.get("title"))) in excluded \
                or ad_identity.is_applied(entry, covered):
            skipped_tracker += 1
            continue
        # One ad, one score: a second listing of an ad that is already ranked,
        # or already selected this run, would only score the same text again.
        ad = ad_of(entry)
        if ad and (ad in chosen_ads or (not args.all and ad in ranked_ads)):
            duplicates += 1
            continue
        if ad:
            chosen_ads.add(ad)
        if args.focus:
            haystack = " ".join(
                [str(entry.get("title") or ""), str(entry.get("company") or "")]
                + [str(b) for b in entry.get("strengths") or []]
                + [str(b) for b in entry.get("gaps") or []]
            ).lower()
            if args.focus.lower() not in haystack:
                continue
        selected.append(
            {
                "key": key,
                "title": entry.get("title"),
                "company": entry.get("company"),
                "url": entry.get("url"),
                "portal": entry.get("portal"),
                "deadline": entry.get("deadline"),
                "posted_date": entry.get("posted_date"),
            }
        )

    eligible = len(selected)
    if args.limit > 0:
        selected = selected[: args.limit]
    print(
        json.dumps(
            {
                "track": args.track,
                "eligible": eligible,
                "selected": selected,
                "deferred": max(0, eligible - len(selected)),
                "excluded_by_tracker": skipped_tracker,
                "duplicate_listings": duplicates,
                "total_entries": len(seen),
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


def cmd_sweep(args) -> int:
    doc, seen = load_state(args.state)
    today = args.today
    # "a_b, c_d" is as natural a comma-separated list as "a_b,c_d"; keys never
    # carry surrounding whitespace, so a space must not un-exclude a key.
    exclude = {k.strip() for k in (args.exclude or "").split(",") if k.strip()}

    expired, closing, unparseable, checked = [], [], [], 0
    for key, entry in seen.items():
        if entry.get("status") != "ranked" or key in exclude:
            continue
        checked += 1
        raw = entry.get("deadline")
        if raw in (None, ""):
            continue
        parsed = parse_iso(raw)
        if parsed is None:
            unparseable.append({"key": key, "portal": entry.get("portal"), "deadline": raw})
            continue
        row = {
            "key": key,
            "title": entry.get("title"),
            "company": entry.get("company"),
            "url": entry.get("url"),
            "deadline": raw,
        }
        if parsed < today:
            expired.append(row)
        elif (parsed - today).days <= URGENT_DAYS:
            closing.append(row)

    if args.write and expired:
        for row in expired:
            seen[row["key"]]["status"] = "expired"
        save_state(args.state, doc)

    print(
        json.dumps(
            {
                "swept": checked,
                "newly_expired": expired,
                "closing_soon": sorted(closing, key=lambda r: r["deadline"]),
                "unparseable_deadlines": unparseable,
                "written": bool(args.write and expired),
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


def overall_score(scores: dict) -> int:
    if not isinstance(scores, dict):
        raise ValueError("scores must be an object")
    total = Fraction(0)
    for dim, weight in WEIGHTS.items():
        value = scores.get(dim)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"missing or non-numeric score '{dim}'")
        if not 0 <= value <= 100:
            raise ValueError(f"score '{dim}' must be finite and between 0 and 100")
        # Scores and documented percentage weights are decimal quantities.
        # Binary float summation can turn 59.5 into 59.49999999999999 and drop
        # an otherwise valid result into the lower verdict band.
        total += Fraction(str(value)) * Fraction(str(weight))
    return int(total + Fraction(1, 2))


def band(score: int) -> str:
    for floor, name in BANDS:
        if score >= floor:
            return name
    return "Poor Fit"


def cmd_score(args) -> int:
    """Overall score and verdict band for one evaluation (/apply Step 1)."""
    scores = {dim: getattr(args, dim) for dim in WEIGHTS}
    for dim, value in scores.items():
        if not 0 <= value <= 100:
            sys.exit(f"score '{dim}' must be 0-100, got {value}")
    score = overall_score(scores)
    print(json.dumps({"score": score, "verdict": band(score)}))
    return 0


def cmd_apply(args) -> int:
    doc, seen = load_state(args.state)
    today = args.today
    now = args.now
    try:
        results = json.loads(Path(args.results).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        sys.exit(f"cannot read results file {args.results}: {exc}")
    if isinstance(results, dict):
        results = results.get("results", [])
    if not isinstance(results, list):
        sys.exit("results file must be a JSON array of scoring objects")

    rows, expired, unreachable, gave_up, errors = [], [], [], [], []
    for result in results:
        if not isinstance(result, dict):
            errors.append({"key": None, "error": "result is not an object"})
            continue
        key = result.get("key")
        entry = seen.get(key) if isinstance(key, str) else None
        if entry is None:
            errors.append({"key": key, "error": "no such key in seen_jobs.json"})
            continue

        # A missing status is a score, as it always was; a misspelt one is an
        # error rather than a fall-through that reports a "missing score".
        status = result.get("status", "scored")
        if status not in AGENT_STATUSES:
            errors.append(
                {"key": key, "error": f"unknown status {status!r}; expected one of {', '.join(AGENT_STATUSES)}"}
            )
            continue

        if status == "unreachable":
            # A stored deadline that has already passed is positive evidence the
            # posting is closed, whatever the fetch did: expire it, as the scored
            # path and rule 6 would, instead of retrying it and later listing it
            # as possibly live.
            deadline = parse_iso(entry.get("deadline"))
            if deadline is not None and deadline < today:
                entry["status"] = "expired"
                for field in (*RETRY_FIELDS, "expired_reason"):
                    entry.pop(field, None)
                expired.append(
                    {"key": key, "title": entry.get("title"), "company": entry.get("company"), "url": entry.get("url")}
                )
                continue

            previous = entry.get("fetch_attempts")
            valid = isinstance(previous, int) and not isinstance(previous, bool)
            attempts = (previous if valid else 0) + 1
            first = parse_timestamp(entry.get("first_unreachable")) or now
            # Plain, bounded text: it is shown in the report, never acted on.
            error = " ".join(str(result.get("fetch_error") or "").split())[:FETCH_ERROR_MAX]
            entry["fetch_attempts"] = attempts
            entry["first_unreachable"] = first.strftime(TIMESTAMP)
            if error:
                entry["last_fetch_error"] = error
            row = {
                "key": key,
                "title": entry.get("title"),
                "company": entry.get("company"),
                "url": entry.get("url"),
                "fetch_attempts": attempts,
                "last_fetch_error": entry.get("last_fetch_error"),
            }
            if attempts >= UNREACHABLE_MAX_ATTEMPTS and now - first >= UNREACHABLE_MIN_SPAN:
                # The retry fields stay on the entry as its history; `--all`
                # can still revive it, like any other expired entry.
                entry["status"] = "expired"
                entry["expired_reason"] = "unreachable"
                gave_up.append(row)
            else:
                entry["status"] = "unreachable"
                unreachable.append(row)
            continue

        if status == "expired":
            entry["status"] = "expired"
            for field in (*RETRY_FIELDS, "expired_reason"):
                entry.pop(field, None)
            expired.append(
                {"key": key, "title": entry.get("title"), "company": entry.get("company"), "url": entry.get("url")}
            )
            continue

        try:
            score = overall_score(result.get("scores") or {})
        except ValueError as exc:
            errors.append({"key": key, "error": str(exc)})
            continue
        bad_gate = next(
            (f for f in ("location_verdict", "language_gate") if result.get(f) and result[f] not in GATE_VERDICTS),
            None,
        )
        if bad_gate:
            errors.append(
                {"key": key, "error": f"unknown {bad_gate} {result[bad_gate]!r}; expected one of {', '.join(GATE_VERDICTS)}"}
            )
            continue

        # A missing deadline from the fresh fetch is not a correction to the
        # stored date. Scored keys are excluded from the later sweep, so apply
        # must retire a passed deadline before updating any ranking metadata.
        parsed = parse_iso(result.get("deadline") or entry.get("deadline"))
        if parsed is not None and parsed < today:
            entry["status"] = "expired"
            for field in (*RETRY_FIELDS, "expired_reason"):
                entry.pop(field, None)  # fetched after all: closed on its deadline
            if result.get("deadline"):
                entry["deadline"] = result["deadline"]
            expired.append(
                {"key": key, "title": entry.get("title"), "company": entry.get("company"), "url": entry.get("url")}
            )
            continue

        legacy = entry_location_verdict(entry)
        if entry.get("location") in ("PASS", "FAIL", "FLAG"):
            entry.pop("location", None)  # legacy verdict, never a place
        for field in (*RETRY_FIELDS, "expired_reason"):
            entry.pop(field, None)  # fetched after all: the retry history is moot
        entry["status"] = "ranked"
        entry["rank_score"] = score
        entry["rank_verdict"] = band(score)
        entry["rank_date"] = today.isoformat()
        entry["location_verdict"] = result.get("location_verdict") or legacy or "PASS"
        entry["language_gate"] = result.get("language_gate") or "PASS"
        if entry["language_gate"] == "PASS":
            entry.pop("language_note", None)
        else:
            entry["language_note"] = result.get("language_note")
        # Absence is not a correction: a fetch that degraded to a listing page
        # returns no deadline, and blanking a stored one would erase a real
        # date and make the entry immortal to rule 6's sweep.
        if result.get("deadline"):
            entry["deadline"] = result["deadline"]
        summer = entry_track(entry) == "summer"
        if summer:
            entry["summer_gate"] = result.get("summer_gate") or "PASS"
            if entry["summer_gate"] == "PASS":
                entry.pop("summer_note", None)
            else:
                entry["summer_note"] = result.get("summer_note")
            entry["pay"] = result.get("pay") if result.get("pay") in PAY else "unknown"
            # Same rule as the deadline: a degraded fetch returning no dates
            # must not erase dates a previous fetch recorded.
            if result.get("dates"):
                entry["dates"] = str(result["dates"])
        # The four dimension scores and the place travel along, so the dashboard
        # can show why a job scored as it did (which dimension, where to commute).
        scores = result.get("scores") or {}
        entry["rank_scores"] = {d: round(float(scores[d])) for d in WEIGHTS if d in scores}
        if isinstance(result.get("place"), str) and result["place"].strip():
            entry["place"] = result["place"].strip()[:120]
        for field in ("strengths", "gaps"):
            value = result.get(field)
            if isinstance(value, list):
                entry[field] = [str(b) for b in value][:3]
        # The scoring agent's posting_guard verdict line ("clean" or the ⚠ line).
        # Additive and optional: an agent on an older prompt returns none, and
        # nothing is written. Stored so a later reader can see why a row carried
        # a marker without re-fetching the posting.
        # Normalised so Step 5's "anything other than clean" rule holds whether
        # the agent returned "clean" or the gate's first line verbatim: any clean
        # verdict (with or without its context parenthetical) stores as "clean";
        # a ⚠ verdict stores without the "posting_guard:" prefix. A rescoring
        # result without a guard drops a stale one - absence means "not run",
        # and last run's verdict would mislabel this run's fetch.
        guard = result.get("guard")
        if isinstance(guard, str) and guard.strip():
            text = guard.strip()
            if text.lower().startswith("posting_guard:"):
                text = text[len("posting_guard:"):].strip()
            entry["guard"] = "clean" if text.lower().startswith("clean") else text[:200]
        else:
            entry.pop("guard", None)

        rows.append(
            {
                "key": key,
                "title": entry.get("title"),
                "company": entry.get("company"),
                "location": entry.get("location"),
                "url": entry.get("url"),
                "score": score,
                "verdict": entry["rank_verdict"],
                "location_verdict": entry["location_verdict"],
                "language_gate": entry["language_gate"],
                "language_note": entry.get("language_note"),
                "deadline": entry.get("deadline"),
                "posted_date": entry.get("posted_date"),
                "urgent": bool(parsed and today <= parsed <= today + timedelta(days=URGENT_DAYS)),
                "strengths": entry.get("strengths", []),
                "gaps": entry.get("gaps", []),
                "guard": entry.get("guard"),
            }
        )
        if summer:
            rows[-1].update(
                {
                    "summer_gate": entry["summer_gate"],
                    "summer_note": entry.get("summer_note"),
                    "pay": entry["pay"],
                    "dates": entry.get("dates"),
                }
            )

    if not args.dry_run:
        save_state(args.state, doc)

    rows.sort(key=lambda r: (r["score"], r["urgent"]), reverse=True)
    veto = lambda r: "FAIL" in (r["location_verdict"], r["language_gate"], r.get("summer_gate"))
    vetoed = [r for r in rows if veto(r)]
    ranked = [r for r in rows if not veto(r)]
    print(
        json.dumps(
            {
                "ranked": ranked,
                "vetoed": vetoed,
                "expired": expired,
                "unreachable": unreachable,
                "gave_up": gave_up,
                "errors": errors,
                "written": not args.dry_run,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 1 if errors else 0


def _targets(seen: dict, refs, listing_only: bool):
    """Entry keys for the references; the whole ad unless listing_only."""
    keys, missing = [], []
    for ref in refs:
        found = ad_identity.resolve(seen, ref)
        if not found:
            missing.append(ref)
        keys += found
    if not listing_only:
        ads = {seen[k].get("ad_id") or seen[k].get("listing_id") or ad_identity.listing_id(seen[k].get("url"))
               for k in keys}
        ads.discard("")
        keys += [k for k, e in seen.items()
                 if (e.get("ad_id") or e.get("listing_id")) in ads]
    return list(dict.fromkeys(keys)), missing


def cmd_skip(args) -> int:
    """Retire an ad on purpose, with the reason on record.

    `skipped` used to be a bare word set by whoever ran /scrape, so nothing
    downstream could tell "too far away" from "duplicate" from "the user decided
    against it". The reason now travels with the status.
    """
    doc, seen = load_state(args.state)
    keys, missing = _targets(seen, args.refs, args.listing_only)
    if missing:
        print(json.dumps({"error": "no entry for", "refs": missing}), file=sys.stderr)
        return 1
    for k in keys:
        seen[k]["status"] = "skipped"
        seen[k]["skip_reason"] = args.reason
        seen[k]["skip_date"] = args.today.isoformat()
    save_state(args.state, doc)
    print(json.dumps({"skipped": keys, "reason": args.reason}, indent=2, ensure_ascii=False))
    return 0


def cmd_unskip(args) -> int:
    doc, seen = load_state(args.state)
    keys, missing = _targets(seen, args.refs, args.listing_only)
    if missing:
        print(json.dumps({"error": "no entry for", "refs": missing}), file=sys.stderr)
        return 1
    restored = {}
    for k in keys:
        if seen[k].get("status") != "skipped":
            continue
        seen[k]["status"] = "ranked" if seen[k].get("rank_score") is not None else "new"
        seen[k].pop("skip_reason", None)
        seen[k].pop("skip_date", None)
        restored[k] = seen[k]["status"]
    save_state(args.state, doc)
    print(json.dumps({"restored": restored}, indent=2, ensure_ascii=False))
    return 0


def cmd_deadlines(args) -> int:
    """Write back what a deadline lookup found (dashboard button "Find deadlines").

    Per result: a found date sets `deadline` (a fresh fetch is the freshest
    source, as in `apply`); `closed` - the posting says it no longer takes
    applications - sets `expired`, which is reversible like the sweep; anything
    else leaves the entry alone. Every checked entry records `deadline_checked`
    and the page it was read from, so the next run skips it for a while.
    """
    doc, seen = load_state(args.state)
    try:
        results = json.loads(Path(args.results).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        sys.exit(f"cannot read results file {args.results}: {exc}")
    out = {"deadline_set": [], "expired": [], "unchanged": [], "errors": []}
    for r in results if isinstance(results, list) else []:
        entry = seen.get(r.get("key"))
        if entry is None:
            out["errors"].append({"key": r.get("key"), "error": "no such key"})
            continue
        entry["deadline_checked"] = args.today.isoformat()
        if isinstance(r.get("source"), str) and r["source"].startswith("http"):
            entry["deadline_source"] = r["source"][:300]
        found = parse_iso(r.get("deadline"))
        if r.get("status") == "closed" or (found and found < args.today):
            entry["status"] = "expired"
            if found:
                entry["deadline"] = found.isoformat()
            out["expired"].append(r["key"])
        elif found:
            entry["deadline"] = found.isoformat()
            out["deadline_set"].append(r["key"])
        else:
            out["unchanged"].append(r["key"])
    if not args.dry_run:
        save_state(args.state, doc)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 1 if out["errors"] else 0


def _force_utf8_output() -> None:
    """Write UTF-8 whatever the host's default encoding is.

    A piped stdout on Windows defaults to the ANSI code page (cp1252 on most
    Western installs), so printing a company, title or file name outside it
    raised UnicodeEncodeError before the workflow saw any output.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)  # absent on a StringIO under test
        if reconfigure:
            reconfigure(encoding="utf-8")


def main() -> int:
    _force_utf8_output()
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--state", type=Path, default=STATE)
    common.add_argument("--today", type=date.fromisoformat, default=date.today())
    common.add_argument(
        "--now", type=parse_now, default=datetime.now(timezone.utc),
        help="date-time for the unreachable retry floor (default: now, UTC)",
    )

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)

    cand = sub.add_parser("candidates", parents=[common], help="select the entries to score")
    cand.add_argument("--tracker", type=Path, default=TRACKER)
    cand.add_argument("--all", action="store_true", help="include every non-skipped status")
    cand.add_argument("--focus", help="substring filter over title, company and stored fit notes")
    cand.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="0 for no cap")
    cand.add_argument("--track", choices=TRACKS, default="main", help="which search track to rank")
    cand.add_argument("--key", action="append", help="only this entry key (repeatable)")
    cand.set_defaults(func=cmd_candidates)

    sweep = sub.add_parser("sweep", parents=[common], help="rule 6's expiry pass, no fetch")
    sweep.add_argument("--write", action="store_true", help="persist the expiries")
    sweep.add_argument("--exclude", help="comma-separated keys re-scored this run")
    sweep.set_defaults(func=cmd_sweep)

    app = sub.add_parser("apply", parents=[common], help="write scoring results back and print the ranking")
    app.add_argument("--results", required=True, help="JSON array from the scoring agents")
    app.add_argument("--dry-run", action="store_true")
    app.set_defaults(func=cmd_apply)

    dl = sub.add_parser("deadlines", parents=[common], help="write back a deadline lookup")
    dl.add_argument("--results", required=True, help="JSON array: key, status open|closed|unknown, deadline, source")
    dl.add_argument("--dry-run", action="store_true")
    dl.set_defaults(func=cmd_deadlines)

    sk = sub.add_parser("skip", parents=[common], help="retire an ad on purpose, reason on record")
    sk.add_argument("refs", nargs="+", help="entry key, posting URL or listing_id")
    sk.add_argument("--reason", required=True, help="why, in a few words (location, language, duplicate, ...)")
    sk.add_argument("--listing-only", action="store_true", help="only this listing, not the whole ad")
    sk.set_defaults(func=cmd_skip)

    usk = sub.add_parser("unskip", parents=[common], help="undo a skip")
    usk.add_argument("refs", nargs="+", help="entry key, posting URL or listing_id")
    usk.add_argument("--listing-only", action="store_true", help="only this listing, not the whole ad")
    usk.set_defaults(func=cmd_unskip)

    score = sub.add_parser("score", help="overall score and verdict for one evaluation, no state")
    for dim in WEIGHTS:
        score.add_argument(f"--{dim}", type=float, required=True)
    score.set_defaults(func=cmd_score)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
