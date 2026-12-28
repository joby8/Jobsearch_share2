# englishjobs-cli

Search [English Jobs Denmark](https://englishjobs.dk) — roles in Denmark that do not
require Danish. **Zero runtime dependencies**; it runs with nothing but `bun`.

## Install

```bash
cd .agents/skills/englishjobs-search/cli && bun install
```

`bun install` only pulls dev types so `bun run typecheck` works. The CLI itself needs
nothing.

## Use

```bash
# Student jobs in Copenhagen, last 14 days
bun run src/cli.ts search -q "student assistant" -l kobenhavn --jobage 14 --format table

# Engineering roles in Greater Copenhagen
bun run src/cli.ts search -q engineer -l hovedstaden --format table

# Roles that may also ask for French
bun run src/cli.ts search -q engineer -l kobenhavn --include french

# One listing
bun run src/cli.ts detail d04e5aadc181cc25 --format plain
```

`bun run src/cli.ts --help` lists every flag.

## How it talks to the site

Through the Markdown interface englishjobs.dk documents for automated clients in its own
[`/llms.txt`](https://englishjobs.dk/llms.txt): documented URL shapes plus
`?format=markdown`. Not scraped HTML. When something breaks, read that file first — it is
the site's own contract and it changes before the markup does.

## What it will not do

There is **no job-detail page** on englishjobs.dk. Every route to the employer's own ad
goes through a `/clickout` redirector that `robots.txt` disallows and a bot challenge
blocks: a link fetched seconds after it was issued, with a valid signature, returned
HTTP 403 and "Enable JavaScript and cookies to continue".

So `detail` returns what the portal itself publishes — title, company, location, date,
tags, and the site's own summary — and prints the apply link for **a person** to open in a
browser, where the challenge resolves normally. That link is signed per request and
short-lived, so it is never stored and never fetched from code. The stored `url` is
`https://englishjobs.dk/jobs/<id>`, which is permitted, stable and resolvable.

## Two parsing traps

Both are covered by tests; leave them covered.

1. **A summary can open with `*`.** Matched query terms come back emphasised, so a
   description may start `*assistant*, Operational Excellence …`. A bullet is `*` plus a
   **space**; emphasis is `*` plus a word character. Filtering on a leading asterisk drops
   the description of every matched listing.
2. **The date is found by shape, not position.** Tags are optional, so bullet counts run
   3 to 6. Reading a fixed index puts a tag in the date field whenever a listing has none.

## Tests

```bash
bun run test        # offline fixtures + CLI contract, then live smoke tests
bun run typecheck
```

`parsing.test.ts` and `cli-contract.test.ts` run offline. `search.test.ts` hits the live
site and needs network access.

## Maintenance

Parsing anchors, the full location-id list and every dead end already probed are in
`../url-reference.md`, each with the date it was measured.
