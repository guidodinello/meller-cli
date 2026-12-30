"""The rules on what is listed and what has left, over made-up sitemaps and syncs."""

from datetime import UTC, datetime, timedelta

import pytest

from meller.presence import Doubt, Listed, Report, Run, classify, replay
from meller.sitemap import Listing

START = datetime(2030, 1, 1, tzinfo=UTC)
ZURVO = "Lentes de Sol - Zurvo"


def pairs(*numbers: int, fetched: bool = True) -> list[Listed]:
    return [
        Listed(f"pair-{n}", f"Lentes de Sol - Pair {n:03}", f"id-{n}" if fetched else None)
        for n in numbers
    ]


def first(count: int) -> list[Listed]:
    return pairs(*range(1, count + 1))


def titles(*numbers: int) -> list[str]:
    return [pair.title for pair in pairs(*numbers)]


def run(listings: list[Listed], day: int = 0, *, killed=False, complete=True) -> Run:
    return Run(START + timedelta(days=day), killed, complete and not killed, listings)


def held(report: Report) -> list[str]:
    return [pair.title for pair in report.held]


def test_the_title_decides_what_is_sunglasses_not_the_handle():
    entries = [
        Listing("zurvo-black", "LENTES DE SOL - Zurvo"),
        Listing("lentes-de-sol-brio", "Lentes Blueblocker - Brio"),
        Listing("nilo", "Armazón de Receta - Nilo"),
    ]
    assert classify(entries, {}).listings == [entries[0]]


def test_only_a_product_without_a_title_that_was_never_listed_is_reported():
    sitemap = classify([Listing("zurvo", ""), Listing("mystery", "")], {"zurvo": ZURVO})
    assert sitemap.listings == [Listing("zurvo", ZURVO)]
    assert (sitemap.untitled, sitemap.retitled) == (["mystery"], [])


def test_a_pair_listed_before_stays_listed_whatever_its_title_says():
    sitemap = classify([Listing("zurvo", "Gafas de Sol - Zurvo")], {"zurvo": ZURVO})
    assert sitemap.listings == [Listing("zurvo", "Gafas de Sol - Zurvo")]
    assert sitemap.retitled == [(ZURVO, "Gafas de Sol - Zurvo")]


@pytest.mark.parametrize("other", ["", "Gafas de Sol - Zurvo"])
def test_of_a_handle_listed_twice_the_sunglasses_title_wins(other):
    entries = [Listing("zurvo", ZURVO), Listing("zurvo", other)]
    for ordered in (entries, entries[::-1]):
        sitemap = classify(ordered, {})
        assert (sitemap.listings, sitemap.untitled) == ([entries[0]], [])


@pytest.mark.parametrize(
    ("total", "leaving", "suspicious"),
    [(20, 9, False), (20, 10, True), (101, 10, False), (100, 10, True)],
    ids=["9 pairs", "10 pairs", "under 10%", "exactly 10%"],
)
def test_a_fall_is_suspicious_from_10_pairs_and_10_percent(total, leaving, suspicious):
    report = replay([run(first(total)), run(first(total - leaving))])
    assert (len(report.held), len(report.gone)) == ((leaving, 0) if suspicious else (0, leaving))


def test_a_fall_that_recovers_leaves_nothing_gone_or_new():
    report = replay([run(first(25)), run(first(10)), run(first(25))])
    assert report == Report(gone=[], held=[], new=[])


def test_a_pair_still_absent_after_the_rest_of_a_fall_came_back_is_gone():
    history = [run(first(25)), run(first(10)), run(first(24), day=1)]
    assert held(replay(history)) == titles(25)

    report = replay([*history, run(first(24), day=3)])

    assert (report.gone, report.held, report.new) == (titles(25), [], [])


