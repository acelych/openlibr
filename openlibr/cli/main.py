"""Minimal runnable entry point; business commands are not implemented."""

from argparse import ArgumentParser
from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    parser = ArgumentParser(
        prog="openlibr",
        description="OpenLibr skeleton; business commands are not implemented yet.",
    )
    parser.parse_args(argv)
    parser.print_help()
    return 0
