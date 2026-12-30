"""`meller` command line: browse Meller Uruguay's sunglasses by size, shape and colour."""

import argparse
import sqlite3
import sys
from collections import Counter
from collections.abc import Sequence
from importlib.metadata import version

from logger import get_logger, init_logging

from .db import connect, db_path
from .http import Client, RefusedError, SourceError
from .presence import FALL_WAIT, Doubt, Held
from .sync import Summary, sync

log = get_logger("meller")

_EXIT_ERROR = 1
_EXIT_REFUSED = 3


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    # stderr: stdout carries the results and must stay clean.
    init_logging(stream=sys.stderr)
    try:
        return args.run(args)
    except SourceError as error:
        return _report(error)
    except sqlite3.Error as error:
        log.error("database error: %s", error)
    return _EXIT_ERROR


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="meller", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('meller-cli')}")
    commands = parser.add_subparsers(required=True, metavar="COMMAND")
    sync_ = commands.add_parser("sync", help="download the sunglasses into the local database")
    sync_.set_defaults(run=_sync)
    return parser


def _sync(_args: argparse.Namespace) -> int:
    summary = sync(Client(), connect(db_path()))
    _print_summary(summary)
    return _report(summary.stopped_by) if summary.stopped_by else 0


def _report(error: SourceError) -> int:
    if isinstance(error, RefusedError):
        log.error("the store refused the request: %s. Wait before trying again.", error)
        return _EXIT_REFUSED
    log.error("could not read the store: %s", error)
    return _EXIT_ERROR


def _print_summary(summary: Summary) -> None:
    state = "INCOMPLETE" if summary.stopped_by else "complete"
    shapes = [f"{title}: {text or 'not stated'}" for title, text in summary.unknown_shapes]
    missing = [f"{title}: {why}" if why else title for title, why in summary.missing]
    print(f"sync {state}, {summary.requests} requests")
    print(f"sunglasses in the sitemap: {summary.listed}")
    print(f"stored by this sync: {summary.fetched}")
    _print_names("missing from this sync", missing)
    _print_names("gone since the previous sync", summary.gone)
    if summary.held:
        titles = [pair.title for pair in summary.held]
        _print_names("not in the sitemap, but not certain to be gone", titles)
        _warn_of_falls(summary.held)
    if summary.retitled:
        renamed = [f"{old} -> {new}" for old, new in summary.retitled]
        _print_names("no longer titled as sunglasses, still listed", renamed)
    _print_names("unknown shape", shapes)
    if summary.unseen_sizes:
        _print_names("sizes without stock data", summary.unseen_sizes)
    if summary.rejected_stored:
        stored = [f"{title}: {why}" for title, why in summary.rejected_stored]
        _print_names("stored, but with a rejected answer", stored)
    if summary.untitled:
        _print_names("products without a title, not classified", summary.untitled)


def _warn_of_falls(held: Sequence[Held]) -> None:
    falls = Counter(pair.since for pair in held if pair.doubt is Doubt.FALL)
    for since, count in sorted(falls.items()):
        log.warning(
            "%d pairs that left the sitemap at once on %s are not marked as gone: so large a "
            "fall is suspicious. A sync from %s on can confirm it.",
            count,
            f"{since.astimezone():%Y-%m-%d}",
            f"{(since + FALL_WAIT).astimezone():%Y-%m-%d %H:%M}",
        )


def _print_names(label: str, names: Sequence[str]) -> None:
    print(f"{label}: {len(names)}")
    for name in names:
        print(f"  {name}")
