"""The `sync` command end to end: only the network and the clock are replaced."""

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any

import pytest

from meller import cli, db, specs
from meller import sync as sync_module
from meller.db import connect, db_path

from .store import API, PRODUCTS_1, PRODUCTS_2, SPEC_LIST, Pair, api_reply

ZURVO = Pair(1, "Lentes de Sol - Zurvo Black Olive")
BRIO = Pair(2, "Lentes de Sol - Brio Red")


def many_pairs(count: int) -> list[Pair]:
    return [Pair(n, f"Lentes de Sol - Model{n:03} Olive") for n in range(1, count + 1)]


def rows(query: str) -> list[sqlite3.Row]:
    return connect(db_path()).execute(query).fetchall()


def run_statuses() -> list[str]:
    return [row["status"] for row in rows("SELECT status FROM runs ORDER BY run_id")]


def refuse_calls_after(store, allowed: int, status: int = 429) -> None:
    """Let `allowed` API calls through from now on, then refuse every one."""
    already = sum(request.full_url == API for request in store.requests)

    def intercept(url, call):
        sent = sum(request.full_url == API for request in store.requests) - already
        return (status, {}, b"") if call and sent > allowed else None

    store.intercept = intercept


def age_runs(days: int) -> None:
    with connect(db_path()) as connection:
        for row in connection.execute("SELECT run_id, started_at FROM runs").fetchall():
            earlier = datetime.fromisoformat(row["started_at"]) - timedelta(days=days)
            connection.execute(
                "UPDATE runs SET started_at = ? WHERE run_id = ?",
                (earlier.isoformat(), row["run_id"]),
            )


def killed_sync(store) -> None:
    """A sync that dies at its first API call: its listing is saved, and it prints no summary."""

    def kill(url, call):
        if call:
            raise KeyboardInterrupt

    store.intercept = kill
    with pytest.raises(KeyboardInterrupt):
        cli.main(["sync"])
    store.intercept = lambda url, call: None


def test_a_first_sync_stores_every_pair_with_specs_price_and_stock(store, capsys):
    store.sell([ZURVO, BRIO])
    assert cli.main(["sync"]) == 0

    out = capsys.readouterr().out
    assert (
        "sunglasses in the sitemap: 2\nstored by this sync: 2\nmissing from this sync: 0\n" in out
    )
    [row] = rows(
        "SELECT * FROM products p JOIN variants v ON v.product_id = p.id "
        "JOIN observations o ON o.variant_id = v.id WHERE p.title LIKE '%Zurvo%'"
    )
    assert (row["width_mm"], row["height_mm"], row["temple_mm"]) == (140, 45, 150)
    assert (row["shape"], row["polarized"], row["lens_category"]) == ("ovalada", 1, 3)
    assert (row["lens_colour"], row["frame_colour"]) == ("Verde", "Negro")
    assert (row["price"], row["list_price"], row["currency"]) == (2768.0, 3690.0, "UYU")
    assert row["available"] == 1
    assert SPEC_LIST in row["description"]
    assert json.loads(row["collections"]) == ["clasicos"]
    assert run_statuses() == ["complete"]


def test_sold_out_pairs_are_asked_for_and_stored_as_sold_out(store):
    store.sell([Pair(1, ZURVO.title, stock={"Default Title": False})])
    cli.main(["sync"])
    assert [row["available"] for row in rows("SELECT available FROM observations")] == [0]
    assert store.calls("search_catalog")[0]["catalog"]["filters"] == {"available": False}


def test_frames_found_by_a_search_are_not_stored(store):
    store.sell([ZURVO])
    store.catalog.append(Pair(9, "Armazón de Receta - Zurvo Black"))
    cli.main(["sync"])
    assert [row["title"] for row in rows("SELECT title FROM products")] == [ZURVO.title]


def test_a_pair_the_store_does_not_return_is_named_and_the_sync_is_still_complete(store, capsys):
    store.sell([ZURVO, BRIO])
    store.catalog = [ZURVO]
    assert cli.main(["sync"]) == 0
    assert f"missing from this sync: 1\n  {BRIO.title}\n" in capsys.readouterr().out
    assert run_statuses() == ["complete"]


def test_a_second_sync_looks_pairs_up_by_id_and_reports_nothing_gone(store, capsys):
    store.sell(many_pairs(12))
    cli.main(["sync"])
    searches = len(store.calls("search_catalog"))
    capsys.readouterr()

    assert cli.main(["sync"]) == 0

    assert (
        "stored by this sync: 12\nmissing from this sync: 0\ngone since the previous sync: 0\n"
        in capsys.readouterr().out
    )
    assert len(store.calls("search_catalog")) == searches
    assert [len(call["catalog"]["ids"]) for call in store.calls("lookup_catalog")] == [10, 2]


def test_a_lookup_keeps_the_tags_that_only_a_search_returns(store):
    store.sell([ZURVO])
    cli.main(["sync"])
    cli.main(["sync"])
    assert store.calls("lookup_catalog")
    assert [json.loads(row["tags"]) for row in rows("SELECT tags FROM products")] == [["mujer"]]


