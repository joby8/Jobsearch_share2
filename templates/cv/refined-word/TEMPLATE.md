# Template: refined-word

- **Type:** CV
- **Source extension:** .tex
- **Engine/toolchain:** xelatex (required - the template loads font files by path via fontspec)
- **Page limit:** 2 page(s)
- **Fonts:** Lato (body) + Raleway SemiBold (name, section headings, job titles) - bundled in `fonts/`; the same families the repo's `cover.cls` cover letter uses, so CV and letter read as one set
- **Class/packages:** `article` + fontspec, geometry, titlesec, enumitem, graphicx, xcolor, array, hyperref (all standard in TeX Live / MiKTeX)

## Compile command

    cd <output dir> && xelatex -interaction=nonstopmode <file>.tex

Run it twice only if the layout shifts; this template needs no label references, so one pass is normally enough.

## Style rules

- **Layout:** narrow left column holds only dates and location (grey, 8.8pt); the wide right column holds the entry title, employer and bullets. Keeps ATS reading order intact, unlike a sidebar.
- **Section headings:** all caps, letterspaced Raleway SemiBold, thin grey rule underneath. Section order: Profile -> Education -> Work Experience -> Computer Skills -> Soft Skills -> Languages -> Spare Time -> References. Education stays before Work Experience while the candidate is a student.
- **Profile:** 3-5 lines, first person, rewritten per application, densest keyword block in the document. No weekly hours or availability (that is cover-letter material); the closing sentence names the company and why it is the place to do this work.
- **Exchange / Erasmus semester:** its own Education entry, with international teamwork, the programming language taught there, and any non-core courses.
- **Volunteer work:** belongs in Spare Time as the first bullet, not in Work Experience.
- **Soft Skills:** own section after Computer Skills, 4 bullets, bold label plus the place each was demonstrated.
- **Entries:** `\entry{dates \\ city, country}{\role{Title}{Employer} ...}`. Dates as `MM/YYYY - MM/YYYY` with a single hyphen. Never `--`: the date column's font has no TeX ligatures, so `--` prints as two literal hyphens.
- **Ragged right, hyphenation disabled** (`\hyphenpenalty=10000`). This is deliberate: justified text drops the inter-word space at a line break in the PDF text layer, so an ATS reads "andPython" as one token, and hyphenation splits keywords across lines.
- **Colours:** ink `#1A1A1A` body, muted `#5A5F66` for dates and separators, rule `#B8BDC4` for heading rules. No accent colour; the design carries through typography and spacing.
- **Photo:** optional. Drop `photo.jpg` next to the `.tex`; the header reflows to full width when it is absent.
- **References:** name the referees by default (name, title, institution, email, phone), then a certificates line. The "available on request" boilerplate is the fallback for when space runs out.
- **Never** put date of birth, age, gender or marital status on the CV. Nationality is omitted too: it invites bias and says nothing about the work. If an ad raises work eligibility, answer it in the cover letter.

## Known pitfalls

- **`\MakeUppercase` uppercases colour names.** The `\section` format uppercases its whole argument, so `\color{rule}` arrives as `\color{RULE}` and xcolor errors with "Undefined color". The template defines `RULE` and `MUTED` as uppercase aliases; keep them if you edit the heading format.
- **`\role`'s separator needs non-breaking spacing.** A line break at the `|` collapses the surrounding space in the text layer ("Data Engineer| Acme"). The macro uses `~` before and `\nobreak\hspace{0.32em}` after; do not replace them with plain spaces.
- **Entries are unbreakable.** Each `\entry` is a pair of minipages, so an entry that does not fit jumps whole to the next page and leaves a hole behind. The compile still succeeds and the page count can still look right. Shorten the entry *after* the hole rather than stretching the page.
- **Font paths are relative to the compile directory.** The skeleton points at `fonts/` inside this template folder. When drafting into `cv/`, either copy `fonts/` next to the output or repoint the two `\fontspec` `Path` values at `../cover_letters/OpenFonts/fonts/lato/` and `../cover_letters/OpenFonts/fonts/raleway/`.
- **`photo.jpg` is gitignored** (`*.jpg`), so a CV built with a photo compiles locally but not on a fresh clone until the photo is restored.
- **`tools/verify_layout.py` can report a phantom "body text inside the bottom margin band"** for this template. Its 90pt footer band is calibrated for the stock moderncv and `cover.cls` geometry, while this template sets a 1.3cm bottom margin and prints no footer. Seen on the registration test compile; the real 2-page CV built from this template passed clean. Treat that single finding as advisory here and trust the visual read, but do not ignore the other checks (holes over 100pt, a non-final page ending early, a stranded heading) - those remain valid.
