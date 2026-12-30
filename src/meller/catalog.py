"""The store's catalog API (Shopify's Storefront Catalog MCP), read-only.

Only the two catalog tools below can be called: there is no cart, checkout or login here.
"""

import json
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .http import Client, SourceError

ENDPOINT = "https://melleruruguay.com/api/ucp/mcp"
LOOKUP_LIMIT = 10  # ids per call, set by the API
SEARCH_LIMIT = 100  # 250 answered 503

# Every call must name an agent profile. This is the example one in Shopify's documentation; a
# profile of our own would put the owner's account in every request.
AGENT_PROFILE_ENV = "MELLER_AGENT_PROFILE"
DEFAULT_AGENT_PROFILE = (
    "https://shopify.dev/ucp/agent-profiles/examples/2026-08-25/valid-with-capabilities.json"
)

_NO_OPTIONS_LABEL = "Default Title"
_MINOR_UNITS = 100
MAX_REASON = 300  # of a rejection


class Tool(StrEnum):
    LOOKUP = "lookup_catalog"
    SEARCH = "search_catalog"


@dataclass(frozen=True, slots=True)
class Variant:
    id: str
    label: str | None  # the size, for pairs sold in more than one
    sku: str | None
    price: float
    list_price: float | None
    currency: str
    available: bool


@dataclass(frozen=True, slots=True)
class Product:
    id: str
    handle: str
    title: str
    url: str
    # None in the next four: the answer has none, so what is stored stays.
    description: str | None
    image_url: str | None  # "": the answer has no photo
    tags: list[str] | None  # lookup leaves them out
    collections: list[str] | None
    size_labels: list[str]  # every size the store lists, even if its variant did not come
    variants: list[Variant]


@dataclass(frozen=True, slots=True)
class Rejected:
    handle: str | None  # None: the answer has no readable one
    id: str | None  # None: the same
    reason: str


@dataclass(frozen=True, slots=True)
class Answer:
    """The products of one answer, each judged on its own."""

    products: list[Product]
    rejected: list[Rejected]


def lookup(client: Client, ids: Sequence[str]) -> Answer:
    """The products behind up to LOOKUP_LIMIT product or variant ids. Unknown ids are left out."""
    return _products(_call(client, Tool.LOOKUP, {"ids": list(ids)}))


def search(client: Client, query: str, limit: int = SEARCH_LIMIT) -> Iterator[Answer]:
    """Each page of results. The API ends near 100 or 200 results, however many match."""
    cursor: str | None = None
    while True:
        pagination: dict[str, object] = {"limit": limit}
        if cursor:
            pagination["cursor"] = cursor
        content = _call(client, Tool.SEARCH, {"query": query, "pagination": pagination})
        yield _products(content)
        page = content.get("pagination") or {}
        if not isinstance(page, dict):
            raise SourceError(f"{Tool.SEARCH} answered an unexpected pagination: {page!r}"[:300])
        following = page.get("cursor")
        if not page.get("has_next_page") or not following or following == cursor:
            return
        cursor = following


def _call(client: Client, tool: Tool, catalog: dict[str, object]) -> dict[str, Any]:
    profile = os.environ.get(AGENT_PROFILE_ENV) or DEFAULT_AGENT_PROFILE
    arguments = {
        "meta": {"ucp-agent": {"profile": profile}},
        "catalog": catalog
        | {
            "filters": {"available": False},  # False includes the sold-out pairs
            "context": {"address_country": "UY", "language": "es", "currency": "UYU"},
        },
    }
    body: dict[str, object] = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }
    raw = client.post_json(ENDPOINT, body)
    try:
        reply = json.loads(raw)
    except ValueError as error:
        raise SourceError(f"{tool} did not answer JSON") from error
    # Failures also arrive as HTTP 200, so an answer without products is an error, not "empty".
    result = reply.get("result") if isinstance(reply, dict) else None
    content = result.get("structuredContent") if isinstance(result, dict) else None
    if (
        not isinstance(content, dict)
        or result.get("isError")
        or not isinstance(content.get("products"), list)
    ):
        raise SourceError(f"{tool} answered an error: {json.dumps(reply)[:300]}")
    return content


def _products(content: dict[str, Any]) -> Answer:
    answer = Answer([], [])
    for raw in content["products"]:
        try:
            answer.products.append(_product(raw))
        except (
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
            ValueError,  # raised here, with a message of our own
            OverflowError,  # an integer too large to divide
        ) as error:
            reason = str(error) if isinstance(error, ValueError) else repr(error)
            answer.rejected.append(
                Rejected(_text(raw, "handle"), _text(raw, "id"), reason[:MAX_REASON])
            )
    return answer


def _text(raw: object, key: str) -> str | None:
    """What can still be read of a rejected product."""
    value = raw.get(key) if isinstance(raw, dict) else None
    return value if isinstance(value, str) else None


def _product(raw: dict[str, Any]) -> Product:
    """Keeps a few KB of about 136: the rest is the collections' page HTML."""
    labels = [value["label"] for option in raw.get("options") or [] for value in option["values"]]
    media = raw.get("media")
    description = (raw.get("description") or {}).get("html")
    collections = raw.get("collections")
    handle = raw["handle"]
    if not isinstance(handle, str):
        raise ValueError(f"handle {handle!r} is not a text")
    url = raw["url"]
    if not isinstance(url, str):
        raise ValueError(f"url {url!r} is not a text")
    tags = raw.get("tags")
    if tags is not None and not (isinstance(tags, list) and all(isinstance(t, str) for t in tags)):
        raise ValueError(f"tags {tags!r} are not a list of texts")
    variants = [_variant(variant) for variant in raw["variants"]]
    if not variants:
        raise ValueError("no sizes")
    return Product(
        id=raw["id"],
        handle=handle,
        title=" ".join(raw["title"].split()),
        url=url,
        description=None if description is None else description or "",
        image_url=None if media is None else media[0]["url"] if media else "",
        tags=tags,
        collections=(
            None if collections is None else [each["handle"] for each in collections or []]
        ),
        size_labels=[label for label in labels if label != _NO_OPTIONS_LABEL],
        variants=variants,
    )


def _variant(raw: dict[str, Any]) -> Variant:
    list_price = raw.get("list_price")
    return Variant(
        id=raw["id"],
        label=None if raw["title"] == _NO_OPTIONS_LABEL else raw["title"],
        sku=raw.get("sku"),
        price=_amount(raw["price"]),
        list_price=_amount(list_price) if list_price else None,
        currency=raw["price"]["currency"],
        available=raw["availability"]["available"],
    )


def _amount(money: dict[str, Any]) -> float:
    """The API counts in cents, as whole numbers. Anything else is another unit, not a price."""
    amount = money["amount"]
    if type(amount) is not int:  # bool is an int too
        raise ValueError(f"price {amount!r} is not a whole number of cents")
    return amount / _MINOR_UNITS
