"""Main entry point for Aegis CLI."""

from __future__ import annotations

import sys


def main(args: list[str] | None = None) -> int:
    """Run Aegis CLI."""
    if args is None:
        args = sys.argv[1:]
    return 0


if __name__ == "__main__":
    sys.exit(main())
