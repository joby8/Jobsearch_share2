#!/usr/bin/env python3
"""Pre-send check for outgoing drafts: CVs, cover letters, emails, follow-ups.

Implements § 5 of docs/outgoing-content-policy.md so the rules are enforced, not
only described. Checks every given file for:

- reference numbers that are not printed in the public job ad (§ 1a). A number
  is allowed only when it appears verbatim in the archived
  documents/applications/<company>_<role>/job_posting.md, URLs stripped (an
  aggregator's listing number in a URL is not the employer's reference);
- internal vocabulary (fit scores, tracker, workspace paths);
- placeholders such as "[your words]" or TODO, which must never reach a sent email;
- your own known traps (§ 3) from outgoing_traps.json, and em-dashes;
- yellow data that should not be volunteered (salary, permit status): warnings;
- phrasing that reads as machine-written (03-writing-style.md, Emails): warnings,
  some only in emails (.md/.txt), where bullets and tool names never belong.

Usage:
    python3 tools/check_outgoing.py <file> [<file> ...] [--posting <job_posting.md>]
    python3 tools/check_outgoing.py - --posting <job_posting.md>   # draft text on stdin

Accepts .tex (comments ignored), .md/.txt (the internal "Pre-send checklist"
paragraph of an outreach email.md is ignored) and .pdf (text layer, as an ATS
reads it). The posting is found from the file name when the file follows the
repo's naming (cover_letters/cover_<slug>.tex, cv/main_<slug>.tex, or any file
inside documents/applications/<slug>/); pass --posting otherwise.

Exit code 0 when no errors (warnings allowed), 1 when there is an error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPLICATIONS = ROOT / "documents" / "applications"

# Reference-number candidates. Group "id" is the token compared against the posting.
ID_PATTERNS = [
    re.compile(r"\b(?P<id>JR[_-]?\d+)\b", re.IGNORECASE),
    re.compile(r"(?<![\w+])(?P<id>\d{6,}(?:[-_]\d+)*)\b"),
    re.compile(
        r"\b(?:req(?:uisition)?|ref(?:erence)?|job|role|position|vacancy)\.?\s*"
        r"(?:id|no|nr|number|#)?\.?\s*[:#]?\s*(?P<id>[A-Z]{0,4}[_-]?\d[\w-]{2,})",
        re.IGNORECASE,
    ),
]
YEAR = re.compile(r"^(19|20)\d\d$")
# Numbers that are no reference numbers: phone numbers, year ranges, amounts of money, "24-hour".
NOT_AN_ID = [
    re.compile(r"\\phone(?:\[[^\]]*\])?\{[^}]*\}"),
    re.compile(r"(?:\+\d|\(\d{2,4}\))[\d\s~().-]{5,}\d"),
    re.compile(r"\b(?:19|20)\d\d\s*(?:-{1,2}|\u2013|/)\s*(?:(?:19|20)\d\d|\d\d)\b"),
    re.compile(r"(?:[$\u20ac\u00a3]\s?\d[\d.,]*|\b\d[\d.,]*\s?(?:[$\u20ac\u00a3]|(?:EUR|USD|GBP|CAD|AUD|NZD|CHF|DKK|SEK|NOK|PLN|INR|JPY)\b))"),
    re.compile(r"\b\d{1,3}-[A-Za-z]+\b"),
]
PROFILE = ROOT / ".claude" / "skills" / "job-application-assistant" / "01-candidate-profile.md"

ERRORS = [
    ("internal", re.compile(r"fit[_ ]?rating|fit score|pitchability|rank(?:ed|ing)? score", re.I),
     "internal score"),
    ("internal", re.compile(r"seen_jobs|job_key|job_search_tracker|Applications\.html|company_research"
                            r"|\bdocuments/", re.I),
     "workspace path or file"),
    ("internal", re.compile(r"\bgaps?:", re.I), "tracker-style gap note"),

    ("style", re.compile(r"—"), "em-dash (03-writing-style.md rule 1)"),
    ("placeholder", re.compile(r"\[(?:your|insert|add|fill|name|company|todo)\b[^\]]*\]|\[[A-Z]\w+: [^\]]+\](?!\()|\bTODO\b|\bXXX\b|\{\{[^}]*\}\}", re.I),
     "placeholder left in the draft: every draft must be sendable as it stands"),
]
WARNINGS = [
    ("yellow", re.compile(r"\bwork permit\b|\bvisa status\b|\bresidence permit\b", re.I),
     "permit status: only when the employer asks (policy § 1, yellow)"),
    ("yellow", re.compile(r"\bsalary\b|\b(?:EUR|USD|GBP|DKK)\b.*\b(per|/)\s*(hour|month|year)", re.I),
     "salary: only when the employer asks and the user confirmed (policy § 1, yellow)"),
    ("style", re.compile(r"^(?!.*Claude Code).*\bAI tools?\b", re.I),
     "name Claude Code instead of 'AI tools' (CLAUDE.md)"),
]
# Phrases that make a reader say "this was written by AI". Phrases that
# recipients complain about in cold emails.
AI_TELLS = [
    (re.compile(r"unsolicited approach|stop reading here", re.I), "meta-sentence about the email itself"),
    (re.compile(r"worth your time", re.I), "stock ask"),
    (re.compile(r"\b\d\d-minute (?:call|meeting|chat)", re.I), "stock ask: '20-minute call'"),
    (re.compile(r"\bclos(?:e|es|ed|ing) (?:that|the) loop|the layer between", re.I), "abstract summary phrase"),
    (re.compile(r"\bI am writing (?:to|because)", re.I), "'I am writing to/because' opener"),
    (re.compile(r"what I could (?:bring|contribute)|three things I could", re.I), "pitch-list announcement"),
    (re.compile(r"\bnot (?:just|only)\b[^.]{1,60}\bbut\b", re.I), "'not just X but Y'"),
]
EMAIL_TELLS = [
    (re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+\S"), "bullet list in an email: write prose"),
    (re.compile(r"Claude Code|\bChatGPT\b|\bGPT-?\d", re.I), "AI tool name in an email invites the 'AI wrote this' reading"),
]
EMAIL_SUFFIXES = {".md", ".txt", ""}
TEX_EMDASH = re.compile(r"(?<!-)---(?!-)")
URL = re.compile(r"https?://\S+|www\.\S+")


# Your own corrections: claims that went wrong in an earlier draft and must not come back.
# A gitignored JSON list, because the wrong/right pairs are facts about you:
#   [{"pattern": "team of ten", "message": "it was four people"}]
TRAPS = ROOT / "outgoing_traps.json"


def load_traps(path: Path | None = None) -> list[tuple[str, re.Pattern, str]]:
    path = path or TRAPS
    if not path.exists():
        return []
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
        return [("trap", re.compile(e["pattern"], re.IGNORECASE), e["message"]) for e in entries]
    except (ValueError, KeyError, TypeError, re.error) as exc:
        raise SystemExit(f"{path.name} is not usable: {exc}")


class Finding:
    def __init__(self, level: str, line: int, category: str, message: str, snippet: str):
        self.level, self.line, self.category = level, line, category
        self.message, self.snippet = message, snippet.strip()

    def render(self, path: str) -> str:
        return f"{path}:{self.line}: {self.level} [{self.category}] {self.message}: \"{self.snippet[:100]}\""


def strip_tex_comment(line: str) -> str:
    return re.sub(r"(?<!\\)%.*", "", line)


def outgoing_lines(path: Path) -> list[tuple[int, str]]:
    """The lines of `path` that a recipient sees, with their line numbers."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        sys.path.insert(0, str(ROOT / "tools"))
        from verify_pdf import extract_text_layer  # noqa: E402

        text, _, _ = extract_text_layer(path)
        return list(enumerate(text.splitlines(), 1))

    raw = sys.stdin.read() if str(path) == "-" else path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    out: list[tuple[int, str]] = []
    skipping = False
    for number, line in enumerate(lines, 1):
        if suffix == ".tex":
            line = strip_tex_comment(line)
        else:
            if line.strip().startswith("**Pre-send checklist"):
                skipping = True
            elif skipping and not line.strip():
                skipping = False
                continue
            if skipping or line.strip() == "---":
                continue
        out.append((number, line))
    return out