def test_each_size_keeps_its_own_measures_and_stock_on_every_sync(store):
    two_sizes = Pair(
        1,
        ZURVO.title,
        description="Protección UV: 400 Medidas: S - Ancho: 136mm, altura: 42mm "
        "L - Frontal: 141 mm, Alto: 46 mm Forma: Ovalada",
        stock={"L": False, "S": True},
    )
    store.sell([two_sizes])
    cli.main(["sync"])
    cli.main(["sync"])
    found = rows(
        "SELECT run_id, label, width_mm, available FROM variants v "
        "JOIN observations o ON o.variant_id = v.id ORDER BY run_id, label"
    )
    assert [tuple(row) for row in found] == [
        (1, "L", 141, 0),
        (1, "S", 136, 1),
        (2, "L", 141, 0),
        (2, "S", 136, 1),
    ]


def test_a_pair_that_left_the_sitemap_is_gone(store, capsys):
    store.sell([ZURVO, BRIO])
    cli.main(["sync"])
    store.sell([ZURVO])
    cli.main(["sync"])
    assert f"gone since the previous sync: 1\n  {BRIO.title}\n" in capsys.readouterr().out


def test_a_renamed_pair_is_not_gone(store, capsys):
    store.sell([ZURVO])
    cli.main(["sync"])
    capsys.readouterr()
    store.sell([Pair(ZURVO.id, ZURVO.title, handle="another-handle")])
    cli.main(["sync"])
    assert (
        "stored by this sync: 1\nmissing from this sync: 0\ngone since the previous sync: 0\n"
        in capsys.readouterr().out
    )


def test_a_recreated_product_is_found_again_by_searching(store, capsys):
    store.sell([ZURVO])
    cli.main(["sync"])
    store.sell([Pair(77, ZURVO.title)])
    cli.main(["sync"])
    capsys.readouterr()
    searches = len(store.calls("search_catalog"))
    cli.main(["sync"])
    assert "stored by this sync: 1\nmissing from this sync: 0\n" in capsys.readouterr().out
    assert len(store.calls("search_catalog")) == searches  # the new id is the one looked up


@pytest.mark.parametrize("status", [403, 429, 430])
def test_a_refusal_ends_the_sync_with_exit_3_and_no_further_request(store, capsys, status):
    store.sell(many_pairs(25))
    cli.main(["sync"])
    capsys.readouterr()
    before = len(store.requests)
    refuse_calls_after(store, allowed=1, status=status)

    assert cli.main(["sync"]) == 3

    assert len(store.requests) - before == 4  # two sitemap files, one batch, the refusal
    out = capsys.readouterr().out
    assert "sync INCOMPLETE" in out
    assert "stored by this sync: 10\nmissing from this sync: 15\n" in out
    assert "gone since the previous sync: 0\n" in out  # unreached is not gone
    assert run_statuses() == ["complete", "blocked"]


def test_after_a_stop_the_next_sync_starts_with_the_pairs_left_behind(store):
    store.sell(many_pairs(15))
    cli.main(["sync"])
    refuse_calls_after(store, allowed=1)
    cli.main(["sync"])
    reached = set(store.calls("lookup_catalog")[0]["catalog"]["ids"])
    store.intercept = lambda url, call: None

    assert cli.main(["sync"]) == 0

    first_batch = store.calls("lookup_catalog")[2]["catalog"]["ids"]
    assert len(reached) == 10
    assert reached.isdisjoint(first_batch[:5])


def test_an_api_error_sent_as_http_200_is_not_an_empty_answer(store, capsys):
    error = b'{"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "Throttled"}}'
    store.intercept = lambda url, call: (200, {}, error) if call else None
    assert cli.main(["sync"]) == 1
    assert "sync INCOMPLETE" in capsys.readouterr().out
    assert run_statuses() == ["failed"]


HOME_PAGE_ONLY = (
    b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    b"<url><loc>https://melleruruguay.com/</loc></url></urlset>"
)


@pytest.mark.parametrize(
    "broken",
    [(500, {}, b""), (200, {}, b"<urlset>"), (200, {}, b"<urlset/>"), (200, {}, HOME_PAGE_ONLY)],
    ids=["http", "xml", "empty", "home page only"],
)
def test_one_unreadable_product_file_records_nothing(store, broken):
    store.sitemap_files = {PRODUCTS_1: [ZURVO], PRODUCTS_2: [BRIO]}
    store.intercept = lambda url, call: broken if url == PRODUCTS_2 else None
    assert cli.main(["sync"]) == 1
    assert run_statuses() == []


def test_a_sitemap_without_sunglasses_records_nothing(store, caplog):
    store.sell([Pair(3, "Armazón de Receta - Nilo")])
    assert cli.main(["sync"]) == 1
    assert "lists no sunglasses" in caplog.text
    assert run_statuses() == []


