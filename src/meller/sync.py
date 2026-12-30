"""One sync: list the sunglasses in the sitemap, then fetch each pair's current data.

The API cannot look a product up by its URL, only by id, and the sitemap has no ids. So a pair is
first found by searching, and looked up by its stored id from then on.
"""

import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from logger import get_logger

from . import db, presence
from .catalog import LOOKUP_LIMIT, MAX_REASON, Answer, lookup, search
from .http import Client, RefusedError, SourceError
from .sitemap import Listing, fetch_sitemap
from .specs import parse_specs

log = get_logger("meller")

# Together these reach most of the catalog in few requests; one search returns 200 pairs at most.
BROAD_QUERIES = (
    "olive",
    "aviador",
    "tigris",
    "havana",
    "rectangular",
    "carbon",
    "hombre cuadrado",
    "redondo",
    "ovalado",
    "nuevos",
)
_MODEL_SEARCH_LIMIT = 20  # the largest model has 18 pairs
# With this share of the pairs still missing, searching on model by model would only get the store
# to refuse, and the sync is not complete. A judgement, taken over the whole run: one empty answer
# is normal, and how much of the catalog the broad searches reach is not known.
_NEARLY_ALL = 0.90


@dataclass(frozen=True, slots=True)
class Summary:
    listed: int
    fetched: int
    missing: list[tuple[str, str | None]]  # title, and why it was rejected if it was
    rejected_stored: list[tuple[str, str]]  # title and reason: another answer for it was stored
    gone: list[str]
    held: list[presence.Held]  # not in the sitemap, but not certain to be gone
    retitled: list[tuple[str, str]]  # old and new title, no longer titled as sunglasses
    unknown_shapes: list[tuple[str, str | None]]
    unseen_sizes: list[str]  # sizes the store lists whose stock did not come
    untitled: list[str]
    requests: int
    stopped_by: SourceError | None  # None: the sync is complete


def sync(client: Client, connection: sqlite3.Connection) -> Summary:
    """Raises SourceError, storing nothing, when the sitemap cannot be read in full. After that,
    a stop keeps what was fetched and is reported in the summary."""
    entries = fetch_sitemap(client)
    # On the titles as they are now: the pairs listed before would hide a sitemap that names none.
    if not any(presence.is_sunglasses(entry.title) for entry in entries):
        raise SourceError("the product sitemap lists no sunglasses")
    sitemap = presence.classify(entries, db.last_titles(connection))
    listings = sitemap.listings
    log.info("sitemap: %d sunglasses", len(listings))
    run_id = db.start_run(connection, listings)
    run = _Run(client, connection, run_id, listings)
    stopped_by: SourceError | None = None
    try:
        run.fetch_all()
        db.end_run(connection, run_id, db.RunStatus.COMPLETE)
    except SourceError as error:
        refused = isinstance(error, RefusedError)
        status = db.RunStatus.BLOCKED if refused else db.RunStatus.FAILED
        db.end_run(connection, run_id, status, str(error))
        stopped_by = error
    report = presence.replay(db.history(connection), run.rejected_ids)
    return Summary(
        listed=len(listings),
        fetched=db.count_fetched(connection, run_id),
        missing=[
            (listing.title, run.rejection(listing.handle))
            for listing in db.missing(connection, run_id)
        ],
        rejected_stored=run.rejected_though_stored(),
        gone=report.gone,
        held=report.held,
        retitled=sitemap.retitled,
        unknown_shapes=db.unknown_shapes(connection, run_id),
        unseen_sizes=run.unseen_sizes(),
        untitled=sitemap.untitled,
        requests=client.requests_sent,
        stopped_by=stopped_by,
    )