def find_posting(path: Path) -> Path | None:
    resolved = path.resolve()
    try:
        rel = resolved.relative_to(APPLICATIONS)
        candidate = APPLICATIONS / rel.parts[0] / "job_posting.md"
        return candidate if candidate.exists() else None
    except ValueError:
        pass
    m = re.match(r"(?:cover|main)_(.+)$", resolved.stem)
    if m:
        candidate = APPLICATIONS / m.group(1) / "job_posting.md"
        if candidate.exists():
            return candidate
    return None


def public_text(posting: Path | None) -> str:
    if posting is None:
        return ""
    return URL.sub(" ", posting.read_text(encoding="utf-8")).lower()


def own_numbers(profile: Path | None = None) -> str:
    """The digits of your own profile (phone, licence number): they may go out."""
    path = profile or PROFILE
    if not path.exists():
        return ""
    return re.sub(r"(?<=\d)[ ~().-]+(?=\d)", "", path.read_text(encoding="utf-8"))


def check(path: Path, posting: Path | None) -> list[Finding]:
    findings: list[Finding] = []
    allowed = public_text(posting)
    own = set(re.findall(r"\d{5,}", own_numbers()))
    errors = ERRORS + load_traps()
    is_tex = path.suffix.lower() == ".tex"
    is_email = str(path) == "-" or path.suffix.lower() in EMAIL_SUFFIXES
    for number, line in outgoing_lines(path):
        visible = URL.sub(" ", line)
        for pattern in NOT_AN_ID:
            visible = pattern.sub(" ", visible)
        seen: set[str] = set()
        for pattern in ID_PATTERNS:
            for m in pattern.finditer(visible):
                token = m.group("id")
                if token in seen or YEAR.match(token):
                    continue
                seen.add(token)
                if any(number.endswith(token) for number in own):
                    continue
                if allowed and token.lower() in allowed:
                    continue
                where = (f"not in the public posting {posting.relative_to(ROOT) if posting.is_relative_to(ROOT) else posting}"
                         if posting else "no archived posting found (pass --posting)")
                findings.append(Finding("ERROR", number, "reference-id",
                                        f"'{token}' looks like a reference number, {where}; policy § 1a", line))
        for category, pattern, message in errors:
            if pattern.search(line):
                findings.append(Finding("ERROR", number, category, message, line))
        if is_tex and TEX_EMDASH.search(line):
            findings.append(Finding("ERROR", number, "style", "LaTeX em-dash '---' (03-writing-style.md rule 1)", line))
        for category, pattern, message in WARNINGS:
            if pattern.search(line):
                findings.append(Finding("WARN", number, category, message, line))
        tells = AI_TELLS + (EMAIL_TELLS if is_email else [])
        for pattern, message in tells:
            if pattern.search(line):
                findings.append(Finding("WARN", number, "ai-tell", message, line))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--posting", type=Path, help="archived job_posting.md to allow its public reference numbers")
    args = parser.parse_args(argv)

    errors = 0
    for path in args.files:
        if str(path) != "-" and not path.exists():
            print(f"{path}: ERROR file not found")
            errors += 1
            continue
        posting = args.posting or find_posting(path)
        findings = check(path, posting)
        for finding in findings:
            print(finding.render(str(path)))
        file_errors = sum(f.level == "ERROR" for f in findings)
        errors += file_errors
        warns = len(findings) - file_errors
        status = "FAIL" if file_errors else "PASS"
        print(f"{status} {path} ({file_errors} errors, {warns} warnings)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
