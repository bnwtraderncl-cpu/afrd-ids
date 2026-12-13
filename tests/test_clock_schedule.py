"""Staleness follows Scout's schedule: a missed expected run warns, a weekend does not.

The clock is pinned by patching ``afrd_ids.clock._now_utc`` -- the package's one
clock read -- so no public function gains a time parameter.
"""

from __future__ import annotations

import importlib.util
import itertools
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest

from afrd_ids import check_clock, clock
from afrd_ids.clock import STATUS_OK, STATUS_STALE
from conftest import evidence, make_db

UTC = timezone.utc


def utc(s) -> datetime:
    if isinstance(s, datetime):
        return s
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=UTC)


@pytest.fixture
def check(tmp_path, monkeypatch):
    """check(now, *run_times): the clock pinned to `now`, the db holding only
    the runs that started before it (a later run has not happened yet)."""
    n = itertools.count()

    def _check(now, *run_times, status="ok", **kw):
        t = utc(now)
        monkeypatch.setattr(clock, "_now_utc", lambda: t)
        rows = [
            {"started_utc": int(utc(r).timestamp()), "evidence": evidence(-0.2),
             "status": status}
            for r in run_times if utc(r) < t
        ]
        db = make_db(tmp_path / ("m%d.sqlite" % next(n)), runs=rows)
        return check_clock(market_db=db, **kw)

    return _check


# --------------------------------------------------------------------------
# the alarm that prompted the change
# --------------------------------------------------------------------------

def test_the_2026_12_13_weekend_alarm_does_not_fire(check):
    c = check("2026-12-13 02:03", "2026-12-11 22:10", "2026-12-11 22:15")  # runs 1063, 1064
    assert c.status == STATUS_OK
    assert c.evidence_age_seconds > 24 * 3600      # the old fixed limit warned here


# --------------------------------------------------------------------------
# weekdays
# --------------------------------------------------------------------------

def test_a_normal_weekday_is_ok(check):
    assert check("2026-12-09 12:00", "2026-12-08 23:33", "2026-12-09 08:08").status == STATUS_OK


def test_a_missed_weekday_run_warns_once_its_grace_has_passed(check):
    runs = ("2026-12-08 23:33", "2026-12-09 08:08")          # no London top-up (18:05)
    assert check("2026-12-09 20:04", *runs).status == STATUS_OK
    c = check("2026-12-09 20:05", *runs)                      # 18:05 + 2 h
    assert c.status == STATUS_STALE
    assert c.warning and "STALE" in c.warning


# --------------------------------------------------------------------------
# the weekend
# --------------------------------------------------------------------------

@pytest.mark.parametrize("now", [
    "2026-12-12 00:30",   # Saturday, just after Friday's NY-close window falls due
    "2026-12-12 15:00",   # Saturday
    "2026-12-13 20:00",   # Sunday, before the 22:00 UTC reopen
    "2026-12-13 23:45",   # Sunday after reopen, pre_open not run yet, within grace
    "2026-12-14 01:29",   # still within grace
])
def test_the_weekend_gap_does_not_warn(check, now):
    assert check(now, "2026-12-11 18:08", "2026-12-11 22:15").status == STATUS_OK


def test_sunday_after_reopen_with_no_run_warns_past_grace(check):
    assert check("2026-12-14 01:31", "2026-12-11 22:15").status == STATUS_STALE


def test_monday_morning_with_friday_as_the_last_run(check):
    # Sunday's 23:30 pre_open was due, so Friday's run no longer covers Monday.
    assert check("2026-12-14 07:00", "2026-12-11 22:15").status == STATUS_STALE
    assert check("2026-12-14 07:00", "2026-12-11 22:15", "2026-12-13 23:32").status == STATUS_OK


# --------------------------------------------------------------------------
# daylight saving
# --------------------------------------------------------------------------

def test_summer_fire_times_are_on_schedule(check):
    # BST + EDT: Scout fires 07:05, 17:05, 21:05 UTC. A fixed 08/18/22 UTC rule
    # warns at each of these instants.
    runs = ("2026-09-14 23:32", "2026-09-15 07:07", "2026-09-15 17:07", "2026-09-15 21:07")
    for now in ("2026-09-15 11:00", "2026-09-15 20:30", "2026-09-15 23:59"):
        assert check(now, *runs).status == STATUS_OK, now


UK_AUTUMN = (  # UK clocks go back Sun 2026-10-25; New York stays on EDT
    "2026-10-23 07:07", "2026-10-23 17:07", "2026-10-23 21:07", "2026-10-25 23:32",
    "2026-10-26 08:07", "2026-10-26 18:07", "2026-10-26 21:07",
)
US_AUTUMN = (  # US clocks go back Sun 2026-11-01; London already on GMT
    "2026-10-30 08:07", "2026-10-30 18:07", "2026-10-30 21:07", "2026-11-01 23:32",
    "2026-11-02 08:07", "2026-11-02 18:07", "2026-11-02 22:07",
)
US_SPRING = (  # US clocks go forward Sun 2027-03-14; London stays on GMT to Mar 28
    "2027-03-12 08:07", "2027-03-12 18:07", "2027-03-12 22:07", "2027-03-14 23:32",
    "2027-03-15 08:07", "2027-03-15 18:07", "2027-03-15 21:07",
)


