"""There must be no path by which a local time becomes an id.

This is the bug the package exists to remove, so it is tested as a property of
the source and of the API surface, not only as a behaviour. A behavioural test
alone would pass on a host whose local zone happens to be UTC.
"""

from __future__ import annotations

import inspect
import io
import re
import tokenize
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import afrd_ids
from afrd_ids import IdFormatError, format_stamp, mint_artifact_id, mint_brief_id

PACKAGE_DIR = Path(afrd_ids.__file__).parent

# Every way a local or naive time can enter Python, plus the one legitimate
# spelling that is allowed exactly once.
BANNED = [
    (re.compile(r"\butcnow\s*\("), "datetime.utcnow() is naive and deprecated"),
    (re.compile(r"\bastimezone\s*\("), "astimezone() converts, and converting hides the bug"),
    (re.compile(r"\btime\.localtime\b"), "localtime()"),
    (re.compile(r"\bdatetime\.today\s*\("), "datetime.today() is local and naive"),
    (re.compile(r"\bfromtimestamp\s*\(\s*[^,)]+\s*\)"), "fromtimestamp() without tz is local"),
    (re.compile(r"\bZoneInfo\s*\("), "no zone conversion belongs in id derivation"),
]

ALLOWED_NOW = re.compile(r"datetime\.now\(\s*timezone\.utc\s*\)")
ANY_NOW = re.compile(r"datetime\.now\s*\(")


def source_files():
    return sorted(p for p in PACKAGE_DIR.glob("*.py"))


def code_lines(path: Path):
    """The file's EXECUTABLE lines, with comments and every string blanked out.

    Necessary rather than fussy: the docstrings in this package name `utcnow`,
    `astimezone` and `datetime.now()` in order to forbid them, so a plain text
    search finds the prohibition and reports it as the violation.
    """
    text = path.read_text(encoding="utf-8")
    rows = [list(line) for line in text.splitlines()]
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type not in (tokenize.STRING, tokenize.COMMENT):
            continue
        (r0, c0), (r1, c1) = tok.start, tok.end
        for r in range(r0 - 1, min(r1, len(rows))):
            lo = c0 if r == r0 - 1 else 0
            hi = c1 if r == r1 - 1 else len(rows[r])
            for c in range(lo, min(hi, len(rows[r]))):
                rows[r][c] = " "
    return [(n, "".join(row)) for n, row in enumerate(rows, 1)]


def test_no_local_or_naive_time_spelling_anywhere_in_the_package():
    for path in source_files():
        code = "\n".join(line for _, line in code_lines(path))
        for pattern, why in BANNED:
            m = pattern.search(code)
            assert not m, "%s uses %s (%r)" % (path.name, why, m.group(0))


def test_the_only_clock_read_is_utc_and_there_is_exactly_one():
    reads = []
    for path in source_files():
        for n, line in code_lines(path):
            if ANY_NOW.search(line):
                assert ALLOWED_NOW.search(line), (
                    "%s:%d reads a clock without timezone.utc: %s"
                    % (path.name, n, line.strip())
                )
                reads.append("%s:%d" % (path.name, n))
    assert len(reads) == 1, (
        "the clock must be read in exactly one place, found: %s" % reads
    )
    assert reads[0].startswith("format.py:"), (
        "the clock read has moved out of format.py, to %s" % reads[0]
    )


@pytest.mark.parametrize("func", [mint_artifact_id, mint_brief_id])
def test_public_api_accepts_no_time_from_the_caller(func):
    params = inspect.signature(func).parameters
    forbidden = {
        "when", "now", "moment", "timestamp", "stamp", "time", "at", "utc",
        "tz", "timezone", "clock", "date", "created",
    }
    offending = sorted(set(params) & forbidden)
    assert not offending, (
        "%s accepts %s; a caller-supplied time is exactly the path this package "
        "removes" % (func.__name__, offending)
    )
    for name, p in params.items():
        assert not isinstance(p.default, datetime), (
            "%s has a datetime default on %r" % (func.__name__, name)
        )


def test_format_stamp_refuses_a_naive_datetime():
    with pytest.raises(IdFormatError, match="naive"):
        format_stamp(datetime(2026, 9, 5, 15, 59))


def test_format_stamp_refuses_a_local_datetime_rather_than_converting():
    """The +12h bug, offered directly to the formatter.

    A helpful `astimezone(utc)` here would silently produce the RIGHT id from
    the WRONG input, which is the behaviour that made the original bug invisible.
    It must refuse instead.
    """
    nz = timezone(timedelta(hours=12))
    with pytest.raises(IdFormatError, match="non-UTC"):
        format_stamp(datetime(2026, 9, 5, 15, 59, tzinfo=nz))


def test_minted_id_is_utc_not_this_hosts_local_clock(empty_vault, tmp_path):
    """On a host whose local zone is not UTC, the two differ. Prove we take UTC."""
    local = datetime.now().astimezone()
    if local.utcoffset() == timedelta(0):
        pytest.skip("this host's local zone is UTC; the two spellings coincide")

    before = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    minted = mint_artifact_id(
        "market_structure",
        vault_root=empty_vault,
        market_db=tmp_path / "absent.sqlite",
    )
    after = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    assert minted.startswith("MARKET_STRUCTURE-")
    stamp = minted.split("-", 1)[1]
    # The local-clock-read-as-UTC spelling is the bug. It must not be produced.
    assert stamp != local.strftime("%Y%m%dT%H%M%SZ")
    # A window rather than an equality: the id is second-precision now, so the
    # second can legitimately roll over during the call.
    assert before <= stamp <= after
