import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def write_note(path: Path, **frontmatter) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["---"]
    lines += ["%s: %s" % (k, v) for k, v in frontmatter.items()]
    lines += ["---", "", "body text", ""]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


@pytest.fixture
def empty_vault(tmp_path) -> Path:
    """A vault with the real folder shape and no ids in it."""
    root = tmp_path / "vault"
    for sub in ("research", "briefs", "sources", "system"):
        (root / "afrd" / sub).mkdir(parents=True)
    return root


def make_db(path: Path, *, runs=None, table=True) -> Path:
    """A stand-in for market_data.sqlite carrying only what this package reads."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    if table:
        conn.execute(
            "CREATE TABLE runs ("
            " run_id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " started_utc INTEGER NOT NULL, finished_utc INTEGER,"
            " mode TEXT NOT NULL, status TEXT NOT NULL, offset_evidence TEXT)"
        )
        for r in runs or []:
            conn.execute(
                "INSERT INTO runs (started_utc, finished_utc, mode, status, "
                "offset_evidence) VALUES (?,?,?,?,?)",
                (
                    r["started_utc"],
                    r.get("finished_utc", r["started_utc"] + 3),
                    r.get("mode", "topup"),
                    r.get("status", "ok"),
                    json.dumps(r["evidence"]) if r.get("evidence") is not None else None,
                ),
            )
    else:
        conn.execute("CREATE TABLE something_else (x INTEGER)")
    conn.commit()
    conn.close()
    return path


def evidence(residual_seconds: float, offset_minutes: int = 180) -> dict:
    """The shape `servertime.OffsetResult.evidence()` actually writes."""
    return {
        "offset_minutes": offset_minutes,
        "offset_hours": offset_minutes / 60.0,
        "method": "agreement of m1_bar_vs_utc+tick_vs_utc across 3 instruments",
        "accepted": [
            {
                "method": "tick_vs_utc",
                "symbol": "ETHUSD",
                "offset_minutes": offset_minutes,
                "residual_seconds": residual_seconds,
                "detail": "tick=... host utc=...",
            },
            {
                # Quantised to the bar open, so structurally up to a minute out.
                # Must never be mistaken for host clock skew.
                "method": "m1_bar_vs_utc",
                "symbol": "ETHUSD",
                "offset_minutes": offset_minutes,
                "residual_seconds": -34.687,
                "detail": "m1 open=... host utc=...",
            },
        ],
        "rejected": [],
        "liveness": {"feed_live": True, "symbols_advanced": ["ETHUSD"]},
        "timezone_name": "Etc/GMT-3",
        "timezone_check": "agrees with live measurement",
    }
