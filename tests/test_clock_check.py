"""The clock cross-check, and above all: it must never prevent a mint."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from afrd_ids import check_clock, mint_artifact_id
from afrd_ids.clock import (
    STATUS_OK,
    STATUS_SKEW,
    STATUS_STALE,
    STATUS_UNAVAILABLE,
)
from conftest import evidence, make_db


@pytest.fixture
def kw(empty_vault):
    return {"vault_root": empty_vault}


def now() -> int:
    return int(time.time())


# --------------------------------------------------------------------------
# the database is unavailable -- the mint must still happen
# --------------------------------------------------------------------------

def test_absent_database_does_not_prevent_minting(tmp_path, kw):
    db = tmp_path / "nowhere" / "market_data.sqlite"
    minted = mint_artifact_id("market_structure", market_db=db, **kw)
    assert minted.startswith("MARKET_STRUCTURE-")
    assert minted.clock.status == STATUS_UNAVAILABLE
    assert minted.warnings == ()


def test_locked_database_does_not_prevent_minting(tmp_path, kw):
    """An exclusively locked file, which is the harvester mid-write at worst."""
    db = make_db(tmp_path / "m.sqlite", runs=[
        {"started_utc": now() - 600, "evidence": evidence(-0.2)},
    ])
    holder = sqlite3.connect(str(db), timeout=0.1, isolation_level=None)
    holder.execute("PRAGMA locking_mode=EXCLUSIVE")
    holder.execute("BEGIN EXCLUSIVE")
    holder.execute("INSERT INTO runs (started_utc, mode, status) VALUES (1,'x','running')")
    try:
        started = time.monotonic()
        minted = mint_artifact_id("macro", market_db=db, **kw)
        elapsed = time.monotonic() - started
    finally:
        holder.execute("ROLLBACK")
        holder.close()

    assert minted.startswith("MACRO-")
    assert minted.clock.status == STATUS_UNAVAILABLE
    # It must fail fast rather than block the producer behind a harvest.
    assert elapsed < 10.0, "the mint waited %.1fs on a locked database" % elapsed


def test_empty_database_does_not_prevent_minting(tmp_path, kw):
    db = make_db(tmp_path / "m.sqlite", runs=[])
    minted = mint_artifact_id("macro", market_db=db, **kw)
    assert minted.startswith("MACRO-")
    assert minted.clock.status == STATUS_UNAVAILABLE


def test_database_without_a_runs_table_does_not_prevent_minting(tmp_path, kw):
    db = make_db(tmp_path / "m.sqlite", table=False)
    minted = mint_artifact_id("macro", market_db=db, **kw)
    assert minted.startswith("MACRO-")
    assert minted.clock.status == STATUS_UNAVAILABLE


def test_corrupt_database_does_not_prevent_minting(tmp_path, kw):
    db = tmp_path / "m.sqlite"
    db.write_bytes(b"this is not a sqlite file, not even slightly")
    minted = mint_artifact_id("macro", market_db=db, **kw)
    assert minted.startswith("MACRO-")
    assert minted.clock.status == STATUS_UNAVAILABLE


def test_malformed_evidence_json_does_not_prevent_minting(tmp_path, kw):
    db = make_db(tmp_path / "m.sqlite", runs=[])
    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO runs (started_utc, mode, status, offset_evidence) "
        "VALUES (?,?,?,?)", (now() - 60, "topup", "ok", "{not json at all")
    )
    conn.commit()
    conn.close()
    minted = mint_artifact_id("macro", market_db=db, **kw)
    assert minted.startswith("MACRO-")
    assert minted.clock.status == STATUS_UNAVAILABLE


def test_runs_with_no_evidence_are_skipped_rather_than_failing(tmp_path, kw):
    """An aborted run has NULL offset_evidence; the newest usable one is older."""
    db = make_db(tmp_path / "m.sqlite", runs=[
        {"started_utc": now() - 600, "evidence": evidence(-0.14)},
        {"started_utc": now() - 60, "evidence": None, "status": "aborted"},
    ])
    check = check_clock(market_db=db)
    assert check.status == STATUS_OK
    assert check.run_id == 1


def test_check_clock_never_raises_on_any_of_these(tmp_path):
    for db in [
        tmp_path / "absent.sqlite",
        tmp_path,                                   # a directory
        make_db(tmp_path / "empty.sqlite", runs=[]),
        make_db(tmp_path / "notable.sqlite", table=False),
    ]:
        assert check_clock(market_db=db).status == STATUS_UNAVAILABLE


# --------------------------------------------------------------------------
# it reads the evidence correctly
# --------------------------------------------------------------------------

def test_small_residual_is_ok(tmp_path):
    db = make_db(tmp_path / "m.sqlite", runs=[
        {"started_utc": now() - 3600, "evidence": evidence(-0.352)},
    ])
    check = check_clock(market_db=db)
    assert check.status == STATUS_OK
    assert check.warning is None
    assert abs(check.skew_seconds + 0.352) < 1e-9


def test_large_residual_warns_but_still_mints(tmp_path, kw):
    db = make_db(tmp_path / "m.sqlite", runs=[
        {"started_utc": now() - 3600, "evidence": evidence(-412.0)},
    ])
    minted = mint_artifact_id("market_structure", market_db=db, **kw)
    assert minted.startswith("MARKET_STRUCTURE-")     # rule 13: still mint
    assert minted.clock.status == STATUS_SKEW
    assert len(minted.warnings) == 1
    assert "CLOCK SUSPECT" in minted.warnings[0]
    assert "NOT adjusted" in minted.warnings[0]


def test_the_bar_method_residual_is_not_mistaken_for_skew(tmp_path):
    """m1_bar_vs_utc is quantised to the bar open and is structurally ~-35s.

    Reading it as host clock skew would raise a warning on every single mint
    against a perfectly good clock, which is the fastest way to make a warning
    worthless.
    """
    check = check_clock(
        market_db=make_db(tmp_path / "m.sqlite", runs=[
            {"started_utc": now() - 3600, "evidence": evidence(-0.143)},
        ])
    )
    assert check.status == STATUS_OK
    assert abs(check.skew_seconds) < 1.0


def test_the_freshest_tick_wins_over_staler_ones(tmp_path):
    """A stale quote can only understate the server clock, so it is biased."""
    ev = evidence(-0.143)
    ev["accepted"].insert(0, {
        "method": "tick_vs_utc", "symbol": "BTCUSD", "offset_minutes": 180,
        "residual_seconds": -3.474, "detail": "",
    })
    check = check_clock(
        market_db=make_db(tmp_path / "m.sqlite", runs=[
            {"started_utc": now() - 3600, "evidence": ev},
        ])
    )
    assert abs(check.skew_seconds + 0.143) < 1e-9


def test_a_clock_that_moved_backwards_warns_but_still_mints(tmp_path, kw):
    """A run corroborated by the broker feed sits in this host's future."""
    db = make_db(tmp_path / "m.sqlite", runs=[
        {"started_utc": now() + 12 * 3600, "evidence": evidence(-0.2)},
    ])
    minted = mint_artifact_id("market_structure", market_db=db, **kw)
    assert minted.startswith("MARKET_STRUCTURE-")
    assert minted.clock.status == STATUS_SKEW
    assert "backwards" in minted.warnings[0]