@pytest.mark.parametrize("title", ["Gafas de Sol - Zurvo", ""], ids=["reworded", "dropped"])
def test_a_sitemap_that_stops_naming_sunglasses_records_nothing(store, caplog, title):
    store.sell([ZURVO])
    cli.main(["sync"])
    store.sitemap_files = {PRODUCTS_1: [Pair(ZURVO.id, title, handle=ZURVO.handle)]}

    assert cli.main(["sync"]) == 1

    assert "lists no sunglasses" in caplog.text
    assert run_statuses() == ["complete"]


def test_a_refused_sitemap_exits_3(store):
    store.intercept = lambda url, call: (429, {}, b"")
    assert cli.main(["sync"]) == 3
    assert len(store.requests) == 1


def test_unknown_shapes_are_counted_with_the_store_words(store, capsys):
    odd = SPEC_LIST.replace("Ovalada", "Trapezoidal")
    store.sell([Pair(1, ZURVO.title, description=odd), BRIO])
    cli.main(["sync"])
    assert f"unknown shape: 1\n  {ZURVO.title}: Trapezoidal\n" in capsys.readouterr().out


def test_a_new_parser_version_reparses_the_stored_texts_without_a_request(store, monkeypatch):
    store.sell([ZURVO])
    cli.main(["sync"])
    with connect(db_path()) as connection:
        connection.execute("UPDATE products SET shape = 'wrong'")
        connection.execute("UPDATE variants SET width_mm = 1")
    sent = len(store.requests)
    monkeypatch.setattr(db, "PARSER_VERSION", specs.PARSER_VERSION + 1)

    [row] = rows("SELECT shape, width_mm FROM products p JOIN variants v ON v.product_id = p.id")

    assert tuple(row) == ("ovalada", 140)
    assert len(store.requests) == sent


def test_the_agent_profile_can_be_overridden(store, monkeypatch):
    monkeypatch.setenv("MELLER_AGENT_PROFILE", "https://profile.test/agent.json")
    cli.main(["sync"])
    [first, *_] = store.calls("search_catalog")
    assert first["meta"] == {"ucp-agent": {"profile": "https://profile.test/agent.json"}}


def test_a_model_already_found_by_an_earlier_search_is_not_searched_again(store):
    store.sell([BRIO, Pair(3, "Lentes de Sol - Zurvo Brio")])
    cli.main(["sync"])
    assert [call["catalog"]["query"] for call in store.calls("search_catalog")] == ["brio"]


def test_a_renamed_pair_this_run_did_not_reach_is_missing_but_not_gone(store, capsys):
    store.sell([ZURVO, BRIO])
    cli.main(["sync"])
    capsys.readouterr()
    store.sell([ZURVO, Pair(BRIO.id, BRIO.title, handle="another-handle")])
    refuse_calls_after(store, allowed=0)

    assert cli.main(["sync"]) == 3

    out = capsys.readouterr().out
    assert BRIO.title in out.partition("missing from this sync")[2].partition("gone")[0]
    assert "gone since the previous sync: 0\n" in out


def test_a_renamed_pair_the_previous_run_did_not_reach_is_not_gone(store, capsys):
    store.sell([BRIO])
    refuse_calls_after(store, allowed=0)
    cli.main(["sync"])
    capsys.readouterr()
    store.sell([Pair(BRIO.id, BRIO.title, handle="another-handle")])
    store.intercept = lambda url, call: None

    assert cli.main(["sync"]) == 0

    out = capsys.readouterr().out
    assert "stored by this sync: 1\n" in out
    assert "gone since the previous sync: 0\n" in out


def test_a_size_added_later_is_searched_for_once_and_then_looked_up(store):
    store.sell([Pair(1, ZURVO.title, stock={"S": True})])
    cli.main(["sync"])
    store.sell([Pair(1, ZURVO.title, stock={"S": True, "L": False})])
    cli.main(["sync"])
    searches = len(store.calls("search_catalog"))
    cli.main(["sync"])

    found = rows(
        "SELECT run_id, label, available FROM variants v "
        "JOIN observations o ON o.variant_id = v.id ORDER BY run_id, label"
    )
    assert [tuple(row) for row in found] == [
        (1, "S", 1),
        (2, "L", 0),
        (2, "S", 1),
        (3, "L", 0),
        (3, "S", 1),
    ]
    assert searches == 2  # one to find the pair, one for its new size
    assert len(store.calls("search_catalog")) == searches


def test_the_sizes_of_a_pair_are_never_split_between_two_lookups(store):
    two_sizes = Pair(10, "Lentes de Sol - Zurvo Olive", stock={"S": True, "L": True})
    store.sell([*many_pairs(9), two_sizes])
    cli.main(["sync"])
    cli.main(["sync"])

    asked = [call["catalog"]["ids"] for call in store.calls("lookup_catalog")]
    assert [len(ids) for ids in asked] == [9, 2]
    assert asked[1] == [two_sizes.variant_gid("S"), two_sizes.variant_gid("L")]


