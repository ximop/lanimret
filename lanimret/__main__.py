"""CLI entry point for running Lanimret (`python3 -m lanimret`)."""

from __future__ import annotations

import argparse
import os
import sys

from lanimret.ui.app import LanimretApp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lanimret",
        description="Lanimret — A notebook-style terminal for Linux (GTK4 / Libadwaita).",
    )
    parser.add_argument(
        "directory",
        nargs="?",
        default=None,
        help="Optional starting directory for the shell session.",
    )
    args, remaining = parser.parse_known_args(argv)

    start_dir = os.path.abspath(args.directory) if args.directory else os.getcwd()
    app = LanimretApp(initial_cwd=start_dir)
    return app.run([sys.argv[0], *remaining])


if __name__ == "__main__":
    raise SystemExit(main())
