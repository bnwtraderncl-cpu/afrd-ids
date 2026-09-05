"""A diagnostic entry point. Deliberately not a production interface.

    python -m afrd_ids check              # what the two checks say right now
    python -m afrd_ids mint MARKET_STRUCTURE
    python -m afrd_ids mint BRIEF

`check` mints nothing. `mint` prints an id to stdout and its warnings to stderr,
which is enough to smoke-test a real host without importing anything. There is no
scheduling here, no server, and nothing that writes.
"""

from __future__ import annotations

import sys

from .clock import check_clock
from .mint import BRIEF_PREFIX, OrderingGuardError, mint_artifact_id, mint_brief_id
from .vault import scan_vault


def _check() -> int:
    scan = scan_vault()
    print("vault scan : %d markdown file(s), %d bytes read, %d id claim(s)"
          % (scan.files_scanned, scan.bytes_read, scan.ids_found))
    if scan.latest is None:
        print("high-water : none -- the ordering guard has nothing to compare against")
    else:
        print("high-water : %s  (%s: %s)"
              % (scan.latest.id, scan.latest.source, scan.latest.key))
    clock = check_clock()
    print("clock      : [%s] %s" % (clock.status, clock.message))
    return 0


def _mint(producer: str) -> int:
    try:
        minted = (
            mint_brief_id()
            if producer.upper() == BRIEF_PREFIX
            else mint_artifact_id(producer)
        )
    except OrderingGuardError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(minted)
    for w in minted.warnings:
        print("WARNING: %s" % w, file=sys.stderr)
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] == "check":
        return _check()
    if argv[0] == "mint" and len(argv) == 2:
        return _mint(argv[1])
    print(__doc__, file=sys.stderr)
    return 64


if __name__ == "__main__":
    raise SystemExit(main())
