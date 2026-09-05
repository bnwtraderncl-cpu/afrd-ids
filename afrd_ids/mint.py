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

    def __init__(self, candidate: str, existing: ExistingId, message=None):
        self.candidate = candidate
        self.existing = existing
        super().__init__(
            message
            or (
                "ordering guard: the id about to be minted, %s, sorts EARLIER "
                "than %s, which already exists in the vault (%s: %s). Schema "
                "rule 13 makes the timestamp a claim about ordering against "
                "every other artifact, so this id must not be issued. The host "
                "clock is the first thing to check. Do NOT nudge the timestamp "
                "forward to make it fit: an adjusted id cannot be told from an "
                "observed one, and the adjustment would have to be recorded in "
                "the id adjustments registry."
                % (candidate, existing.id, existing.source, existing.key)
            )
        )


class DuplicateIdError(OrderingGuardError):
    """The id about to be minted is EQUAL to one already in the vault.

    Not an ordering failure -- equal ids do not sort wrongly -- but an IDENTITY
    failure, which is worse. Two artifacts carrying one id make `minted_by`,
    `supersedes` and every citation ambiguous: nothing downstream can say which
    artifact was meant, and no later reader can repair it.

    This was previously a warning, on the reasoning that rule 9 leaves no
    in-band remedy -- there is no counter, and auto-suffixing is forbidden. That
    was right about the remedy and wrong about the response: returning an
    ambiguous id with a warning attached still puts the ambiguity in the vault,
    and a warning is the thing a busy caller drops.

    What changed is the remedy. At minute precision "mint again later" meant
    waiting up to a minute, which a producer that must mint cannot do. At second
    precision it means waiting one second, so refusing outright leaves the
    producer somewhere to go.

    A subclass of `OrderingGuardError`, so a caller guarding the whole class of
    "this id must not be issued" catches both with one `except`.
    """

    def __init__(self, candidate: str, existing: ExistingId):
        super().__init__(
            candidate,
            existing,
            message=(
                "duplicate id: the id about to be minted, %s, is EQUAL to %s, "
                "which already exists in the vault (%s: %s). Two artifacts "
                "sharing an id is an identity failure -- `minted_by` and every "
                "citation become ambiguous -- so this id must not be issued. "
                "Rule 9 forbids resolving it with a suffix or a sequence and "
                "rule 13 forbids nudging the timestamp; ids are second-precision, "
                "so mint again in the next second. If the two really are one "
                "artifact, that is an operator decision and not a mint."
                % (candidate, existing.id, existing.source, existing.key)
            ),
        )


class ArtifactId(str):
    """The minted id.

    A `str` subclass, so it drops into frontmatter, f-strings and YAML exactly
    like the plain string the schema describes, while still carrying the checks
    that produced it. `warnings` is what the caller must surface under rule 13.
    """

    __slots__ = ("clock", "scan")

    def __new__(cls, value: str, clock: ClockCheck, scan=None):
        self = super().__new__(cls, value)
        self.clock = clock
        self.scan = scan
        return self

    @property
    def warnings(self) -> tuple:
        # Only the clock cross-check warns. A duplicate id no longer arrives
        # here at all -- it raises, because a returned id carrying a warning is
        # still a returned id.
        if self.clock is not None and self.clock.warning:
            return (self.clock.warning,)
        return ()


def _mint(producer: str, vault_root, market_db, check_ordering, clock_kwargs):
    prefix = normalise_producer(producer)

    clock = check_clock(market_db=market_db, **(clock_kwargs or {}))

    # Rule 13: mint what the clock said. The clock is read here, after the
    # cross-check has been gathered and before anything can adjust it, and the
    # value is used exactly as read.
    candidate = "%s-%s" % (prefix, format_stamp(_now_utc()))

    scan = None
    if check_ordering:
        scan = scan_vault(vault_root)
        latest = scan.latest
        if latest is not None:
            moment = parse_id(candidate)[1]
            # Equal or earlier: both refuse, for different reasons. Earlier
            # breaks ordering; equal breaks identity. Neither returns an id.
            if moment < latest.moment:
                raise OrderingGuardError(candidate, latest)
            if moment == latest.moment:
                raise DuplicateIdError(candidate, latest)

    minted = ArtifactId(candidate, clock, scan)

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
    """Mint an `artifact_id`: `PRODUCER-YYYYMMDDTHHMMSSZ`.

        >>> mint_artifact_id("market_structure")
        'MARKET_STRUCTURE-20260905T013000Z'

    Raises `OrderingGuardError` if the id would sort earlier than one already in
    the vault, and `DuplicateIdError` (a subclass) if it would equal one.
    Returns a `str` whose `.warnings` the caller must surface.
    """
    return _mint(producer, vault_root, market_db, check_ordering, clock_kwargs)


def mint_brief_id(
    *,
    vault_root=None,
    market_db=None,
    check_ordering: bool = True,
    clock_kwargs=None,
) -> ArtifactId:
    """Mint a `brief_ref`: `BRIEF-YYYYMMDDTHHMMSSZ` (schema rule 9).

        >>> mint_brief_id()
        'BRIEF-20260905T013000Z'

    Rule 9: a re-scoped brief is a NEW brief with a new timestamp related by
    `supersedes`. There is no letter suffix and no `-rev2`, so re-minting here is
    the correct move rather than a workaround.
    """
    return _mint(BRIEF_PREFIX, vault_root, market_db, check_ordering, clock_kwargs)
