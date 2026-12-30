"""SQLite store: what each sync saw in the sitemap, and what it fetched.

`listings` says what existed at each sync, `observations` what each size cost and whether it was
in stock. They are separate because a sync can list a pair without reaching it.
"""

import json
import os
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from .catalog import Product
from .presence import Listed, Run
from .sitemap import Listing
from .specs import PARSER_VERSION, Specs, parse_specs

DB_PATH_ENV = "MELLER_DB"
DEFAULT_DB_PATH = Path.home() / ".local" / "share" / "meller" / "meller.db"


class RunStatus(StrEnum):
    RUNNING = "running"  # also what a killed sync leaves behind
    COMPLETE = "complete"  # every pair was asked for; the store may still not know some
    BLOCKED = "blocked"  # the store refused
    FAILED = "failed"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT NOT NULL,        -- anything but 'complete' is an incomplete sync
    stop_reason TEXT
);
CREATE TABLE IF NOT EXISTS listings (
    run_id INTEGER NOT NULL REFERENCES runs(run_id),
    handle TEXT NOT NULL,
    title TEXT NOT NULL,
    product_id TEXT,             -- NULL: in the sitemap, but this run did not fetch it
    PRIMARY KEY (run_id, handle)
);
CREATE TABLE IF NOT EXISTS products (
    id TEXT PRIMARY KEY,
    handle TEXT NOT NULL,        -- can lie about the pair; show the title to people
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    image_url TEXT,
    tags TEXT NOT NULL,          -- JSON array
    collections TEXT NOT NULL,   -- JSON array of handles
    description TEXT NOT NULL,   -- as the store wrote it, so the parser can improve offline
    parser_version INTEGER NOT NULL,
    model TEXT NOT NULL,
    name_colour TEXT NOT NULL,   -- colour words of the title; can disagree with lens_colour
    shape TEXT,                  -- NULL: unknown
    shape_text TEXT,             -- the spec list's own words
    prose_shapes TEXT NOT NULL,  -- JSON array; can disagree with shape
    polarized INTEGER,           -- 1 yes, 0 no, NULL not stated
    lens_category INTEGER,
    lens_colour TEXT,
    frame_colour TEXT,
    first_fetched TEXT NOT NULL,
    last_fetched TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS variants (
    id TEXT PRIMARY KEY,
    product_id TEXT NOT NULL REFERENCES products(id),
    label TEXT,                  -- size, e.g. 'S'; NULL when the pair has only one
    sku TEXT,
    width_mm INTEGER,
    height_mm INTEGER,
    temple_mm INTEGER
);
CREATE INDEX IF NOT EXISTS variants_by_product ON variants(product_id);
CREATE TABLE IF NOT EXISTS observations (
    run_id INTEGER NOT NULL REFERENCES runs(run_id),
    variant_id TEXT NOT NULL REFERENCES variants(id),
    price REAL NOT NULL,
    list_price REAL,             -- above price: a sale is on
    currency TEXT NOT NULL,
    available INTEGER NOT NULL,
    PRIMARY KEY (run_id, variant_id)
);
"""


def db_path() -> Path:
    return Path(os.environ.get(DB_PATH_ENV) or DEFAULT_DB_PATH)


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(_SCHEMA)
    _reparse_outdated(connection)
    return connection


def start_run(connection: sqlite3.Connection, listings: Iterable[Listing]) -> int:
    with connection:
        run_id = connection.execute(
            "INSERT INTO runs (started_at, status) VALUES (?, ?)", (_now(), RunStatus.RUNNING)
        ).lastrowid
        connection.executemany(
            "INSERT INTO listings (run_id, handle, title) VALUES (?, ?, ?)",
            [(run_id, listing.handle, listing.title) for listing in listings],
        )
    if run_id is None:
        raise RuntimeError("sqlite did not return a run id")
    return run_id


def end_run(
    connection: sqlite3.Connection, run_id: int, status: RunStatus, reason: str | None = None
) -> None:
    with connection:
        connection.execute(
            "UPDATE runs SET ended_at = ?, status = ?, stop_reason = ? WHERE run_id = ?",
            (_now(), status, reason, run_id),
        )


def store_products(
    connection: sqlite3.Connection, run_id: int, products: Iterable[Product]
) -> None:
    """Store one answer: the products, their sizes, and what each size cost in this run."""
    now = _now()
    with connection:
        for product in products:
            description = product.description
            if description is None:
                description = _stored_description(connection, product.id)
            specs = parse_specs(product.title, description)
            _upsert_product(connection, product, description, specs, now)
            for variant in product.variants:
                size = specs.size_for(variant.label)
                connection.execute(
                    """
                    INSERT INTO variants
                        (id, product_id, label, sku, width_mm, height_mm, temple_mm)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (id) DO UPDATE SET
                        product_id = excluded.product_id, label = excluded.label,
                        sku = coalesce(excluded.sku, variants.sku), width_mm = excluded.width_mm,
                        height_mm = excluded.height_mm, temple_mm = excluded.temple_mm
                    """,
                    (
                        variant.id,
                        product.id,
                        variant.label,
                        variant.sku,
                        size.width_mm,
                        size.height_mm,
                        size.temple_mm,
                    ),
                )
                connection.execute(
                    "INSERT OR REPLACE INTO observations "
                    "(run_id, variant_id, price, list_price, currency, available) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        run_id,
                        variant.id,
                        variant.price,
                        variant.list_price,
                        variant.currency,
                        variant.available,
                    ),
                )
            connection.execute(
                "UPDATE listings SET product_id = ? WHERE run_id = ? AND handle = ?",
                (product.id, run_id, product.handle),
            )


def known_ids(connection: sqlite3.Connection) -> dict[str, list[str]]:
    """The ids to look each handle up with, the longest unfetched handle first.

    A lookup by product id answers one size only, so pairs with several are asked for by variant.
    """
    ids: dict[str, list[str]] = {}
    rows = connection.execute(
        """
        SELECT p.handle, p.id, group_concat(v.id, ' ') AS variant_ids, count(v.id) AS sizes
        FROM products p LEFT JOIN variants v ON v.product_id = p.id AND v.label IS NOT NULL
        GROUP BY p.id ORDER BY p.last_fetched, p.id
        """
    )
    for row in rows:
        ids.pop(row["handle"], None)  # a recreated product keeps its handle: the newest id wins
        ids[row["handle"]] = row["variant_ids"].split() if row["sizes"] > 1 else [row["id"]]
    return ids


def last_titles(connection: sqlite3.Connection) -> dict[str, str]:
    """Every handle ever listed, with the title of the last sync that was not killed. A handle
    that only killed syncs listed has theirs."""
    rows = connection.execute(
        "SELECT l.handle, l.title FROM listings l JOIN runs r USING (run_id) "
        "ORDER BY r.status = ? DESC, l.run_id",  # killed first, so any other overwrites them
        (RunStatus.RUNNING,),
    )
    return {row["handle"]: row["title"] for row in rows}


def history(connection: sqlite3.Connection) -> list[Run]:
    """Every sync and what it listed, oldest first."""
    listings: dict[int, list[Listed]] = {}
    for row in connection.execute(
        "SELECT run_id, handle, title, product_id FROM listings ORDER BY run_id, handle"
    ):
        listed = Listed(row["handle"], row["title"], row["product_id"])
        listings.setdefault(row["run_id"], []).append(listed)
    return [
        Run(
            started_at=datetime.fromisoformat(row["started_at"]),
            killed=row["status"] == RunStatus.RUNNING,
            complete=row["status"] == RunStatus.COMPLETE,
            listings=listings.get(row["run_id"], []),
        )
        for row in connection.execute("SELECT run_id, started_at, status FROM runs ORDER BY run_id")
    ]


def missing(connection: sqlite3.Connection, run_id: int) -> list[Listing]:
    """The pairs in the run's sitemap that it did not fetch."""
    rows = connection.execute(
        "SELECT handle, title FROM listings WHERE run_id = ? AND product_id IS NULL ORDER BY title",
        (run_id,),
    )
    return [Listing(row["handle"], row["title"]) for row in rows]


def count_fetched(connection: sqlite3.Connection, run_id: int) -> int:
    return connection.execute(
        "SELECT count(product_id) FROM listings WHERE run_id = ?", (run_id,)
    ).fetchone()[0]


def unknown_shapes(connection: sqlite3.Connection, run_id: int) -> list[tuple[str, str | None]]:
    """Title and the store's own words, for the fetched pairs whose shape is not in the list."""
    rows = connection.execute(
        """
        SELECT p.title, p.shape_text FROM products p
        JOIN listings l ON l.product_id = p.id AND l.run_id = ?
        WHERE p.shape IS NULL ORDER BY p.title
        """,
        (run_id,),
    )
    return [(row["title"], row["shape_text"]) for row in rows]


def _stored_description(connection: sqlite3.Connection, product_id: str) -> str:
    """The text to parse when an answer has none: the stored one, "" for a new product."""
    row = connection.execute(
        "SELECT description FROM products WHERE id = ?", (product_id,)
    ).fetchone()
    return "" if row is None else row["description"]


def _upsert_product(
    connection: sqlite3.Connection, product: Product, description: str, specs: Specs, now: str
) -> None:
    values = {
        "id": product.id,
        "handle": product.handle,
        "title": product.title,
        "url": product.url,
        "image_url": None if product.image_url == "" else product.image_url,
        "has_image": product.image_url is not None,
        "tags": _json(product.tags or []),
        "has_tags": product.tags is not None,
        "collections": _json(product.collections or []),
        "has_collections": product.collections is not None,
        "description": description,
        "now": now,
    } | _spec_values(specs)
    connection.execute(
        """
        INSERT INTO products (id, handle, title, url, image_url, tags, collections, description,
                              parser_version, model, name_colour, shape, shape_text, prose_shapes,
                              polarized, lens_category, lens_colour, frame_colour,
                              first_fetched, last_fetched)
        VALUES (:id, :handle, :title, :url, :image_url, :tags, :collections, :description,
                :parser_version, :model, :name_colour, :shape, :shape_text, :prose_shapes,
                :polarized, :lens_category, :lens_colour, :frame_colour, :now, :now)
        ON CONFLICT (id) DO UPDATE SET
            handle = excluded.handle, title = excluded.title, url = excluded.url,
            image_url = CASE WHEN :has_image THEN excluded.image_url ELSE products.image_url END,
            tags = CASE WHEN :has_tags THEN excluded.tags ELSE products.tags END,
            collections = CASE
                WHEN :has_collections THEN excluded.collections ELSE products.collections
            END,
            description = excluded.description,
            parser_version = excluded.parser_version, model = excluded.model,
            name_colour = excluded.name_colour, shape = excluded.shape,
            shape_text = excluded.shape_text, prose_shapes = excluded.prose_shapes,
            polarized = excluded.polarized, lens_category = excluded.lens_category,
            lens_colour = excluded.lens_colour, frame_colour = excluded.frame_colour,
            last_fetched = excluded.last_fetched
        """,
        values,
    )


def _reparse_outdated(connection: sqlite3.Connection) -> None:
    outdated = connection.execute(
        "SELECT id, title, description FROM products WHERE parser_version != ?", (PARSER_VERSION,)
    ).fetchall()
    with connection:
        for row in outdated:
            specs = parse_specs(row["title"], row["description"])
            connection.execute(
                """
                UPDATE products SET
                    parser_version = :parser_version, model = :model, name_colour = :name_colour,
                    shape = :shape, shape_text = :shape_text, prose_shapes = :prose_shapes,
                    polarized = :polarized, lens_category = :lens_category,
                    lens_colour = :lens_colour, frame_colour = :frame_colour
                WHERE id = :id
                """,
                _spec_values(specs) | {"id": row["id"]},
            )
            variants = connection.execute(
                "SELECT id, label FROM variants WHERE product_id = ?", (row["id"],)
            ).fetchall()
            for variant in variants:
                size = specs.size_for(variant["label"])
                connection.execute(
                    "UPDATE variants SET width_mm = ?, height_mm = ?, temple_mm = ? WHERE id = ?",
                    (size.width_mm, size.height_mm, size.temple_mm, variant["id"]),
                )


def _spec_values(specs: Specs) -> dict[str, object]:
    return {
        "parser_version": PARSER_VERSION,
        "model": specs.model,
        "name_colour": specs.name_colour,
        "shape": specs.shape,
        "shape_text": specs.shape_text,
        "prose_shapes": _json(specs.prose_shapes),
        "polarized": specs.polarized,
        "lens_category": specs.lens_category,
        "lens_colour": specs.lens_colour,
        "frame_colour": specs.frame_colour,
    }


def _json(values: Iterable[str]) -> str:
    return json.dumps(list(values), ensure_ascii=False)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")