def test_a_stored_pair_that_loses_its_sitemap_title_is_still_listed(store, capsys):
    store.sell([ZURVO, BRIO])
    cli.main(["sync"])
    capsys.readouterr()
    store.sitemap_files = {PRODUCTS_1: [ZURVO, Pair(BRIO.id, "", handle=BRIO.handle)]}
    cli.main(["sync"])

    out = capsys.readouterr().out
    assert "stored by this sync: 2\n" in out
    assert "gone since the previous sync: 0\n" in out
    assert "without a title" not in out  # its title is known from before


def test_a_departure_first_seen_by_a_killed_sync_is_reported_by_the_next(store, capsys):
    store.sell([ZURVO, BRIO])
    cli.main(["sync"])
    store.sell([ZURVO])
    killed_sync(store)
    capsys.readouterr()

    cli.main(["sync"])

    assert f"gone since the previous sync: 1\n  {BRIO.title}\n" in capsys.readouterr().out
    assert run_statuses() == ["complete", "running", "complete"]


TWO_SIZES = Pair(
    1,
    "Lentes de Sol - Zurvo Black Olive",
    handle="zurvo",
    description="Protección UV: 400 Medidas: S - Ancho: 136mm, altura: 42mm "
    "L - Frontal: 141 mm, Alto: 46 mm Forma: Ovalada",
    stock={"L": False, "S": True},
)
ABSENT = sentinel("ABSENT")


def put(answer: dict[str, Any], path: tuple[str | int, ...], value: object) -> Any:
    """The answer with `value` at `path`, or without that key when the value is ABSENT."""
    if not path:
        return value
    *parents, key = path
    target: Any = answer
    for parent in parents:
        target = target[parent]
    if value is ABSENT:
        del target[key]
    else:
        target[key] = value
    return answer


def stored() -> list[dict[str, Any]]:
    """What a sync could overwrite, one row for each size."""
    return [
        dict(row)
        for row in rows(
            "SELECT image_url, collections, description, shape, shape_text, sku, "
            "width_mm, height_mm FROM products p JOIN variants v ON v.product_id = p.id "
            "ORDER BY v.label"
        )
    ]


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("media",), ABSENT),
        (("media",), None),
        (("media", 0, "url"), None),
        (("collections",), ABSENT),
        (("collections",), None),
        (("description",), ABSENT),
        (("description",), None),
        (("description",), {}),
        (("description", "html"), None),
        (("variants", 0, "sku"), ABSENT),
        (("variants", 0, "sku"), None),
    ],
)
def test_a_field_missing_from_a_lookup_keeps_the_stored_value(store, path, value):
    store.sell([TWO_SIZES])
    cli.main(["sync"])
    before = stored()
    assert [row["width_mm"] for row in before] == [141, 136]
    store.alter = lambda answer: put(answer, path, value)

    assert cli.main(["sync"]) == 0

    assert store.calls("lookup_catalog")
    assert stored() == before


@pytest.mark.parametrize(
    ("path", "value", "column", "expected"),
    [
        (("media",), [], "image_url", None),
        (("collections",), [], "collections", "[]"),
        (("description", "html"), "", "description", ""),
        (("description", "html"), "", "shape", None),
        (("description", "html"), "", "width_mm", None),
        (("variants", 0, "sku"), "", "sku", ""),
    ],
)
def test_a_field_present_but_empty_overwrites_the_stored_value(
    store, path, value, column, expected
):
    store.sell([ZURVO])
    cli.main(["sync"])
    store.alter = lambda answer: put(answer, path, value)

    assert cli.main(["sync"]) == 0

    assert [row[column] for row in stored()] == [expected]


def test_a_new_pair_without_those_fields_is_stored(store):
    def strip(answer):
        for key in ("media", "collections", "description"):
            del answer[key]
        return answer

    store.sell([ZURVO])
    store.alter = strip

    assert cli.main(["sync"]) == 0

    [row] = stored()
    assert (row["image_url"], row["collections"], row["description"]) == (None, "[]", "")


def test_a_new_title_is_parsed_even_when_the_description_is_missing(store):
    store.sell([TWO_SIZES])
    cli.main(["sync"])
    store.sell([Pair(1, "Lentes de Sol - Brio Red", handle="zurvo", stock=TWO_SIZES.stock)])
    store.alter = lambda answer: put(answer, ("description",), ABSENT)

    assert cli.main(["sync"]) == 0

    [row] = rows("SELECT model, name_colour, shape FROM products")
    assert tuple(row) == ("Brio", "Red", "ovalada")


WRONG_TYPES = [
    ((), "a product"),
    (("title",), None),
    (("handle",), ["zurvo"]),
    (("description",), "a text"),
    (("description", "html"), 7),
    (("tags",), 7),
    (("tags",), "abc"),
    (("tags",), [1]),
    (("url",), 5),
    (("id",), None),
    (("url",), None),
    (("media", 0, "url"), {"src": "x"}),
    (("options", 0, "values", 0, "label"), {"size": "S"}),
    (("variants", 0), "a size"),
    (("variants", 0, "id"), None),
    (("variants", 0, "sku"), ["x"]),
    (("variants", 0, "price", "currency"), None),
    (("variants", 0, "availability", "available"), None),
    (("variants", 0, "sku"), 10**20),  # OverflowError
    (("url",), "https://melleruruguay.com/\ud800"),  # UnicodeEncodeError
]


