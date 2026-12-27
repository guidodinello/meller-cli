# meller-cli

Personal CLI to browse Meller Uruguay's sunglasses by size, shape and colour. It reads the
store's public catalog API, without login, and never buys anything.

Unofficial: not affiliated with Meller.

Status: `meller sync` works. Searching, a photo sheet and a list of changes come next.

## Use

```bash
uv sync
uv run meller sync   # download every pair of sunglasses, about 2 minutes
```

`sync` prints how many pairs the store lists, how many it stored, and by name the ones it could
not fetch, the ones that left the store and the ones whose shape it does not know.

Exit codes: `0` ok, `1` error (network, unexpected answer, database), `3` the store refused the
request.

The database lives at `~/.local/share/meller/meller.db` (override with `MELLER_DB`):

| Table | One row per |
| --- | --- |
| `runs` | sync; any `status` but `complete` means it stopped early |
| `listings` | sync and pair in the sitemap, fetched or not |
| `products` | pair, with its parsed specs and original description |
| `variants` | size of a pair, with its width, height and temple in mm |
| `observations` | sync and size: price, list price, in stock or not |

## Where the data comes from

- **The product sitemap** says which sunglasses exist. A pair is gone when it leaves the sitemap,
  not when a sync fails to reach it.
- **The store's public catalog API** (`/api/ucp/mcp`, Shopify's Storefront Catalog MCP) gives
  descriptions, prices and stock. It cannot look a pair up by URL, so a new pair is found by
  searching and looked up by its id from then on.

## Limits

- **Run it by hand, and not twice in a row.** Requests go one at a time, a second apart. On
  2026-12-27 a first sync took 59 requests, and a second one right after it was refused (HTTP 429)
  at its 24th. How long the store takes to accept requests again is not known.
- **A refusal ends the sync** (HTTP 403, 429 or 430). What was fetched is kept, and the next sync
  starts with the pairs left behind.
- **Every sync reads the whole catalog**, about 50 requests: the sitemap does not tell what changed.
- **Requests are not signed** with Web Bot Auth, which the store asks automated clients to use and
  Shopify rewards with higher limits. They do say they are automated. `MELLER_AGENT_PROFILE`
  replaces the example agent profile that they carry.
- **Specs are read from free text.** Shapes come from a closed list, and anything else is unknown.
  When the prose and the spec list disagree, the spec list is the `shape` and the other one stays in
  `prose_shapes`. The colour in a pair's name can differ from the one in its text, so both are kept.
- **Not stated is not "no"**: `polarized` is empty when the text does not say.

## Develop

```bash
uv sync
uv run meller --version
uv run pytest
uv run ruff check .
```