@pytest.mark.parametrize("runs", [UK_AUTUMN, US_AUTUMN, US_SPRING],
                         ids=["uk-autumn", "us-autumn", "us-spring"])
def test_a_dst_changeover_weekend_never_warns_when_every_run_happened(check, runs):
    # Hourly from just after Friday's NY close to past Monday's NY-close deadline.
    t, end = utc(runs[2]) + timedelta(minutes=1), utc(runs[-1]) + timedelta(hours=4)
    while t <= end:
        assert check(t, *runs).status == STATUS_OK, t
        t += timedelta(hours=1)


def test_a_missed_run_on_a_dst_monday_still_warns(check):
    runs = [r for r in US_AUTUMN if r != "2026-11-02 08:07"]
    assert check("2026-11-02 10:04", *runs).status == STATUS_OK
    assert check("2026-11-02 10:05", *runs).status == STATUS_STALE


# --------------------------------------------------------------------------
# what counts, and the knob
# --------------------------------------------------------------------------

def test_an_incomplete_run_counts_as_evidence(check):
    # Any run carrying offset_evidence counts, whatever its status: this is a
    # clock check, not a harvester health check (operator, 2026-12-13).
    c = check("2026-12-09 12:00", "2026-12-09 08:08", status="incomplete")
    assert c.status == STATUS_OK


def test_the_grace_is_adjustable(check):
    runs = ("2026-12-08 23:33", "2026-12-09 08:08")
    assert check("2026-12-09 19:00", *runs).status == STATUS_OK
    assert check("2026-12-09 19:00", *runs, grace_seconds=1800).status == STATUS_STALE


# --------------------------------------------------------------------------
# the table is a copy of Scout's schedule
# --------------------------------------------------------------------------

SCOUT_SESSIONS = Path(
    os.environ.get("AFRD_SCOUT_SESSIONS", r"C:\dev\afrd-scout\sessions.py")
)


def _load_scout_sessions(monkeypatch):
    """afrd-scout's sessions.py, or a FAILURE -- never a skip.

    This test is the only check that ``_EXPECTED_RUNS`` still matches Scout's
    report schedule. A skip would let that check vanish without anyone noticing,
    which is the failure it exists to prevent (operator, 2026-12-13).
    """
    if not SCOUT_SESSIONS.is_file():
        pytest.fail(
            "afrd-scout's schedule not found at %s. This test is the only check "
            "that _EXPECTED_RUNS in afrd_ids/clock.py still matches Scout's report "
            "fire times, and it FAILS rather than skips so that the check cannot "
            "disappear silently. Restore the file, or set AFRD_SCOUT_SESSIONS to "
            "its path." % SCOUT_SESSIONS,
            pytrace=False,
        )
    spec = importlib.util.spec_from_file_location("_scout_sessions", SCOUT_SESSIONS)
    sessions = importlib.util.module_from_spec(spec)
    # Registered before it runs: @dataclass looks its module up in sys.modules.
    monkeypatch.setitem(sys.modules, spec.name, sessions)
    try:
        spec.loader.exec_module(sessions)
        sessions.window("eod", date(2026, 12, 11))
    except Exception as exc:
        pytest.fail(
            "afrd-scout's schedule at %s could not be run here (%s: %s), so "
            "_EXPECTED_RUNS could not be checked against it. If that is "
            "ZoneInfoNotFoundError, this Python has no IANA timezone data and "
            "needs the tzdata package."
            % (SCOUT_SESSIONS, type(exc).__name__, exc),
            pytrace=False,
        )
    return sessions


def test_the_expected_runs_are_afrd_scouts_fire_times(monkeypatch):
    """Checked both ways, over a year that holds every daylight-saving change."""
    sessions = _load_scout_sessions(monkeypatch)

    fires = {}
    d = date(2026, 9, 1)
    while d < date(2027, 9, 1):
        if sessions.is_trading_date(d):
            for kind in sessions.KINDS:
                f = sessions.window(kind, d).fire
                assert any(
                    f.weekday() in wd and time(*e) <= f.time() <= time(*l)
                    for wd, e, l in clock._EXPECTED_RUNS
                ), "Scout's %s for %s fires at %s UTC, outside every expected run" % (kind, d, f)
                fires.setdefault(f.date(), []).append(f.time())
        d += timedelta(days=1)

    # The converse: an expected run Scout never fires would warn falsely.
    d = date(2026, 9, 2)
    while d < date(2027, 8, 31):
        for wd, e, l in clock._EXPECTED_RUNS:
            if d.weekday() in wd:
                assert any(time(*e) <= t <= time(*l) for t in fires.get(d, [])), (
                    "expected run %s..%s on %s: Scout fires nothing then"
                    % (time(*e), time(*l), d)
                )
        d += timedelta(days=1)
