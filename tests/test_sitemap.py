import pytest

from meller.http import Client, SourceError
from meller.sitemap import fetch_sitemap

from .store import PRODUCTS_1, PRODUCTS_2, Pair


def titles(store) -> list[str]:
    return [listing.title for listing in fetch_sitemap(Client())]


def test_every_product_file_in_the_index_is_read(store):
    store.sitemap_files = {
        PRODUCTS_1: [Pair(1, "Lentes de Sol - Zurvo")],
        PRODUCTS_2: [Pair(2, "Lentes de Sol - Brio")],
    }
    assert titles(store) == ["Lentes de Sol - Zurvo", "Lentes de Sol - Brio"]


def test_a_product_file_without_products_is_an_error(store):
    store.sitemap_files = {PRODUCTS_1: [Pair(1, "Lentes de Sol - Zurvo")], PRODUCTS_2: []}
    with pytest.raises(SourceError, match=r"sitemap_products_2.* lists no products"):
        fetch_sitemap(Client())


def test_a_product_file_without_sunglasses_is_accepted(store):
    store.sitemap_files = {
        PRODUCTS_1: [Pair(1, "Lentes de Sol - Zurvo")],
        PRODUCTS_2: [Pair(3, "Armazón de Receta - Nilo")],
    }
    assert titles(store) == ["Lentes de Sol - Zurvo", "Armazón de Receta - Nilo"]


def test_an_index_without_product_files_is_an_error(store):
    store.sitemap_files = {}
    with pytest.raises(SourceError, match="no product sitemap"):
        fetch_sitemap(Client())