def test_a_lasting_fall_is_held_then_gone_once_after_three_days():
    history = [run(first(25)), run(first(10)), run(first(10))]
    assert [pair.doubt for pair in replay(history).held] == [Doubt.FALL] * 15
    assert held(replay([*history, run(first(10), day=2)])) == titles(*range(11, 26))

    history.append(run(first(10), day=3))

    assert replay(history).gone == titles(*range(11, 26))
    assert replay([*history, run(first(10), day=4)]).gone == []


def test_an_ordinary_departure_during_a_held_fall_is_reported_at_once():
    report = replay([run(first(25)), run(first(10)), run(first(9))])
    assert (report.gone, len(report.held)) == (titles(10), 15)


def test_a_pair_first_seen_during_a_fall_that_then_leaves_is_reported():
    history = [run(first(25)), run(first(10) + pairs(26)), run(first(10))]
    assert replay(history[:2]).new == titles(26)
    assert replay(history).gone == titles(26)


def test_a_new_pair_the_store_never_returns_delays_a_departure_without_blocking_it():
    lacking = pairs(1) + pairs(3, fetched=False)
    history = [run(first(2)), run(lacking), run(lacking, day=1)]
    assert [pair.doubt for pair in replay(history).held] == [Doubt.IDENTITY]
    assert held(replay([*history, run(lacking, day=3, complete=False)])) == titles(2)

    assert replay([*history, run(lacking, day=3)]).gone == titles(2)


def test_an_unfetched_pair_that_was_listed_before_the_departure_does_not_delay_it():
    lacking = pairs(1) + pairs(3, fetched=False)
    assert replay([run(lacking + pairs(2)), run(lacking)]).gone == titles(2)


def test_a_killed_run_settles_nothing_and_loses_nothing():
    history = [run(first(2)), run(pairs(1, 3), killed=True)]
    assert replay(history) == Report(gone=[], held=[], new=titles(1, 2))

    report = replay([*history, run(pairs(1, 3))])

    assert (report.gone, report.new) == (titles(2), titles(3))


def test_a_fall_first_seen_by_a_killed_run_is_still_a_fall():
    report = replay([run(first(25)), run(first(10), killed=True), run(first(10))])
    assert (report.gone, len(report.held)) == ([], 15)


def test_a_rename_resolved_after_a_killed_run_is_not_new():
    unfetched = Listed("nilo", "Lentes de Sol - Nilo", None)
    fetched = Listed("nilo", "Lentes de Sol - Nilo", "id-2")
    history = [
        run(first(2)),
        run(pairs(1) + [unfetched], killed=True),
        run(pairs(1) + [fetched]),
    ]
    assert replay(history) == Report(gone=[], held=[], new=[])


def test_a_pair_seen_only_by_a_killed_run_is_neither_new_nor_gone():
    report = replay([run(first(1)), run(first(2), killed=True), run(first(1))])
    assert report == Report(gone=[], held=[], new=[])


def test_an_id_fetched_by_a_killed_run_recognises_a_later_rename():
    history = [
        run(pairs(1, fetched=False), complete=False),
        run(pairs(1), killed=True),
        run([Listed("nilo", "Lentes de Sol - Nilo", "id-1")]),
    ]
    assert replay(history) == Report(gone=[], held=[], new=[])


def test_a_rename_fetched_only_by_a_killed_run_is_recognised():
    history = [
        run(first(2)),
        run(pairs(1) + [Listed("nilo", "Lentes de Sol - Nilo", "id-2")], killed=True),
        run(pairs(1) + [Listed("nilo", "Lentes de Sol - Nilo", None)], complete=False),
    ]
    assert replay(history) == Report(gone=[], held=[], new=[])


def test_a_pair_already_absent_learns_the_id_a_killed_run_fetched():
    history = [
        run(pairs(1) + pairs(2, fetched=False), complete=False),
        run(pairs(1) + pairs(3, fetched=False), complete=False),  # 2 is held: 3 may be it
        run(first(2), killed=True),
        run(pairs(1) + [Listed("nilo", "Lentes de Sol - Nilo", "id-2")]),
    ]
    assert replay(history) == Report(gone=titles(3), held=[], new=[])
