"""Cross-check the system clock against evidence the harvester already collects.

WHAT THE EVIDENCE IS
--------------------
``C:\\dev\\afrd-data\\data\\market_data.sqlite`` has a ``runs`` table whose
``offset_evidence`` column holds, per harvest run, a JSON record of how the
broker's server clock was measured against THIS host's UTC. Its ``accepted``
entries carry ``residual_seconds``: the leftover difference between a broker tick
timestamp and this host's UTC after the whole server offset has been removed.
That is an independent time source, already being collected, costing nothing new.

WHAT THIS CAN AND CANNOT CATCH -- read before trusting an "ok"
--------------------------------------------------------------
It catches:

  * SUB-GRID DRIFT, directly. A host clock a few seconds or minutes out shows up
    as a large ``residual_seconds`` on an accepted tick estimate. Anything past
    ~30s is large enough to misorder an id against another artifact produced
    around the same time -- hence the default threshold. See
    ``DEFAULT_MAX_SKEW_SECONDS`` for why it is not smaller now that ids carry
    seconds.

  * A CLOCK THAT HAS MOVED BACKWARDS since the last corroborated run: if now is
    earlier than that run's own recorded start, the host clock has lost time
    against an instant the broker feed vouched for.

  * A MISSED HARVEST, reported as STALE, because "no recent evidence" is not
    "clock fine", and reporting it as fine would be the more dangerous of the
    two. Missed means an EXPECTED run that has not landed: afrd-scout fires the
    top-ups on a schedule (``_EXPECTED_RUNS``), and none between Friday's NY
    close and Sunday's 23:30 UTC pre_open, so a quiet weekend says nothing
    about the clock. A fixed 24-hour age limit warned every weekend; it was
    replaced on 2026-12-13 (vault decision #167).

It does NOT catch a gross host-clock error that was ALREADY in force when the
last harvest ran. ``detect_offset`` picks the server offset by rounding the
observed delta to a 15-minute grid, so a whole-hour host error is absorbed into
the chosen offset and leaves the residuals small. What actually happens in that
case is that the harvester's own timezone check fails -- the configured IANA rule
disagrees with the measurement -- and the run ABORTS without writing evidence. So
a gross host error does not produce misleading evidence; it stops producing
evidence, and this module surfaces that as staleness rather than as a skew. That
is why staleness is a warning here and not a footnote.

It surfaces at the first expected run that fails to land, once that run's grace
has passed: within about 12 hours on a weekday, but not before Monday 01:30 UTC
if the fault begins after Friday's last run.

FAILURE POLICY
--------------
Every failure path returns ``status="unavailable"`` and mints anyway. A helper
that cannot issue an id because a database is busy is worse than the problem it
solves. The database is opened read-only, with a short busy timeout, and every
exception is caught -- absent file, absent table, locked, corrupt, empty,
malformed JSON.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .format import _now_utc

log = logging.getLogger("afrd_ids")

DEFAULT_MARKET_DB = Path(
    os.environ.get("AFRD_MARKET_DB", r"C:\dev\afrd-data\data\market_data.sqlite")
)

# At minute precision this was "the smallest error that can change an id at
# all". That is no longer true: ids are second-precision, so ANY skew changes
# the id. The threshold cannot follow that down, though. Residuals are noisy at
# the second scale -- the m1-bar method is quantised to the bar open and is
# structurally up to a minute out -- so a sub-second threshold would warn on
# every mint and be ignored, which is worse than not warning at all.
#
# What 30s means now: an error big enough to MISORDER this id against another
# artifact produced around the same time, and big enough that a real host clock
# fault rather than measurement noise is the likely cause.
DEFAULT_MAX_SKEW_SECONDS = 30.0

# When a harvest run is EXPECTED: afrd-scout's report fire times (sessions.py),
# each as a UTC window wide enough to hold both daylight-saving states, so no
# zone conversion enters this package (test_no_local_time.py bans ZoneInfo).
# (UTC weekdays, Monday=0; earliest fire; latest fire):
#
#   session_asia    08:05 London         07:05 (BST) .. 08:05 (GMT)   Mon-Fri
#   session_london  18:05 London         17:05 .. 18:05               Mon-Fri
#   session_ny/eod  17:05, 17:10 NY      21:05 (EDT) .. 22:10 (EST)   Mon-Fri
#   pre_open        08:30 Tokyo, no DST  23:30, the evening before    Sun-Thu
#
# Nothing fires between Friday's NY close and Sunday's pre_open, so a quiet
# weekend says nothing about the clock. An expected run is missed once its
# LATEST fire time plus the grace has passed; any evidence from its EARLIEST
# fire time on satisfies it. tests/test_clock_schedule.py checks this table
# against sessions.py, and fails if it cannot find that file.
_EXPECTED_RUNS = (
    ((0, 1, 2, 3, 4), (7, 5), (8, 5)),      # session_asia
    ((0, 1, 2, 3, 4), (17, 5), (18, 5)),    # session_london
    ((0, 1, 2, 3, 4), (21, 5), (22, 10)),   # session_ny, eod
    ((6, 0, 1, 2, 3), (23, 30), (23, 30)),  # pre_open
)

# Scout retries a refused top-up every 10 minutes until 60 minutes after the
# fire time; a top-up can take 10 minutes more, and a tick can wait behind
# another report. Observed 2026-11-30..12-11: first evidence at most 15 minutes
# after the latest fire time.
DEFAULT_GRACE_SECONDS = 2 * 3600.0

# Reads must not be able to hang a mint behind a harvest's write transaction.
_BUSY_TIMEOUT_SECONDS = 2.0

STATUS_OK = "ok"
STATUS_SKEW = "skew"
STATUS_STALE = "stale"
STATUS_UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class ClockCheck:
    """The result of one cross-check. Never raises; carries its own bad news."""

    status: str
    message: str
    skew_seconds: float | None = None
    evidence_age_seconds: float | None = None
    run_id: int | None = None

    @property
    def warning(self):
        """The text the caller MUST surface, or None.

        Schema rule 13: a producer with reason to believe the clock is wrong
        says so in the report -- in ``finding_note``, or in the body where there
        is no finding to attach it to -- and does NOT adjust the id.
        """
        if self.status in (STATUS_SKEW, STATUS_STALE):
            return self.message
        return None


def _connect_readonly(path: Path) -> sqlite3.Connection:
    uri = "file:%s?mode=ro" % Path(path).as_posix()
    conn = sqlite3.connect(uri, uri=True, timeout=_BUSY_TIMEOUT_SECONDS)
    conn.row_factory = sqlite3.Row
    return conn


def _best_residual(evidence: dict):
    """The freshest accepted tick observation's residual, in seconds.

    ``accepted`` may hold several instruments and two methods. The tick method is
    the direct host-vs-broker comparison; the M1-bar method is quantised to the
    bar open and carries a structural offset of up to a minute, so it would
    manufacture a skew that is not there. Among accepted tick estimates the one
    CLOSEST TO ZERO is the freshest read -- a stale quote can only understate the
    server clock, so the others are biased low and this one is not.
    """
    residuals = [
        float(e["residual_seconds"])
        for e in evidence.get("accepted") or []
        if e.get("method") == "tick_vs_utc" and e.get("residual_seconds") is not None
    ]
    if not residuals:
        return None
    return min(residuals, key=abs)


def _last_due_run(now: datetime, grace: timedelta):
    """(earliest, latest) fire time of the newest expected run whose grace has run out."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    due = []
    for back in range(8):
        day = midnight - timedelta(days=back)
        for weekdays, (eh, em), (lh, lm) in _EXPECTED_RUNS:
            latest = day.replace(hour=lh, minute=lm)
            if day.weekday() in weekdays and latest + grace <= now:
                due.append((day.replace(hour=eh, minute=em), latest))
    return max(due, key=lambda run: run[1])


