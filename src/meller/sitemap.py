"""The product sitemap: the only complete list of what the store sells.

It has no product ids and no stock, and its `lastmod` is the same day for every product.
"""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from .http import Client, SourceError

SITEMAP_URL = "https://melleruruguay.com/sitemap.xml"

_NS = {
    "s": "http://www.sitemaps.org/schemas/sitemap/0.9",
    "image": "http://www.google.com/schemas/sitemap-image/1.1",
}
_PRODUCT_FILE = re.compile(r"/sitemap_products_[^/]*$")
_PRODUCT_PATH = "/products/"


@dataclass(frozen=True, slots=True)
class Listing:
    handle: str
    title: str  # "": the sitemap has none


def fetch_sitemap(client: Client) -> list[Listing]:
    """Every product in every product file of the index. An unreadable or empty file is an error:
    a partial list would make the pairs of the missing one look gone."""
    index = _parse(client.get(SITEMAP_URL), SITEMAP_URL)
    files = [
        url for url in _texts(index, "s:sitemap/s:loc") if _PRODUCT_FILE.search(urlsplit(url).path)
    ]
    if not files:
        raise SourceError("the sitemap index lists no product sitemap")

    listings: list[Listing] = []
    for file_url in files:
        products = 0
        for entry in _parse(client.get(file_url), file_url).iterfind("s:url", _NS):
            path = urlsplit(entry.findtext("s:loc", "", _NS).strip()).path
            if not path.startswith(_PRODUCT_PATH):
                continue
            products += 1
            handle = unquote(path.removeprefix(_PRODUCT_PATH))
            title = " ".join(entry.findtext("image:image/image:title", "", _NS).split())
            listings.append(Listing(handle, title))
        if not products:
            raise SourceError(f"{file_url} lists no products")
    return listings


def _texts(root: ET.Element, path: str) -> list[str]:
    return [(element.text or "").strip() for element in root.iterfind(path, _NS)]


def _parse(xml: bytes, url: str) -> ET.Element:
    try:
        return ET.fromstring(xml)
    except ET.ParseError as error:
        raise SourceError(f"{url} is not valid XML: {error}") from error
