"""An invented store behind `urlopen`: a sitemap and the catalog API, in the real answers' shape.

Like the real API, a lookup knows ids but not URLs, and answers a product id with one size only.
"""

import gzip
import io
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from email.message import Message
from typing import Any
from xml.sax.saxutils import escape

HOST = "https://melleruruguay.com"
INDEX = f"{HOST}/sitemap.xml"
PRODUCTS_1 = f"{HOST}/sitemap_products_1.xml?from=1&to=2"
PRODUCTS_2 = f"{HOST}/sitemap_products_2.xml?from=3&to=4"
API = f"{HOST}/api/ucp/mcp"

SPEC_LIST = (
    "Protección UV: 400 - Categoría 3 Lente: TAC polarizada Material: Acetato "
    "Medidas: Frontal: 140 mm, Alto: 45 mm, Patillas: 150 mm Forma: Ovalada "
    "Color de la lente: Verde Color de la montura: Negro"
)


@dataclass
class Pair:
    id: int
    title: str
    handle: str = ""
    description: str = f"Un modelo inventado. {SPEC_LIST}"
    stock: dict[str, bool] = field(default_factory=lambda: {"Default Title": True})
    price: int = 276800
    list_price: int | None = 369000

    def __post_init__(self) -> None:
        self.handle = self.handle or self.title.lower().replace(" - ", "-").replace(" ", "-")

    @property
    def gid(self) -> str:
        return f"gid://shopify/Product/{self.id}"

    def variant_gid(self, label: str) -> str:
        return f"gid://shopify/ProductVariant/{self.id}{list(self.stock).index(label)}"

    def answer(self, labels: list[str], *, tags: bool) -> dict[str, Any]:
        def money(amount: int) -> dict[str, Any]:
            return {"amount": amount, "currency": "UYU"}

        variants = [
            {
                "id": self.variant_gid(label),
                "title": label,
                "sku": f"SKU-{self.id}",
                "price": money(self.price),
                "availability": {"available": self.stock[label]},
            }
            | ({"list_price": money(self.list_price)} if self.list_price else {})
            for label in labels
        ]
        return {
            "id": self.gid,
            "title": self.title,
            "handle": self.handle,
            "url": f"{HOST}/products/{self.handle}",
            "description": {"html": self.description},
            "options": [{"name": "Talle", "values": [{"label": label} for label in self.stock]}],
            "media": [{"type": "image", "url": f"https://cdn.test/{self.id}.webp"}],
            "collections": [{"handle": "clasicos", "description": {"html": "<p>x</p>" * 50}}],
            "variants": variants,
        } | ({"tags": ["mujer"]} if tags else {})


Reply = tuple[int, dict[str, str], bytes]


class Store:
    """`intercept` sees each request first; a reply from it replaces the store's own.
    `alter` rewrites each product of an API answer."""

    def __init__(self, pairs: list[Pair]) -> None:
        self.catalog = list(pairs)
        self.sitemap_files = {PRODUCTS_1: list(pairs)}
        self.requests: list[urllib.request.Request] = []
        self.sent_at: list[float] = []
        self.slept: list[float] = []
        self.now = 1000.0
        self.intercept: Callable[[str, dict[str, Any] | None], Reply | None] = lambda url, call: (
            None
        )
        self.alter: Callable[[dict[str, Any]], Any] = lambda answer: answer

    def sell(self, pairs: list[Pair]) -> None:
        self.catalog = list(pairs)
        self.sitemap_files = {PRODUCTS_1: list(pairs)}

    def calls(self, tool: str) -> list[dict[str, Any]]:
        bodies = [json.loads(r.data) for r in self.requests if isinstance(r.data, bytes)]
        return [b["params"]["arguments"] for b in bodies if b["params"]["name"] == tool]

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds

    def urlopen(self, request: urllib.request.Request, timeout: float) -> _Response:
        self.requests.append(request)
        self.sent_at.append(self.now)
        url = request.full_url
        call = json.loads(request.data)["params"] if isinstance(request.data, bytes) else None
        status, headers, body = self.intercept(url, call) or (200, {}, self._answer(url, call))
        message = Message()
        for name, value in headers.items():
            message[name] = value
        if status != 200:
            raise urllib.error.HTTPError(url, status, "refused", message, io.BytesIO(body))
        return _Response(body, message)

    def _answer(self, url: str, call: dict[str, Any] | None) -> bytes:
        if url == INDEX:
            pages = [f"{HOST}/sitemap_pages_1.xml", *self.sitemap_files]
            locs = "".join(f"<sitemap><loc>{escape(page)}</loc></sitemap>" for page in pages)
            return _xml("sitemapindex", locs)
        if url in self.sitemap_files:
            return _xml("urlset", "".join(_sitemap_entry(p) for p in self.sitemap_files[url]))
        assert url == API and call is not None, f"unexpected request: {url}"
        catalog = call["arguments"]["catalog"]
        products = (
            self._found(catalog) if call["name"] == "search_catalog" else self._by_id(catalog)
        )
        products = [self.alter(product) for product in products]
        return api_reply({"products": products, "pagination": {"has_next_page": False}})

    def _found(self, catalog: dict[str, Any]) -> list[dict[str, Any]]:
        words = catalog["query"].lower()
        matches = [pair for pair in self.catalog if words in pair.title.lower()]
        limit = catalog["pagination"]["limit"]
        return [pair.answer(list(pair.stock), tags=True) for pair in matches[:limit]]

    def _by_id(self, catalog: dict[str, Any]) -> list[dict[str, Any]]:
        assert len(catalog["ids"]) <= 10
        answers = []
        for pair in self.catalog:
            asked = [label for label in pair.stock if pair.variant_gid(label) in catalog["ids"]]
            if pair.gid in catalog["ids"]:
                asked = asked or [next(iter(pair.stock))]
            if asked:
                answers.append(pair.answer(asked, tags=False))
        return answers


class _Response(io.BytesIO):
    def __init__(self, body: bytes, headers: Message) -> None:
        super().__init__(body)
        self.headers = headers


def api_reply(content: dict[str, Any]) -> bytes:
    return json.dumps(
        {"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": content}}
    ).encode()


def gzipped(body: bytes) -> Reply:
    return 200, {"Content-Encoding": "gzip"}, gzip.compress(body)


def _xml(root: str, inner: str) -> bytes:
    return (
        f'<{root} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        f'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">{inner}</{root}>'
    ).encode()


def _sitemap_entry(pair: Pair) -> str:
    title = f"<image:title>{escape(pair.title)}</image:title>" if pair.title else ""
    return (
        f"<url><loc>{HOST}/products/{pair.handle}</loc>"
        f"<image:image><image:loc>https://cdn.test/x.jpg</image:loc>{title}</image:image></url>"
    )
