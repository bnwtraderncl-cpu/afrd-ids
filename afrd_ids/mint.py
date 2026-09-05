"""Minting `artifact_id` and `brief_ref`, with the two safety checks.

This is the whole public surface. Producers call `mint_artifact_id` or
`mint_brief_id` and format nothing themselves.

Neither function takes a time, a timezone, or a pre-formatted stamp, and that is
the point rather than an omission -- see `format.py`.
"""

from __future__ import annotations

import logging

from .clock import ClockCheck, check_clock
from .format import BRIEF_PREFIX, _now_utc, format_stamp, normalise_producer, parse_id
from .vault import ExistingId, scan_vault

log = logging.getLogger("afrd_ids")


class OrderingGuardError(RuntimeError):
    """The id about to be minted would sort earlier than one already in the vault.

    Schema rule 13: the timestamp in an `artifact_id` is a claim that it orders
    correctly against every other artifact in the vault, and that claim is the
    entire reason timestamps were chosen over a counter. An id that breaks it is
    not a cosmetic problem to be logged, so this is raised and nothing is
    returned.

    Rule 13 also forbids the obvious "fix": the id must NOT be nudged forward to
    restore order. An adjusted id is indistinguishable from an observed one, so
    adjusting it destroys the only evidence that anything was wrong. Both ids are
    in the message so the operator can see the conflict and decide.
    """

    def __init__(self, candidate: str, existing: ExistingId):
        self.candidate = candidate
        self.existing = existing
        super().__init__(
            "ordering guard: the id about to be minted, %s, sorts EARLIER than "
            "%s, which already exists in the vault (%s: %s). Schema rule 13 makes "
            "the timestamp a claim about ordering against every other artifact, "
            "so this id must not be issued. The host clock is the first thing to "
            "check. Do NOT nudge the timestamp forward to make it fit: an "
            "adjusted id cannot be told from an observed one, and the adjustment "
            "would have to be recorded in the rule 13 adjustments table."
            % (candidate, existing.id, existing.source, existing.key)
        )


class ArtifactId(str):
    """The minted id.

    A `str` subclass, so it drops into frontmatter, f-strings and YAML exactly
    like the plain string the schema describes, while still carrying the checks
    that produced it. `warnings` is what the caller must surface under rule 13.
    """

    __slots__ = ("clock", "duplicate_of", "scan")

    def __new__(cls, value: str, clock: ClockCheck, duplicate_of=None, scan=None):
        self = super().__new__(cls, value)
        self.clock = clock
        self.duplicate_of = duplicate_of
        self.scan = scan
        return self

    @property
    def warnings(self) -> tuple:
        out = []
        if self.clock is not None and self.clock.warning:
            out.append(self.clock.warning)
        if self.duplicate_of is not None:
            out.append(
                "DUPLICATE ID: %s is already in the vault (%s). Ids are "
                "minute-precision and carry no counter, so two artifacts produced "
                "in the same minute collide. Rule 9 forbids resolving this with a "
                "suffix or a sequence; the remedy is to mint again in the next "
                "minute, or for the operator to decide the two are one artifact."
                % (str(self), self.duplicate_of.source)
            )
        return tuple(out)


def _mint(producer: str, vault_root, market_db, check_ordering, clock_kwargs):
    prefix = normalise_producer(producer)

    clock = check_clock(market_db=market_db, **(clock_kwargs or {}))

    # Rule 13: mint what the clock said. The clock is read here, after the
    # cross-check has been gathered and before anything can adjust it, and the
    # value is used exactly as read.
    candidate = "%s-%s" % (prefix, format_stamp(_now_utc()))

    scan = None
    duplicate_of = None
    if check_ordering:
        scan = scan_vault(vault_root)
        latest = scan.latest
        if latest is not None:
            moment = parse_id(candidate)[1]
            if moment < latest.moment:
                raise OrderingGuardError(candidate, latest)
            if moment == latest.moment:
                # Not an ordering failure: equal timestamps do not sort wrongly.
                # It is an identity failure, and rule 9 leaves no in-band way to
                # resolve it -- there is no counter and auto-suffixing is
                # explicitly forbidden. So it is surfaced, not raised.
                duplicate_of = latest

    minted = ArtifactId(candidate, clock, duplicate_of, scan)

    for text in minted.warnings:
        log.warning("%s: %s", candidate, text)
    if clock.status == "unavailable":
        log.info("%s: %s", candidate, clock.message)

    return minted


def mint_artifact_id(
    producer: str,
    *,
    vault_root=None,
    market_db=None,
    check_ordering: bool = True,
    clock_kwargs=None,
) -> ArtifactId:
    """Mint an `artifact_id`: `PRODUCER-YYYYMMDDTHHMMZ`.

        >>> mint_artifact_id("market_structure")
        'MARKET_STRUCTURE-20260905T0130Z'

    Raises `OrderingGuardError` if the id would sort earlier than one already in
    the vault. Returns a `str` whose `.warnings` the caller must surface.
    """
    return _mint(producer, vault_root, market_db, check_ordering, clock_kwargs)


def mint_brief_id(
    *,
    vault_root=None,
    market_db=None,
    check_ordering: bool = True,
    clock_kwargs=None,
) -> ArtifactId:
    """Mint a `brief_ref`: `BRIEF-YYYYMMDDTHHMMZ` (schema rule 9).

        >>> mint_brief_id()
        'BRIEF-20260905T0130Z'

    Rule 9: a re-scoped brief is a NEW brief with a new timestamp related by
    `supersedes`. There is no letter suffix and no `-rev2`, so re-minting here is
    the correct move rather than a workaround.
    """
    return _mint(BRIEF_PREFIX, vault_root, market_db, check_ordering, clock_kwargs)
