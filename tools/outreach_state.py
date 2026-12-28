#!/usr/bin/env python3
"""Skip companies on the outreach list (outreach/companies.json) or bring them back.

  python3 tools/outreach_state.py skip <slug> [--reason "..."]
  python3 tools/outreach_state.py unskip <slug>

Skipping sets the verdict to "rejected" and keeps the old one in "verdict_before"; bringing
back restores it. This way /outreach does not decide again about a company you have already
ruled out (dedupe rule 1 in the skill), and the reason is on record.
"""

import argparse
import datetime as dt
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE = os.path.join(ROOT, "outreach", "companies.json")


def load(path=STATE):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def save(doc, path=STATE):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def skip(slug, reason, path=STATE, today=None):
    doc = load(path)
    c = doc["companies"].get(slug)
    if c is None:
        raise KeyError(slug)
    if c.get("verdict") != "rejected":
        c["verdict_before"] = c.get("verdict")
        c["reason_before"] = c.get("reason")
    c["verdict"] = "rejected"
    c["reason"] = reason
    c["skip_date"] = (today or dt.date.today()).isoformat()
    save(doc, path)
    return c


def unskip(slug, path=STATE):
    doc = load(path)
    c = doc["companies"].get(slug)
    if c is None:
        raise KeyError(slug)
    if c.get("verdict") == "rejected":
        c["verdict"] = c.pop("verdict_before", None) or "shortlisted"
        if "reason_before" in c:
            c["reason"] = c.pop("reason_before")
        c.pop("skip_date", None)
    save(doc, path)
    return c


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("action", choices=("skip", "unskip"))
    ap.add_argument("slug")
    ap.add_argument("--reason", default="skipped by hand")
    ap.add_argument("--state", default=STATE)
    args = ap.parse_args()
    try:
        c = skip(args.slug, args.reason, args.state) if args.action == "skip" else unskip(args.slug, args.state)
    except KeyError:
        print("No company %s in outreach/companies.json" % args.slug, file=sys.stderr)
        return 1
    print(json.dumps({"slug": args.slug, "verdict": c["verdict"], "reason": c.get("reason")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileNotFoundError as exc:
        sys.exit("%s not found - run /outreach first" % exc.filename)
