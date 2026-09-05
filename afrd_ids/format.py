"""The `artifact_id` / `brief_ref` format, and the only clock read in this package.

The format is `frontmatter_schema.md`'s, not one invented here:

    artifact_id: PRODUCER-YYYYMMDDTHHMMZ   (schema, research-note field table)
    brief_ref:   BRIEF-YYYYMMDDTHHMMZ      (schema rule 9)

Minute precision, no seconds, no counter, trailing literal `Z`.

WHY THE CLOCK READ IS HERE AND NOWHERE ELSE
-------------------------------------------
Schema rule 13 makes an `artifact_id` a claim about ordering against every other
artifact in the vault, resting entirely on the producing machine's clock. A
producer that reads its LOCAL clock and appends `Z` mints an id that is
well-formed and wrong, and no format rule can tell the two apart -- that is the
bug this package exists to remove.

So there is exactly one clock read in this package, `_now_utc()` below, and it is
`datetime.now(timezone.utc)`. There is no parameter anywhere in the public API
that accepts a time, a timezone, or a pre-formatted stamp. `tests/test_no_local_
time.py` asserts both of those facts against this source file, so the property is
checked rather than merely intended.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

# Schema: `PRODUCER-YYYYMMDDTHHMMZ`. strftime, not hand-assembled, so the shape
# below and the shape produced cannot drift apart.
STAMP_FORMAT = "%Y%m%dT%H%MZ"

# A producer prefix as the schema shows them: uppercase words joined by
# underscores -- MARKET_STRUCTURE, PATTERN_DISCOVERY, STATISTICIAN, MACRO. A
# hyphen is excluded deliberately: it is the separator, so a producer carrying
# one would produce an id that parses back as a different producer.
PRODUCER_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")

STAMP_RE = re.compile(r"^\d{8}T\d{4}Z$")

ID_RE = re.compile(r"^(?P<producer>[A-Z][A-Z0-9_]*)-(?P<stamp>\d{8}T\d{4}Z)$")

BRIEF_PREFIX = "BRIEF"


class IdFormatError(ValueError):
    """A producer name or id string that the schema does not permit."""


def _now_utc() -> datetime:
    """The one clock read in this package. UTC, always, from the system clock.

    Never `datetime.now()`, never `utcnow()` (naive, and deprecated), never
    `astimezone()`, never a caller-supplied instant. Rule 13: mint what the
    clock said. Doubt about the clock is declared separately -- see `clock.py`.
    """
    return datetime.now(timezone.utc)


def normalise_producer(producer: str) -> str:
    """Uppercase a producer prefix and reject anything the schema disallows.

    The schema says "producer prefix uppercased", so `market_structure` is
    accepted and upper-cased. Everything else is a hard error rather than a
    silent repair: an id is a permanent handle, and quietly stripping a bad
    character produces a handle nobody can predict from the producer's name.
    """
    if not isinstance(producer, str):
        raise IdFormatError(
            "producer must be a string, got %r" % type(producer).__name__
        )
    candidate = producer.strip().upper()
    if not candidate:
        raise IdFormatError("producer must not be empty")
    if not PRODUCER_RE.match(candidate):
        raise IdFormatError(
            "producer %r is not a valid prefix. The schema's producer prefixes are "
            "uppercase words joined by underscores (MARKET_STRUCTURE, "
            "PATTERN_DISCOVERY, STATISTICIAN, MACRO). A hyphen is not allowed: it "
            "separates the prefix from the timestamp." % producer
        )
    # frontmatter_schema.md: a ref carrying EXAMPLE immediately after its prefix
    # is an illustration, "deliberately malformed", and must never be minted.
    if candidate == "EXAMPLE" or candidate.startswith("EXAMPLE_"):
        raise IdFormatError(
            "producer %r would mint an id in the EXAMPLE illustration space, which "
            "the schema says must never be minted, cited or registered." % producer
        )
    return candidate


def format_stamp(moment: datetime) -> str:
    """Render an aware UTC datetime as `YYYYMMDDTHHMMZ`.

    Refuses a naive datetime and refuses a non-UTC one rather than converting.
    Converting would be the helpful-looking behaviour that hides exactly the bug
    this package exists to prevent: a caller who reaches here with a local time
    has a mistake upstream, and silently shifting it leaves nothing to notice.
    """
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise IdFormatError(
            "refusing to format a naive datetime as an id: it carries no zone, so "
            "there is no way to tell a UTC reading from a local one."
        )
    if moment.utcoffset().total_seconds() != 0:
        raise IdFormatError(
            "refusing to format a non-UTC datetime as an id: offset is %s. Ids are "
            "UTC (schema rule 13); a converted local time is indistinguishable from "
            "an observed UTC one once the `Z` is appended."
            % moment.utcoffset()
        )
    return moment.strftime(STAMP_FORMAT)


def parse_stamp(stamp: str) -> datetime:
    """`YYYYMMDDTHHMMZ` -> aware UTC datetime. Raises IdFormatError if it is not."""
    if not STAMP_RE.match(stamp or ""):
        raise IdFormatError("%r is not a `YYYYMMDDTHHMMZ` timestamp" % stamp)
    return datetime.strptime(stamp, STAMP_FORMAT).replace(tzinfo=timezone.utc)


def parse_id(value: str):
    """`PRODUCER-YYYYMMDDTHHMMZ` -> (producer, aware UTC datetime), or None.

    Returns None rather than raising, because its callers sweep files full of
    strings that are legitimately not ids -- illustrative `EXAMPLE` refs,
    `HYP-` slugs, literal `PRODUCER-YYYYMMDDTHHMMZ` placeholders in the schema.
    """
    if not isinstance(value, str):
        return None
    m = ID_RE.match(value.strip())
    if not m:
        return None
    try:
        return (m.group("producer"), parse_stamp(m.group("stamp")))
    except IdFormatError:
        return None