@pytest.mark.parametrize(("path", "value"), WRONG_TYPES)
def test_a_wrong_type_in_a_product_is_a_clean_error(store, capsys, path, value):
    store.sell([ZURVO])
    store.alter = lambda answer: put(answer, path, value)

    assert cli.main(["sync"]) == 1

    assert "sync INCOMPLETE" in capsys.readouterr().out
    assert run_statuses() == ["failed"]


@pytest.mark.parametrize(
    "content",
    [["no products"], {"products": [], "pagination": "next"}],
    ids=["content", "pagination"],
)
def test_a_wrong_type_around_the_products_is_a_clean_error(store, capsys, content):
    store.sell(many_pairs(12))  # enough models for the broad searches, which read the pages
    store.intercept = lambda url, call: (200, {}, api_reply(content)) if call else None

    assert cli.main(["sync"]) == 1

    assert "sync INCOMPLETE" in capsys.readouterr().out
    assert run_statuses() == ["failed"]


def test_pages_that_are_never_read_do_not_stop_a_sync(store):
    store.sell([ZURVO])
    reply = api_reply({"products": [ZURVO.answer(["Default Title"], tags=True)], "pagination": 7})
    store.intercept = lambda url, call: (200, {}, reply) if call else None

    assert cli.main(["sync"]) == 0

    assert run_statuses() == ["complete"]


def test_a_null_size_title_is_still_stored(store):
    store.sell([ZURVO])
    store.alter = lambda answer: put(answer, ("variants", 0, "title"), None)

    assert cli.main(["sync"]) == 0

    assert [row["label"] for row in rows("SELECT label FROM variants")] == [None]
    assert run_statuses() == ["complete"]


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("handle",), None),
        (("url",), None),
        (("id",), None),
        (("description", "html"), 7),
        (("tags",), 7),
    ],
)
def test_a_wrong_type_in_a_frame_does_not_stop_a_sync(store, path, value):
    store.sell([ZURVO])
    store.catalog.append(Pair(9, "Armazón de Receta - Zurvo Black"))
    store.alter = lambda answer: (
        put(answer, path, value) if answer["title"].startswith("Armazón") else answer
    )

    assert cli.main(["sync"]) == 0

    assert [row["title"] for row in rows("SELECT title FROM products")] == [ZURVO.title]
    assert run_statuses() == ["complete"]


def test_a_null_size_among_the_unseen_ones_does_not_break_the_summary(store, capsys):
    store.sell([Pair(1, ZURVO.title, stock={"S": True})])
    sizes = [{"label": "S"}, {"label": "L"}, {"label": None}]
    store.alter = lambda answer: put(answer, ("options", 0, "values"), sizes)

    assert cli.main(["sync"]) == 0

    assert "sizes without stock data: 2\n" in capsys.readouterr().out


def test_a_pair_with_a_new_handle_and_title_is_recognised_by_its_id(store, capsys):
    store.sell([ZURVO, BRIO])
    cli.main(["sync"])
    capsys.readouterr()
    store.sell([ZURVO, Pair(BRIO.id, "Lentes de Sol - Nilo Blue")])

    assert cli.main(["sync"]) == 0

    out = capsys.readouterr().out
    assert "stored by this sync: 2\n" in out
    assert "gone since the previous sync: 0\n" in out


def test_a_pair_retitled_as_something_else_is_still_listed_and_fetched(store, capsys):
    store.sell([ZURVO, BRIO])
    cli.main(["sync"])
    capsys.readouterr()
    retitled = Pair(BRIO.id, "Gafas de Sol - Brio Red", handle=BRIO.handle)
    store.sell([ZURVO, retitled])

    assert cli.main(["sync"]) == 0

    out = capsys.readouterr().out
    assert "stored by this sync: 2\n" in out
    assert "gone since the previous sync: 0\n" in out
    assert f"still listed: 1\n  {BRIO.title} -> {retitled.title}\n" in out

    cli.main(["sync"])
    assert "no longer titled as sunglasses" not in capsys.readouterr().out


def test_a_suspicious_fall_is_saved_with_a_warning_and_marks_nothing_gone(store, capsys, caplog):
    store.sell(many_pairs(25))
    cli.main(["sync"])
    capsys.readouterr()
    store.sell(many_pairs(10))

    assert cli.main(["sync"]) == 0

    out = capsys.readouterr().out
    assert "sunglasses in the sitemap: 10\n" in out
    assert "gone since the previous sync: 0\n" in out
    assert "not in the sitemap, but not certain to be gone: 15\n" in out
    assert "15 pairs that left the sitemap at once" in caplog.text
    assert run_statuses() == ["complete", "complete"]


