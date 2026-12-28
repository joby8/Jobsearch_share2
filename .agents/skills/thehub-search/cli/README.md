# thehub-cli

Search job listings on [The Hub](https://thehub.io), the Nordic startup and scale-up job
board. Public pages, no authentication, no API key, **zero runtime dependencies** — it
runs with nothing but `bun`.

## Install

```bash
cd .agents/skills/thehub-search/cli && bun install
```

`bun install` only pulls dev types (TypeScript, `@types/bun`) so `bun run typecheck`
works. The CLI itself needs nothing.

## Use

```bash
# Student jobs in Copenhagen, newest first
bun run src/cli.ts search -q "student assistant" -l "Copenhagen, Denmark" --sort new --format table

# Page 2 of engineering roles
bun run src/cli.ts search -q "engineer" -l "Copenhagen, Denmark" --page 2

# One posting in full
bun run src/cli.ts detail 6a8c5a1cd3cc31755eb77a0c --format plain
```

`bun run src/cli.ts --help` lists every flag.

## Two things to know

**The portal publishes no dates.** No posting date on the card, on the detail page, or in
a meta tag. So `date` is always `null`, `--jobage` is accepted but filters nothing, and
the JSON response carries `meta.jobageSupported: false` so a caller can detect it.
`--sort new` is the only recency signal available.

**An unknown location returns zero results, not an error.** Write locations the way The
Hub does: `"Copenhagen, Denmark"`, `"Aarhus, Denmark"`. An empty result set is more often
a misspelled location than an empty market.

## Tests

```bash
bun run test        # parsing + CLI contract (offline) and live smoke tests
bun run typecheck
```

`parsing.test.ts` and `cli-contract.test.ts` run offline against fixtures. `search.test.ts`
hits the live site and needs network access; it asserts on shape rather than on specific
postings, since listings change daily.

## Maintenance

Parsing anchors live in `../url-reference.md`, with the date each was measured. When
results start coming back empty or with null fields, check that file against the live
markup before changing code.
