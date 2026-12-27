# meller-cli

Personal CLI to browse Meller Uruguay's sunglasses by size, shape and colour. It reads the
store's public catalog API, without login, and never buys anything.

Unofficial: not affiliated with Meller.

Status: skeleton. `meller sync` is the first command to come.

## Develop

```bash
uv sync
uv run meller --version
uv run pytest
uv run ruff check .
```
