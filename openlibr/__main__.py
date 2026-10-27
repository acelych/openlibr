"""Run the command-line entry point without installing the package."""

from .cli.main import main

if __name__ == "__main__":
    raise SystemExit(main())
