"""`meller` command line: browse Meller Uruguay's sunglasses by size, shape and colour."""

import argparse
from collections.abc import Sequence
from importlib.metadata import version


def main(argv: Sequence[str] | None = None) -> int:
    _parser().parse_args(argv)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="meller", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('meller-cli')}")
    return parser
