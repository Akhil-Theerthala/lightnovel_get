"""Run the lightnovel-get command with its Novelfull source on a local site."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from lightnovel_get.cli import main
from lightnovel_get.sources.novelfull import NovelfullSource


def run(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--site", required=True, metavar="URL")
    parser.add_argument("arguments", nargs="*", metavar="ARGUMENTS")
    args = parser.parse_args(argv)
    if not os.environ.get("LIGHTNOVEL_GET_HOME"):
        print("live_cli: set LIGHTNOVEL_GET_HOME to a library folder.", file=sys.stderr)
        return 2
    return main(
        args.arguments,
        make_sources=lambda fetcher: (NovelfullSource(fetcher, base_url=args.site),),
    )


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
