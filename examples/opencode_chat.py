"""Use the same Config-driven entry point as the installed command.

Run python -m examples.opencode_chat --help for chat options. An optional
--config FILE selects the OpenLibr JSON file. Product overrides use the generic
--harness-option NAME=JSON mechanism, such as configFile=/path/opencode.jsonc.
"""

import sys
from argparse import ArgumentParser

from openlibr.cli.main import main as openlibr_main


def main() -> int:
    parser = ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--config")
    selected, arguments = parser.parse_known_args(sys.argv[1:])
    global_arguments = ["--config", selected.config] if selected.config is not None else []
    return openlibr_main([*global_arguments, "chat", *arguments])


if __name__ == "__main__":
    raise SystemExit(main())