class _Run:
    def __init__(
        self,
        client: Client,
        connection: sqlite3.Connection,
        run_id: int,
        listings: Sequence[Listing],
    ) -> None:
        self._client = client
        self._connection = connection
        self._run_id = run_id
        self._listings = {listing.handle: listing for listing in listings}
        self._sizes_listed: dict[str, set[str]] = {}
        self._sizes_seen: dict[str, set[str]] = {}
        self._rejected: dict[str, str] = {}  # reason, by handle
        self.rejected_ids: set[str] = set()  # of the listed pairs, when the answer had one

    def fetch_all(self) -> None:
        known = db.known_ids(self._connection)
        searched = self._search_for([p for p in self._pending() if p.handle not in known])

        pending = {pair.handle for pair in self._pending()}
        batches = list(_id_batches(ids for handle, ids in known.items() if handle in pending))
        for number, ids in enumerate(batches, start=1):
            self._store(lookup(self._client, ids))
            log.info("lookup %d / %d", number, len(batches))

        # A stored id that no longer answers (the store may have recreated the product), or a
        # size added since the last sync, whose id only a search tells.
        if searched:
            searched = self._search_for([p for p in self._unfinished() if p.handle in known])

        if not searched or self._nearly_all_missing():
            raise SourceError(
                f"{len(self._pending())} of {len(self._listings)} pairs are still missing"
                + ("" if searched else ", and the searches stopped early")
            )

    def rejection(self, handle: str) -> str | None:
        return self._rejected.get(handle)

    def rejected_though_stored(self) -> list[tuple[str, str]]:
        pending = {pair.handle for pair in self._pending()}
        return sorted(
            (self._listings[handle].title, reason)
            for handle, reason in self._rejected.items()
            if handle not in pending
        )

    def unseen_sizes(self) -> list[str]:
        return [
            f"{self._listings[handle].title} ({label})"
            for handle, listed in sorted(self._sizes_listed.items())
            for label in sorted(listed - self._sizes_seen[handle], key=str)  # one can be null
        ]

    def _search_for(self, wanted: Sequence[Listing]) -> bool:
        """False: so much was missing after the broad searches that none by model was made."""
        if len({_model(pair) for pair in wanted}) > len(BROAD_QUERIES):
            for query in BROAD_QUERIES:
                self._search(query)
            if self._nearly_all_missing():
                return False
        handles = {pair.handle for pair in wanted}
        for model in sorted({_model(pair) for pair in wanted}):
            # Checked each time: a search also returns pairs of other models.
            if any(_model(pair) == model for pair in self._unfinished() if pair.handle in handles):
                self._search(model, _MODEL_SEARCH_LIMIT, max_pages=1)
        return True

    def _nearly_all_missing(self) -> bool:
        return len(self._pending()) / len(self._listings) >= _NEARLY_ALL

    def _search(self, query: str, limit: int | None = None, max_pages: int | None = None) -> None:
        pages = search(self._client, query, limit) if limit else search(self._client, query)
        for number, answer in enumerate(pages, start=1):
            self._store(answer)
            log.info("search '%s': %d pairs left", query, len(self._pending()))
            if number == max_pages:
                return

    def _store(self, answer: Answer) -> None:
        """The sitemap decides what belongs here: searches also return frames and other pairs.

        Each pair is judged alone: one that cannot be read or saved is rejected, stays missing
        and does not stop the sync.
        """
        for rejected in answer.rejected:
            if rejected.handle is None:
                log.warning("rejected a product without a readable handle: %s", rejected.reason)
            elif rejected.handle in self._listings:
                self._reject(rejected.handle, rejected.id, rejected.reason)
        for product in answer.products:
            if product.handle not in self._listings:
                continue
            try:
                # Built before saving: an unhashable size label rejects the pair, unsaved.
                seen = {variant.label for variant in product.variants if variant.label}
                listed = set(product.size_labels)
                db.store_product(self._connection, self._run_id, product)
            except (
                TypeError,
                OverflowError,  # an integer too large for SQLite
                UnicodeEncodeError,  # a lone surrogate
                sqlite3.IntegrityError,
                sqlite3.ProgrammingError,
            ) as error:
                # Cut short: a UnicodeEncodeError carries the whole text it failed on.
                self._reject(product.handle, product.id, repr(error)[:MAX_REASON])
                continue
            # Seen first: unseen_sizes() reads it for every handle in _sizes_listed.
            self._sizes_seen.setdefault(product.handle, set()).update(seen)
            self._sizes_listed.setdefault(product.handle, set()).update(listed)

    def _reject(self, handle: str, product_id: object, reason: str) -> None:
        self._rejected[handle] = reason
        if isinstance(product_id, str):  # the id itself can be what could not be saved
            self.rejected_ids.add(product_id)

    def _pending(self) -> list[Listing]:
        return db.missing(self._connection, self._run_id)

    def _unfinished(self) -> list[Listing]:
        """The pairs to search for: those not fetched, and those with a listed size that did not
        come. One not fetched whose answer was rejected is left out: the store did answer for it.
        """
        lacking = [
            self._listings[handle]
            for handle, listed in self._sizes_listed.items()
            if listed - self._sizes_seen[handle]
        ]
        return [pair for pair in self._pending() if pair.handle not in self._rejected] + lacking


def _model(pair: Listing) -> str:
    return parse_specs(pair.title, "").model.lower()


def _id_batches(ids_by_pair: Iterable[list[str]]) -> Iterator[list[str]]:
    """Never splits a pair: with half its sizes a pair would count as fetched if the sync stops."""
    batch: list[str] = []
    for ids in ids_by_pair:
        if batch and len(batch) + len(ids) > LOOKUP_LIMIT:
            yield batch
            batch = []
        batch += ids[:LOOKUP_LIMIT]
    if batch:
        yield batch