def test_a_fall_that_lasts_is_confirmed_after_three_days(store, capsys, caplog):
    store.sell(many_pairs(25))
    cli.main(["sync"])
    store.sell(many_pairs(10))
    cli.main(["sync"])
    age_runs(3)
    capsys.readouterr()
    caplog.clear()

    cli.main(["sync"])
    assert "gone since the previous sync: 15\n" in capsys.readouterr().out
    assert "at once" not in caplog.text

    cli.main(["sync"])
    assert "gone since the previous sync: 0\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("replacement_id", "gone"), [(BRIO.id, 0), (3, 1)], ids=["renamed", "replaced"]
)
def test_a_new_handle_and_title_not_reached_is_not_claimed_as_gone(
    store, capsys, replacement_id, gone
):
    store.sell([ZURVO, BRIO])
    cli.main(["sync"])
    capsys.readouterr()
    store.sell([ZURVO, Pair(replacement_id, "Lentes de Sol - Nilo Blue")])
    refuse_calls_after(store, allowed=0)

    assert cli.main(["sync"]) == 3

    out = capsys.readouterr().out
    assert "gone since the previous sync: 0\n" in out
    assert f"not certain to be gone: 1\n  {BRIO.title}\n" in out

    store.intercept = lambda url, call: None
    assert cli.main(["sync"]) == 0

    out = capsys.readouterr().out
    assert f"gone since the previous sync: {gone}\n" in out
    assert "not certain" not in out


def test_a_new_handle_and_title_after_an_unreached_sync_is_not_gone(store, capsys):
    store.sell([BRIO])
    cli.main(["sync"])
    refuse_calls_after(store, allowed=0)
    cli.main(["sync"])
    capsys.readouterr()
    store.intercept = lambda url, call: None
    store.sell([Pair(BRIO.id, "Lentes de Sol - Nilo Blue")])

    assert cli.main(["sync"]) == 0

    out = capsys.readouterr().out
    assert "stored by this sync: 1\n" in out
    assert "gone since the previous sync: 0\n" in out


def test_a_retitle_first_seen_by_a_killed_sync_is_named_by_the_next(store, capsys):
    store.sell([ZURVO, BRIO])
    cli.main(["sync"])
    retitled = Pair(BRIO.id, "Gafas de Sol - Brio Red", handle=BRIO.handle)
    store.sell([ZURVO, retitled])
    killed_sync(store)
    capsys.readouterr()

    cli.main(["sync"])

    assert f"still listed: 1\n  {BRIO.title} -> {retitled.title}\n" in capsys.readouterr().out


def test_a_pair_only_a_killed_sync_listed_stays_listed_and_its_retitle_is_named(store, capsys):
    store.sell([ZURVO])
    cli.main(["sync"])
    store.sell([ZURVO, BRIO])
    killed_sync(store)
    retitled = Pair(BRIO.id, "Gafas de Sol - Brio Red", handle=BRIO.handle)
    store.sell([ZURVO, retitled])
    capsys.readouterr()

    cli.main(["sync"])

    out = capsys.readouterr().out
    assert "sunglasses in the sitemap: 2\n" in out
    assert f"still listed: 1\n  {BRIO.title} -> {retitled.title}\n" in out


def test_a_fall_split_by_a_killed_sync_is_still_suspicious(store, capsys, caplog):
    store.sell(many_pairs(25))
    cli.main(["sync"])
    store.sell(many_pairs(18))
    killed_sync(store)
    store.sell(many_pairs(10))
    capsys.readouterr()

    cli.main(["sync"])

    out = capsys.readouterr().out
    assert "gone since the previous sync: 0\n" in out
    assert "not certain to be gone: 15\n" in out
    assert "15 pairs that left the sitemap at once" in caplog.text


def spoil(store, pairs: list[Pair], path: tuple[str | int, ...], value: object) -> None:
    """Put `value` at `path` in every answer about these pairs."""
    spoiled = {pair.gid for pair in pairs}
    store.alter = lambda answer: put(answer, path, value) if answer["id"] in spoiled else answer


def answer_empty(store, *tools: str) -> None:
    empty = api_reply({"products": [], "pagination": {"has_next_page": False}})
    store.intercept = lambda url, call: (200, {}, empty) if call and call["name"] in tools else None


@pytest.mark.parametrize("broken", [1, 12], ids=["one pair", "a whole first batch"])
def test_unusable_pairs_do_not_block_this_sync_or_the_next(store, capsys, broken):
    pairs = many_pairs(25)
    store.sell(pairs)
    cli.main(["sync"])
    searches = len(store.calls("search_catalog"))
    spoil(store, pairs[:broken], ("variants", 0, "price"), None)

    for _ in range(2):
        capsys.readouterr()
        assert cli.main(["sync"]) == 0

        out = capsys.readouterr().out
        assert f"stored by this sync: {25 - broken}\nmissing from this sync: {broken}\n" in out
        assert f"  {pairs[0].title}: TypeError(" in out

    assert run_statuses() == ["complete"] * 3
    assert len(store.calls("search_catalog")) == searches


def test_a_pair_a_broad_search_rejected_is_not_searched_by_model(store):
    pairs = many_pairs(12)
    store.sell(pairs)
    spoil(store, pairs[:1], ("variants",), [])

    assert cli.main(["sync"]) == 0

    assert len(store.calls("search_catalog")) == len(sync_module.BROAD_QUERIES)


