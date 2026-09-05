"""afrd_ids -- the one place an AFRD `artifact_id` or `brief_ref` is derived.

    from afrd_ids import mint_artifact_id, mint_brief_id

    aid = mint_artifact_id("market_structure")   # MARKET_STRUCTURE-20260905T013000Z
    bid = mint_brief_id()                        # BRIEF-20260905T013000Z

    for w in aid.warnings:                       # rule 13: surface these
        print(w)

The format is `frontmatter_schema.md`'s. The clock is UTC and is read in exactly
one place. Two checks run on every mint: an ordering guard against the ids
already in the vault, and a cross-check of the system clock against the broker
offset evidence the market-data harvester already records.

This package READS the vault and READS the harvester's database. It writes to
neither.
"""

from .clock import ClockCheck, check_clock
from .format import (
    BRIEF_PREFIX,
    ID_RE,
    LEGACY_STAMP_FORMAT,
    STAMP_FORMAT,
    IdFormatError,
    format_stamp,
    normalise_producer,
    parse_id,
    parse_stamp,
)
from .mint import (
    ArtifactId,
    DuplicateIdError,
    OrderingGuardError,
    mint_artifact_id,
    mint_brief_id,
)
from .vault import ExistingId, ScanResult, latest_existing_id, scan_vault

__all__ = [
    "mint_artifact_id",
    "mint_brief_id",
    "ArtifactId",
    "OrderingGuardError",
    "DuplicateIdError",
    "IdFormatError",
    "ClockCheck",
    "check_clock",
    "ExistingId",
    "ScanResult",
    "scan_vault",
    "latest_existing_id",
    "parse_id",
    "parse_stamp",
    "format_stamp",
    "normalise_producer",
    "STAMP_FORMAT",
    "LEGACY_STAMP_FORMAT",
    "ID_RE",
    "BRIEF_PREFIX",
]