def check_clock(
    market_db=None,
    max_skew_seconds: float = DEFAULT_MAX_SKEW_SECONDS,
    grace_seconds: float = DEFAULT_GRACE_SECONDS,
) -> ClockCheck:
    """Compare the system clock against the newest harvest offset evidence.

    Never raises. Returns a ``ClockCheck`` whose ``warning`` is the text the
    caller must surface, or None.
    """
    path = Path(market_db) if market_db is not None else DEFAULT_MARKET_DB
    now_utc = _now_utc()               # still the one clock read, in format.py
    now = now_utc.timestamp()

    try:
        if not path.is_file():
            return ClockCheck(
                STATUS_UNAVAILABLE,
                "no clock cross-check: %s does not exist. The id was minted from "
                "the system clock uncorroborated." % path,
            )
        conn = _connect_readonly(path)
        try:
            row = conn.execute(
                "SELECT run_id, started_utc, finished_utc, offset_evidence "
                "FROM runs WHERE offset_evidence IS NOT NULL "
                "ORDER BY run_id DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.close()
    except Exception as exc:  # absent table, locked, corrupt, permissions
        return ClockCheck(
            STATUS_UNAVAILABLE,
            "no clock cross-check: %s could not be read (%s: %s). The id was "
            "minted from the system clock uncorroborated."
            % (path, type(exc).__name__, exc),
        )

    if row is None:
        return ClockCheck(
            STATUS_UNAVAILABLE,
            "no clock cross-check: %s holds no harvest run carrying "
            "offset_evidence. The id was minted from the system clock "
            "uncorroborated." % path,
        )

    run_id = row["run_id"]
    observed_at = row["finished_utc"] or row["started_utc"]

    try:
        evidence = json.loads(row["offset_evidence"])
        residual = _best_residual(evidence)
    except Exception as exc:
        return ClockCheck(
            STATUS_UNAVAILABLE,
            "no clock cross-check: offset_evidence on run %s is not readable "
            "(%s: %s)." % (run_id, type(exc).__name__, exc),
            run_id=run_id,
        )

    age = (now - observed_at) if observed_at is not None else None

    # A clock that has gone BACKWARDS past an instant the broker feed vouched
    # for. Checked before skew: this is a statement about the clock NOW, whereas
    # the residual is a statement about the clock at harvest time.
    if age is not None and age < 0:
        return ClockCheck(
            STATUS_SKEW,
            "SYSTEM CLOCK SUSPECT: now reads %.0fs EARLIER than the start of "
            "harvest run %s, whose time was corroborated against the broker tick "
            "stream. The clock has moved backwards. Rule 13: the id was minted "
            "from the clock as read and NOT adjusted -- say so in the report."
            % (-age, run_id),
            skew_seconds=residual,
            evidence_age_seconds=age,
            run_id=run_id,
        )

    if residual is None:
        return ClockCheck(
            STATUS_UNAVAILABLE,
            "no clock cross-check: harvest run %s recorded no accepted "
            "tick_vs_utc estimate to compare against." % run_id,
            evidence_age_seconds=age,
            run_id=run_id,
        )

    if abs(residual) > max_skew_seconds:
        return ClockCheck(
            STATUS_SKEW,
            "SYSTEM CLOCK SUSPECT: harvest run %s measured this host's UTC as "
            "%.1fs from the broker tick stream (threshold %.0fs). Rule 13: the id "
            "was minted from the clock as read and NOT adjusted -- state the "
            "observation and the doubt in the report."
            % (run_id, residual, max_skew_seconds),
            skew_seconds=residual,
            evidence_age_seconds=age,
            run_id=run_id,
        )

    earliest, latest = _last_due_run(now_utc, timedelta(seconds=grace_seconds))
    if observed_at is not None and observed_at < earliest.timestamp():
        return ClockCheck(
            STATUS_STALE,
            "clock cross-check is STALE: an expected harvest run is missing. "
            "Scout's top-up firing %s..%s UTC has left no corroborated run "
            "%.1f hours after its latest fire time; the newest (%s) is %.1f "
            "hours old. A grossly wrong host clock makes a harvest ABORT rather "
            "than record bad evidence, so a missed expected run is itself weak "
            "evidence against the clock. The id was minted from the clock as read."
            % (earliest.strftime("%a %Y-%m-%d %H:%M"), latest.strftime("%H:%M"),
               (now - latest.timestamp()) / 3600.0, run_id, age / 3600.0),
            skew_seconds=residual,
            evidence_age_seconds=age,
            run_id=run_id,
        )

    return ClockCheck(
        STATUS_OK,
        "clock corroborated: harvest run %s measured this host's UTC within "
        "%.1fs of the broker tick stream, %.1f hours ago."
        % (run_id, residual, (age or 0) / 3600.0),
        skew_seconds=residual,
        evidence_age_seconds=age,
        run_id=run_id,
    )
