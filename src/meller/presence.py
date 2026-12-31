"""Which pairs the store lists, and which have left it.

Plain functions over the sitemap and the saved syncs: no network, no database. Nothing about a
departure is saved: it is worked out again from every sync, so a doubt is never forgotten.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from operator import attrgetter

from .sitemap import Listing

# A fall is suspicious when this many pairs, and this share of the previous sync's, leave at once.
FALL_PAIRS = 10
FALL_SHARE = 0.10
FALL_WAIT = timedelta(days=3)  # how long a doubt lasts before a sync may settle it

_SUNGLASSES_PREFIX = "lentes de sol"


@dataclass(frozen=True, slots=True)
class Classified:
    listings: list[Listing]
    retitled: list[tuple[str, str]]  # old and new title of a pair no longer titled as sunglasses
    untitled: list[str]  # handles never listed before, so their category cannot be decided


@dataclass(frozen=True, slots=True)
class Listed:
    handle: str
    title: str
    product_id: str | None  # None: that sync did not fetch it


@dataclass(frozen=True, slots=True)
class Run:
    started_at: datetime
    killed: bool  # it printed no summary, so nothing is ever compared with it
    complete: bool  # every pair was asked for
    listings: Sequence[Listed]


class Doubt(StrEnum):
    FALL = "fall"  # it left together with too many others
    IDENTITY = "identity"  # a new pair without an id may be this one under another name


@dataclass(frozen=True, slots=True)
class Held:
    """A pair that is not in the sitemap, but is not certain to be gone."""

    title: str
    doubt: Doubt
    since: datetime  # the first sync, not killed, that did not list it


@dataclass(frozen=True, slots=True)
class Report:
    gone: list[str]  # titles, each reported by one sync only
    held: list[Held]
    new: list[str]  # one without an id yet may still be a renamed pair


@dataclass(frozen=True, slots=True)
class _Known:
    handle: str
    title: str
    product_id: str | None
    first_seen: int  # number of the run


@dataclass(frozen=True, slots=True)
class _Absent:
    pair: _Known
    number: int  # the first run, not killed, that did not list it
    since: datetime
    fell: bool  # as part of a suspicious fall


def is_sunglasses(title: str) -> bool:
    return title.lower().startswith(_SUNGLASSES_PREFIX)


def classify(entries: Iterable[Listing], last_titles: Mapping[str, str]) -> Classified:
    """The pairs a sitemap lists: every product titled as sunglasses, and every one listed
    before, whatever its title says now."""

    def rank(title: str) -> int:
        return 2 if is_sunglasses(title) else int(bool(title))

    titles: dict[str, str] = {}
    for entry in entries:
        # A handle can appear twice: a sunglasses title wins, then any title.
        if rank(entry.title) >= rank(titles.get(entry.handle, "")):
            titles[entry.handle] = entry.title

    listings: list[Listing] = []
    retitled: list[tuple[str, str]] = []
    untitled: list[str] = []
    for handle, title in titles.items():
        before = last_titles.get(handle)
        if before is not None:
            listings.append(Listing(handle, title or before))
            if title and is_sunglasses(before) and not is_sunglasses(title):
                retitled.append((before, title))
        elif is_sunglasses(title):
            listings.append(Listing(handle, title))
        elif not title:
            untitled.append(handle)
    return Classified(listings, retitled, untitled)


def replay(runs: Iterable[Run], answered: AbstractSet[str] = frozenset()) -> Report:
    """What the latest run that was not killed has to report, after going through every run.

    Each is compared with the run before it that was not killed. A killed one only leaves the
    product ids it fetched, which help recognise a renamed pair.

    A pair whose id is in `answered` is left out of the report: the store still answered for it
    in this sync, under whatever name, with an answer too broken to store.
    """
    report = Report([], [], [])
    present: list[_Known] = []
    absent: list[_Absent] = []
    killed_ids: dict[str, str] = {}  # by handle, fetched since the last run that was not killed
    for number, run in enumerate(runs):
        if run.killed:
            killed_ids |= {p.handle: p.product_id for p in run.listings if p.product_id}
            continue
        # An id from a killed run is newer than a known one, and older than one this run fetched.
        present = [_identified(pair, killed_ids) for pair in present]
        absent = [replace(a, pair=_identified(a.pair, killed_ids)) for a in absent]
        listings = [
            replace(p, product_id=p.product_id or killed_ids.get(p.handle)) for p in run.listings
        ]
        killed_ids = {}

        now_present = _listed_by(listings, number, present + [a.pair for a in absent])
        listed = _matcher(now_present)
        left = [pair for pair in present if not listed(pair)]
        fell = len(left) >= FALL_PAIRS and len(left) / len(present) >= FALL_SHARE
        absent = [a for a in absent if not listed(a.pair)]
        absent += [_Absent(pair, number, run.started_at, fell) for pair in left]
        present = now_present

        # The newest run that brought a pair whose id is still unknown.
        unidentified = max((p.first_seen for p in present if p.product_id is None), default=-1)
        doubts = [(a, _doubt(a, unidentified, run)) for a in absent]
        absent = [a for a, doubt in doubts if doubt]
        shown = [(a, doubt) for a, doubt in doubts if a.pair.product_id not in answered]
        report = Report(
            gone=sorted(a.pair.title for a, doubt in shown if not doubt),
            held=sorted(
                (Held(a.pair.title, doubt, a.since) for a, doubt in shown if doubt),
                key=attrgetter("title"),
            ),
            new=sorted(p.title for p in present if p.first_seen == number),
        )
    return report


def _identified(pair: _Known, ids: Mapping[str, str]) -> _Known:
    return replace(pair, product_id=ids.get(pair.handle, pair.product_id))


def _listed_by(listings: Sequence[Listed], number: int, known: list[_Known]) -> list[_Known]:
    """A run's pairs, each with what was known about it."""
    by_id = {pair.product_id: pair for pair in known if pair.product_id}
    by_handle = {pair.handle: pair for pair in known}
    listed_handles = {listing.handle for listing in listings}
    by_title = {pair.title: pair for pair in known if pair.handle not in listed_handles}
    pairs: list[_Known] = []
    for listing in listings:
        before = (
            by_id.get(listing.product_id)
            or by_handle.get(listing.handle)
            or by_title.get(listing.title)
            or _Known(listing.handle, listing.title, None, number)
        )
        pairs.append(
            replace(
                before,
                handle=listing.handle,
                title=listing.title,
                product_id=listing.product_id or before.product_id,
            )
        )
    return pairs


def _matcher(present: list[_Known]) -> Callable[[_Known], bool]:
    """Whether a known pair is still listed: by its handle, its title or its product id."""
    handles = {pair.handle for pair in present}
    titles = {pair.title for pair in present}
    ids = {pair.product_id for pair in present if pair.product_id}
    return lambda pair: pair.handle in handles or pair.title in titles or pair.product_id in ids


def _doubt(absent: _Absent, unidentified: int, run: Run) -> Doubt | None:
    waited = run.started_at - absent.since >= FALL_WAIT
    if absent.fell and not waited:
        return Doubt.FALL
    # A pair that turned up once this one was no longer listed may be this one.
    if unidentified >= absent.number and not (run.complete and waited):
        return Doubt.IDENTITY
    return None
