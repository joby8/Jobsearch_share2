#!/usr/bin/env python3
"""Weighted skill-gap scores for /upskill's aggregate mode (Step 3).

The model does the judgment work: deduping tracker rows against ranked
postings, and extracting each job's skill list (recorded gap bullets, or
skills inferred from role/sector/notes). This does the arithmetic, so the
heatmap's numbers are exact and repeatable.

Input: a JSON array, one object per deduped job:

  {"job": "Acme - Lab Assistant",
   "fit_rating": "72",          # tracker value; blank/null/non-numeric allowed
   "rank_score": 55,            # matched ranked entry's score, or null
   "skills": [{"skill": "Kubernetes", "source": "recorded"},
              {"skill": "CI/CD", "source": "inferred"}]}

Rules (from .claude/skills/upskill/SKILL.md Step 3):
  - fit = numeric fit_rating in 0-100, else numeric rank_score in 0-100,
    else the job is skipped and counted. A blank is never read as 0.
  - weight = (100 - fit) / 100
  - a skill counts once per job; names match case-insensitively, ignoring
    surrounding whitespace, and keep their first spelling. Within one job a
    recorded mention wins over an inferred one.
  - skill score = sum of the weights of the jobs that mention it

Usage:
  python3 tools/upskill_score.py --jobs jobs.json

Prints JSON on stdout: skills sorted by score (descending), then name.
Exit 1 on unreadable or malformed input.
"""

import argparse
import json
import sys
from pathlib import Path

SOURCES = ("recorded", "inferred")


def numeric_fit(value):
    """Return value as a float in 0-100, or None when it is not a usable fit."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(str(value).strip())
    except ValueError:
        return None
    return number if 0 <= number <= 100 else None


def score_jobs(jobs: list) -> dict:
    skills: dict[str, dict] = {}
    skipped = []
    for index, job in enumerate(jobs):
        if not isinstance(job, dict):
            raise ValueError(f"job {index} is not an object")
        name = job.get("job") or f"job {index}"
        fit = numeric_fit(job.get("fit_rating"))
        if fit is None:
            fit = numeric_fit(job.get("rank_score"))
        if fit is None:
            skipped.append(name)
            continue
        weight = (100 - fit) / 100

        mentions: dict[str, tuple[str, str]] = {}
        for item in job.get("skills") or []:
            if not isinstance(item, dict) or not str(item.get("skill") or "").strip():
                raise ValueError(f"{name}: each skill needs a non-empty 'skill'")
            source = item.get("source")
            if source not in SOURCES:
                raise ValueError(f"{name}: source must be one of {SOURCES}, got {source!r}")
            label = str(item["skill"]).strip()
            key = label.casefold()
            if key not in mentions or source == "recorded":
                mentions[key] = (mentions.get(key, (label,))[0], source)

        for key, (label, source) in mentions.items():
            row = skills.setdefault(
                key, {"skill": label, "score": 0.0, "jobs": 0, "recorded": 0, "inferred": 0}
            )
            row["score"] += weight
            row["jobs"] += 1
            row[source] += 1

    ranked = sorted(skills.values(), key=lambda r: (-r["score"], r["skill"].casefold()))
    for row in ranked:
        row["score"] = round(row["score"], 2)
    return {"skills": ranked, "skipped_no_fit": len(skipped), "skipped_jobs": skipped}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--jobs", required=True, type=Path, help="JSON array of deduped jobs")
    args = ap.parse_args()
    try:
        jobs = json.loads(args.jobs.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        sys.exit(f"cannot read jobs file {args.jobs}: {exc}")
    if not isinstance(jobs, list):
        sys.exit("jobs file must be a JSON array")
    try:
        result = score_jobs(jobs)
    except ValueError as exc:
        sys.exit(str(exc))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
