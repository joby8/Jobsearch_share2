# Template: refined-word

- **Type:** Cover letter
- **Source extension:** .tex
- **Engine/toolchain:** xelatex (required - the template loads font files by path via fontspec)
- **Page limit:** 1 page(s)
- **Fonts:** Lato (body) + Raleway SemiBold (name, headline, signature) - bundled in `fonts/`; identical to the `refined-word` CV template, so CV and letter read as one set
- **Class/packages:** `article` + fontspec, geometry, enumitem, xcolor, hyperref (all standard in TeX Live / MiKTeX). Does **not** use `cover.cls`.

## Compile command

    cd <output dir> && xelatex -interaction=nonstopmode <file>.tex

## Style rules

- **Header matches the CV exactly:** left-aligned name in Raleway SemiBold 23pt, two contact lines in Lato 9.6pt (email, phone, address / nationality, LinkedIn, GitHub), then the same thin grey rule used under the CV's section headings.
- **Context line under the rule:** city and date on the left, company, location and role on the right, in muted grey. The role title may be followed by the reference number **printed in the public ad**, e.g. `Data Scientist (req. 12345)`; never by a number from the portal or recruiter emails (see `docs/outgoing-content-policy.md` § 1a).
- **Four-block structure**, never printed as headings: heading sentence -> motivation (company-specific, must fail the swap test) -> match (largest block, ~4 bullets, each a posting term in bold plus first-person evidence) -> closing (how others describe you, availability, hand the next move to the company).
- **One full page.** Half a page is too little; two pages is a failure. Roughly 400-430 words of body text fits.
- **First person, active voice.** Avoid starting *paragraphs* with "I", but never hide who did the work by writing the bullets in the passive.
- **No em-dashes, no promised follow-up call, no cliches.** Name the company several times.
- **Ragged right, hyphenation disabled**, same reasoning as the CV: justified text drops the inter-word space at a line break in the PDF text layer, which an ATS then reads as one token.
- **Colours:** ink `#1A1A1A` body, muted `#5A5F66` for the context line and bullet markers, rule `#B8BDC4` for the header rule.

## Known pitfalls

- **A bullet whose text starts with `[` must be braced** - `\item {[text]}`. Unbraced, LaTeX reads `[text]` as `\item`'s optional label and renders it off the left page edge, missing from the text layer entirely. The skeleton's bullets start with `\textbf{...}`, which is safe.
- **Font paths are relative to the compile directory.** The skeleton points at `fonts/` inside this template folder. When drafting into `cover_letters/`, point the `\fontspec` `Path` values at `OpenFonts/fonts/lato/` and `OpenFonts/fonts/raleway/`.
- **The old `cover.cls` pitfalls do not apply here.** There is no `\lettercontent{}` macro, so `itemize` can sit inline in the body, and no `\closing{}` emitting forced blank lines - the signature block is plain text with an explicit `\\[18pt]` signing gap. That gap is what previously pushed the signature onto page 2, so keep the closing block as it is rather than reintroducing macros.
- **`tools/verify_layout.py`'s footer-band check** is calibrated for the stock `cover.cls` geometry and may report body text "colliding with the footer" for this template, which prints no footer. The hole, early-page-end and stranded-heading checks remain valid.