def test_stale_evidence_warns_rather_than_reporting_a_clean_clock(tmp_path, kw):
    db = make_db(tmp_path / "m.sqlite", runs=[
        {"started_utc": now() - 9 * 24 * 3600, "evidence": evidence(-0.2)},
    ])
    minted = mint_artifact_id("macro", market_db=db, **kw)
    assert minted.clock.status == STATUS_STALE
    assert minted.warnings and "STALE" in minted.warnings[0]
    assert minted.startswith("MACRO-")


def test_thresholds_are_adjustable_by_the_caller(tmp_path):
    db = make_db(tmp_path / "m.sqlite", runs=[
        {"started_utc": now() - 3600, "evidence": evidence(-45.0)},
    ])
    assert check_clock(market_db=db).status == STATUS_SKEW
    assert check_clock(market_db=db, max_skew_seconds=60.0).status == STATUS_OK


def test_the_database_is_opened_read_only(tmp_path):
    """This package reads the harvester's database. It must never write to it."""
    db = make_db(tmp_path / "m.sqlite", runs=[
        {"started_utc": now() - 60, "evidence": evidence(-0.2)},
    ])
    before = db.read_bytes()
    for _ in range(3):
        check_clock(market_db=db)
    assert db.read_bytes() == before
    assert not (tmp_path / "m.sqlite-wal").exists()


def test_the_real_database_is_readable_if_it_is_present(kw):
    """Not a fixture: the real file, read through the real code path."""
    real = Path(r"C:\dev\afrd-data\data\market_data.sqlite")
    if not real.is_file():
        pytest.skip("the harvester database is not on this host")
    check = check_clock(market_db=real)
    assert check.status in (STATUS_OK, STATUS_SKEW, STATUS_STALE, STATUS_UNAVAILABLE)
    assert check.message
