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
not fetch, the ones that left the store, the ones it cannot yet tell have left, the ones no longer
titled as sunglasses and the ones whose shape it does not know. A pair whose answer from the store
is unusable is named with the reason, whether or not another answer for it could be stored.

Exit codes: `0` ok, `1` error (network, unexpected answer, database), `3` the store refused the
request.

The database lives at `~/.local/share/meller/meller.db` (override with `MELLER_DB`):

| Table | One row per |
| --- | --- |
| `runs` | sync; any `status` but `complete` means it stopped early or got too little |
| `listings` | sync and pair in the sitemap, fetched or not |
| `products` | pair, with its parsed specs and original description |
| `variants` | size of a pair, with its width, height and temple in mm |
| `observations` | sync and size: price, list price, in stock or not |

## Where the data comes from

- **The product sitemap** says which sunglasses exist: every product titled "Lentes de Sol", and
  every pair listed before, whatever its title says now. A sitemap that titles nothing so is an
  error, and nothing is stored.
- **The store's public catalog API** (`/api/ucp/mcp`, Shopify's Storefront Catalog MCP) gives
  descriptions, prices and stock. It cannot look a pair up by URL, so a new pair is found by
  searching and looked up by its id from then on.

## When a pair is gone

A pair is gone when it leaves the sitemap, not when a sync fails to reach it. A pair with a new
handle and a new title is recognised by its product id, also one read from a rejected answer,
which counts for that sync only and is not saved. A killed sync printed no summary, so nothing is
compared with it. A departure is reported by one sync, and waits while there is a doubt:

- **A suspicious fall**, at least 10 pairs and at least 10% of the previous sync's leaving at once:
  the sync is saved with a warning and marks them as not certain. A sync 3 days or more later that
  still lacks them reports them as gone.
- **A new pair without an id** may be the absent one under another name. The doubt ends when the
  new pair is fetched, or when a complete sync 3 days or more after the departure still cannot.

It can still be wrong. Reported as gone are also: a pair that gets a new handle and a title that is
not sunglasses in the same change; one that changes both handle and title, if it was never stored,
or if the sync that reports it gets no product id for it (no answer, or one without a usable id);
and every pair of a sitemap that stays broken for 3 days. And if two pairs share a title and one
leaves, that departure is never reported.

## When a pair cannot be stored

Each pair is judged alone. An answer is rejected when it has no sizes, a price that is not a whole
number of cents, a `url` or `tags` of the wrong type, or anything else the sync cannot read or
save. Nothing of it is stored, so a pair with no other answer stays missing, its stored data is
left as it was, and the sync goes on.

A sync that still lacks 90% or more of the pairs after the broad searches makes no search model by
model and is `failed` (exit 1), as is one that lacks them at the end. What it fetched is kept. The
90% is a judgement: how much of the catalog the broad searches reach is not known.

A price sent in whole pesos without decimals (`2768` for UYU 2768) cannot be told from one in
cents, and would be stored 100 times too small.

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