@pytest.mark.parametrize(("path", "value"), WRONG_TYPES)
def test_one_unusable_pair_leaves_the_other_stored(store, capsys, path, value):
    store.sell([ZURVO, BRIO])
    spoil(store, [ZURVO], path, value)

    assert cli.main(["sync"]) == 0

    out = capsys.readouterr().out
    assert "stored by this sync: 1\nmissing from this sync: 1\n" in out
    assert f"  {ZURVO.title}" in out
    assert [row["title"] for row in rows("SELECT title FROM products")] == [BRIO.title]
    assert run_statuses() == ["complete"]


@pytest.mark.parametrize(
    ("path", "value", "reason"),
    [
        (("variants",), [], "no sizes"),
        (("variants", 0, "price", "amount"), 2768.0, "price 2768.0 is not a whole number"),
        (("variants", 0, "price", "amount"), "276800", "price '276800' is not a whole number"),
        (("variants", 0, "price", "amount"), True, "price True is not a whole number"),
        (("variants", 0, "price", "amount"), 10**400, "OverflowError("),
        (("variants", 0, "list_price", "amount"), 3690.0, "price 3690.0 is not a whole number"),
    ],
    ids=["no sizes", "float", "text", "bool", "huge", "list price"],
)
def test_a_pair_without_a_usable_price_is_not_stored(store, capsys, path, value, reason):
    store.sell([ZURVO, BRIO])
    spoil(store, [ZURVO], path, value)

    assert cli.main(["sync"]) == 0

    out = capsys.readouterr().out
    assert f"missing from this sync: 1\n  {ZURVO.title}: {reason}" in out
    assert [row["price"] for row in rows("SELECT price FROM observations")] == [2768]


def test_one_bad_size_rejects_the_whole_pair(store, capsys):
    store.sell([TWO_SIZES, BRIO])
    spoil(store, [TWO_SIZES], ("variants", 1, "price", "amount"), 2768.0)

    assert cli.main(["sync"]) == 0

    assert "stored by this sync: 1\nmissing from this sync: 1\n" in capsys.readouterr().out
    assert [row["title"] for row in rows("SELECT title FROM products")] == [BRIO.title]


def test_a_rejected_frame_is_not_named(store, capsys):
    frame = Pair(9, "Armazón de Receta - Zurvo Black")
    store.sell([ZURVO])
    store.catalog.append(frame)
    spoil(store, [frame], ("variants",), [])

    assert cli.main(["sync"]) == 0

    out = capsys.readouterr().out
    assert "missing from this sync: 0\n" in out
    assert frame.title not in out


def test_a_pair_rejected_and_then_answered_well_is_stored_and_still_named(store, capsys):
    twice = Pair(99, "Lentes de Sol - Zurvo Olive Havana")  # two broad searches find it
    store.sell([*many_pairs(11), twice])
    answered: list[str] = []

    def broken_the_first_time(answer):
        if answer["id"] != twice.gid:
            return answer
        answered.append(answer["id"])
        return put(answer, ("variants",), []) if len(answered) == 1 else answer

    store.alter = broken_the_first_time

    assert cli.main(["sync"]) == 0

    out = capsys.readouterr().out
    assert "stored by this sync: 12\nmissing from this sync: 0\n" in out
    assert f"stored, but with a rejected answer: 1\n  {twice.title}: no sizes\n" in out
    assert len(answered) == 2


@pytest.mark.parametrize(
    ("synced_before", "requests"),
    # 2 sitemap files, the lookups, the 10 broad searches, and no search by model
    [(False, 12), (True, 15)],
    ids=["first sync", "later sync"],
)
def test_a_store_that_returns_nothing_stops_before_searching_by_model(
    store, capsys, synced_before, requests
):
    store.sell(many_pairs(25))
    if synced_before:
        cli.main(["sync"])
    capsys.readouterr()
    sent = len(store.requests)
    answer_empty(store, "lookup_catalog", "search_catalog")

    assert cli.main(["sync"]) == 1

    assert len(store.requests) - sent == requests
    out = capsys.readouterr().out
    assert "sync INCOMPLETE" in out
    assert "stored by this sync: 0\nmissing from this sync: 25\n" in out
    assert run_statuses()[-1] == "failed"


def test_a_store_whose_every_pair_is_unusable_is_not_searched(store):
    pairs = many_pairs(25)
    store.sell(pairs)
    cli.main(["sync"])
    sent = len(store.requests)
    spoil(store, pairs, ("variants",), [])

    assert cli.main(["sync"]) == 1

    assert len(store.requests) - sent == 5  # 2 sitemap files and 3 lookups
    assert run_statuses() == ["complete", "failed"]


@pytest.mark.parametrize(
    ("answered", "code", "status"),
    [(1, 1, "failed"), (2, 0, "complete")],
    ids=["9 of 10 missing", "8 of 10 missing"],
)
def test_the_sync_fails_from_nine_pairs_in_ten_missing(store, answered, code, status):
    pairs = many_pairs(10)
    store.sell(pairs)
    store.catalog = pairs[:answered]

    assert cli.main(["sync"]) == code

    assert run_statuses() == [status]


