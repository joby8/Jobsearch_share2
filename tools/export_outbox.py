#!/usr/bin/env python3
"""Copy a compiled CV and cover letter into `outbox/` under send-ready filenames.

The repo names working files after the posting - `cv/main_acme_data_engineer.pdf` -
because that is what keeps dozens of tailored variants apart on disk. That name is not
what a recruiter should receive: it leads with an internal prefix, buries the candidate,
and spells the role in a slug. Renaming by hand before every send is the step that gets
skipped or gets wrong.

So both live at once. The working file stays where the compile loop and the tracker
expect it; this copies it to:

    outbox/<Your_Name>_CV_Acme.pdf
    outbox/<Your_Name>_Cover_Letter_Acme.pdf

The name comes from the "- **Name:**" line in CLAUDE.md, which /setup fills in.

Underscores, no spaces - upload portals mangle spaces, and some ATS reject them outright.

Usage:
    python tools/export_outbox.py <slug> --company "Acme Robotics"
    python tools/export_outbox.py --cv cv/main_x.pdf --cover cover_letters/cover_x.pdf --company X

<slug> is the shared part of both filenames: `acme_data_engineer`
resolves `cv/main_<slug>.pdf` and `cover_letters/cover_<slug>.pdf`.

Exit status is 0 only when every requested document was copied.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import unicodedata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
OUTBOX = REPO_ROOT / "outbox"


sys.path.insert(0, str(Path(__file__).resolve().parent))
from job_key import _LATIN_FOLD_TABLE  # noqa: E402


def candidate_name(path: Path = REPO_ROOT / "CLAUDE.md") -> str:
    """The name from CLAUDE.md, or "Candidate" while /setup has not run yet."""
    try:
        m = re.search(r"(?m)^- \*\*Name:\*\*[ \t]*(.+?)[ \t]*$", path.read_text(encoding="utf-8"))
    except OSError:
        m = None
    return m.group(1) if m and not m.group(1).startswith("[") else "Candidate"


DEFAULT_NAME = candidate_name()


def slugify(text: str) -> str:
    """Underscore-joined ASCII-ish token, safe for any upload portal.

    Letters with a customary two-letter form get it (Müller -> Mueller); every other
    accented Latin letter keeps its base letter (García -> Garcia). A name in another
    script keeps its own letters, because an empty name would be the same for everyone.
    """
    text = unicodedata.normalize("NFC", text or "")
    folded = text
    for src, dst in (
        ("æ", "ae"), ("ø", "oe"), ("å", "aa"),
        ("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"),
        ("Æ", "Ae"), ("Ø", "Oe"), ("Å", "Aa"),
        ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue"),
    ):
        folded = folded.replace(src, dst)
    folded = unicodedata.normalize("NFKD", folded).translate(_LATIN_FOLD_TABLE)
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    ascii_only = re.sub(r"[^A-Za-z0-9]+", "_", folded).strip("_")
    if any(ord(ch) > 127 and ch.isalpha() for ch in folded):
        return re.sub(r"[\W_]+", "_", unicodedata.normalize("NFC", text)).strip("_")
    return ascii_only


def company_from_slug(slug: str) -> str:
    """Last-resort guess when --company is not given.

    A slug is `<company>_<role>` with no separator between the two halves, so a
    two-word company ("acme_robotics") is genuinely ambiguous. Take the first
    token and say so - this is a fallback, not a parser.
    """
    return slug.split("_")[0].replace("-", " ").title()


def shown(path: Path) -> str:
    """Repo-relative for display, absolute when the path lies outside the repo."""
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def export(src: Path, dest: Path, dry_run: bool) -> bool:
    # --cv/--cover arrive as typed, usually relative to the shell's directory.
    # Resolve before comparing with REPO_ROOT, or relative_to() raises after the
    # copy has already happened and the run exits non-zero on a good export.
    src, dest = src.resolve(), dest.resolve()
    if not src.exists():
        print(f"  MISSING  {shown(src)} - compile it first", file=sys.stderr)
        return False
    if dry_run:
        print(f"  would copy  {shown(src)} -> {shown(dest)}")
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    print(f"  {shown(src)} -> {shown(dest)}")
    return True


def main() -> int:
    p = argparse.ArgumentParser(
        description="Copy compiled application PDFs into outbox/ under send-ready names.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("slug", nargs="?", help="shared filename slug, e.g. acme_test_engineer")
    p.add_argument("--company", help="company name as it should appear in the filename (e.g. 'Novo Nordisk')")
    p.add_argument("--cv", type=Path, help="explicit path to the compiled CV PDF (overrides slug)")
    p.add_argument("--cover", type=Path, help="explicit path to the compiled cover letter PDF (overrides slug)")
    p.add_argument("--name", default=DEFAULT_NAME, help=f"candidate name for the filename (default: {DEFAULT_NAME})")
    p.add_argument("--outbox", type=Path, default=OUTBOX, help="destination directory (default: outbox/)")
    p.add_argument("--dry-run", action="store_true", help="print what would be copied, copy nothing")
    args = p.parse_args()

    if not args.slug and not (args.cv or args.cover):
        p.error("give a slug, or --cv/--cover paths")

    cv_src = args.cv if args.cv else (REPO_ROOT / "cv" / f"main_{args.slug}.pdf" if args.slug else None)
    cover_src = args.cover if args.cover else (
        REPO_ROOT / "cover_letters" / f"cover_{args.slug}.pdf" if args.slug else None
    )

    if args.company:
        company = slugify(args.company)
    elif args.slug:
        company = slugify(company_from_slug(args.slug))
        print(f"note: --company not given, guessed '{company}' from the slug's first token", file=sys.stderr)
    else:
        p.error("--company is required when using --cv/--cover without a slug")

    name = slugify(args.name)
    outbox = args.outbox if args.outbox.is_absolute() else REPO_ROOT / args.outbox

    ok = True
    if cv_src:
        ok &= export(Path(cv_src), outbox / f"{name}_CV_{company}.pdf", args.dry_run)
    if cover_src:
        ok &= export(Path(cover_src), outbox / f"{name}_Cover_Letter_{company}.pdf", args.dry_run)

    if not ok:
        print("\nexport incomplete - see MISSING above", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