def test_products_the_store_recreated_are_all_found_again(store, capsys):
    store.sell(many_pairs(25))
    cli.main(["sync"])
    store.sell([Pair(pair.id + 100, pair.title) for pair in many_pairs(25)])
    capsys.readouterr()

    assert cli.main(["sync"]) == 0

    assert "stored by this sync: 25\nmissing from this sync: 0\n" in capsys.readouterr().out


def test_empty_searches_keep_what_the_lookups_bring_but_fail_the_sync(store, capsys):
    pairs = many_pairs(36)
    store.sell(pairs[:25])
    cli.main(["sync"])
    store.sell(pairs)
    capsys.readouterr()
    answer_empty(store, "search_catalog")

    assert cli.main(["sync"]) == 1

    assert "stored by this sync: 25\nmissing from this sync: 11\n" in capsys.readouterr().out
    assert run_statuses() == ["complete", "failed"]


@pytest.mark.parametrize(
    ("path", "value", "reason"),
    [
        (("variants",), [], "no sizes"),
        (("url",), "https://melleruruguay.com/\ud800", "UnicodeEncodeError("),  # fails in SQLite
    ],
    ids=["unreadable", "unsaveable"],
)
def test_a_renamed_pair_with_an_unusable_answer_is_never_gone(store, capsys, path, value, reason):
    departed = Pair(3, "Lentes de Sol - Trona Black")
    store.sell([ZURVO, BRIO, departed])
    cli.main(["sync"])
    before = [dict(row) for row in rows("SELECT * FROM products") if row["id"] == BRIO.gid]
    renamed = Pair(BRIO.id, "Lentes de Sol - Nilo Blue")
    store.sell([ZURVO, renamed])
    spoil(store, [renamed], path, value)

    def synced() -> str:
        capsys.readouterr()
        assert cli.main(["sync"]) == 0
        out = capsys.readouterr().out
        assert f"missing from this sync: 1\n  {renamed.title}: {reason}" in out
        assert f"  {BRIO.title}\n" not in out
        return out

    held = f"not certain to be gone: 1\n  {departed.title}\n"
    assert "gone since the previous sync: 0\n" + "not in the sitemap, but " + held in synced()
    age_runs(3)
    assert f"gone since the previous sync: 1\n  {departed.title}\n" in synced()
    last = synced()
    assert "gone since the previous sync: 0\n" in last
    assert "not certain" not in last

    found = rows(f"SELECT product_id FROM listings WHERE handle = '{renamed.handle}'")
    assert [row["product_id"] for row in found] == [None] * 3
    assert [dict(row) for row in rows("SELECT * FROM products") if row["id"] == BRIO.gid] == before


def test_a_rejected_answer_about_a_stored_pair_is_named(store, capsys):
    store.sell([Pair(1, ZURVO.title, stock={"S": True})])
    cli.main(["sync"])
    store.sell([Pair(1, ZURVO.title, stock={"S": True, "L": False})])
    # The lookup answers the old size only. The search for the new one answers both.
    store.alter = lambda answer: (
        put(answer, ("variants", 1, "price", "amount"), 2768.0)
        if len(answer["variants"]) == 2
        else answer
    )
    searches = len(store.calls("search_catalog"))

    for _ in range(2):
        capsys.readouterr()
        assert cli.main(["sync"]) == 0

        out = capsys.readouterr().out
        assert "stored by this sync: 1\nmissing from this sync: 0\n" in out
        assert "sizes without stock data: 1\n" in out
        assert (
            f"stored, but with a rejected answer: 1\n  {ZURVO.title}: "
            "price 2768.0 is not a whole number of cents\n" in out
        )

    assert len(store.calls("search_catalog")) - searches == 2  # one in each sync


def test_a_stored_pair_keeps_its_search_for_a_new_size_after_a_rejected_answer(store, capsys):
    title = "Lentes de Sol - Zurvo Olive Havana"  # two broad searches find it
    store.sell([Pair(99, title, stock={"S": True})])
    cli.main(["sync"])
    grown = Pair(99, title, stock={"S": True, "L": False})
    store.sell([*many_pairs(11), grown])
    searched: list[str] = []

    def short_then_broken(answer):
        if answer["id"] != grown.gid or "tags" not in answer:  # only searches return tags
            return answer
        searched.append(answer["id"])
        if len(searched) == 1:
            return put(answer, ("variants",), answer["variants"][:1])
        return put(answer, ("variants",), []) if len(searched) == 2 else answer

    store.alter = short_then_broken
    capsys.readouterr()

    assert cli.main(["sync"]) == 0

    found = rows(
        "SELECT label FROM variants v JOIN observations o ON o.variant_id = v.id "
        f"WHERE o.run_id = 2 AND v.product_id = '{grown.gid}' ORDER BY label"
    )
    assert [row["label"] for row in found] == ["L", "S"]
    assert f"with a rejected answer: 1\n  {title}: no sizes\n" in capsys.readouterr().out
