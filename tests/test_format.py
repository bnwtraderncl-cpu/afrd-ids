"""The minted format must match frontmatter_schema.md exactly, for both id types."""

from __future__ import annotations

import re
from datetime import datetime, timezone

import pytest

from afrd_ids import IdFormatError, mint_artifact_id, mint_brief_id, parse_id

# `PRODUCER-YYYYMMDDTHHMMZ`, transcribed from the schema's research-note field
# table, and `BRIEF-YYYYMMDDTHHMMZ` from rule 9. Written out literally here
# rather than imported, so that a change to the package's own regex cannot make
# this test agree with it.
SCHEMA_ARTIFACT_ID = re.compile(r"^[A-Z][A-Z0-9_]*-[0-9]{8}T[0-9]{4}Z$")
SCHEMA_BRIEF_REF = re.compile(r"^BRIEF-[0-9]{8}T[0-9]{4}Z$")

# Real ids from the vault, as filed. Anything this package mints must be
# indistinguishable in shape from these.
FILED = [
    "PATTERN_DISCOVERY-20260211T1418Z",
    "STATISTICIAN-20260603T0947Z",
    "MARKET_STRUCTURE-20260722T1633Z",
    "MACRO-20260828T1352Z",
    "MARKET_STRUCTURE-20260905T0010Z",
]


@pytest.fixture
def kw(empty_vault, tmp_path):
    return {"vault_root": empty_vault, "market_db": tmp_path / "absent.sqlite"}


@pytest.mark.parametrize("filed", FILED)
def test_filed_ids_match_the_transcribed_schema_pattern(filed):
    assert SCHEMA_ARTIFACT_ID.match(filed)


def test_artifact_id_matches_the_schema_pattern(kw):
    assert SCHEMA_ARTIFACT_ID.match(mint_artifact_id("market_structure", **kw))


def test_brief_id_matches_the_schema_pattern(kw):
    minted = mint_brief_id(**kw)
    assert SCHEMA_BRIEF_REF.match(minted)
    # Rule 9: "same shape as artifact_id minus the producer prefix".
    assert SCHEMA_ARTIFACT_ID.match(minted)


def test_producer_prefix_is_uppercased(kw):
    assert mint_artifact_id("market_structure", **kw).startswith("MARKET_STRUCTURE-")
    assert mint_artifact_id("MARKET_STRUCTURE", **kw).startswith("MARKET_STRUCTURE-")
    assert mint_artifact_id("  macro  ", **kw).startswith("MACRO-")


def test_stamp_is_minute_precision_with_no_seconds(kw):
    stamp = mint_artifact_id("macro", **kw).split("-", 1)[1]
    assert len(stamp) == len("20260905T0130Z")
    # A seconds field would make it 16 characters and break every filed id.
    assert re.fullmatch(r"\d{4}\d{2}\d{2}T\d{2}\d{2}Z", stamp)


def test_stamp_agrees_with_utc_now_to_the_minute(kw):
    before = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    minted = mint_artifact_id("macro", **kw)
    after = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    assert parse_id(minted)[1] in (before, after)


def test_round_trips_through_parse_id(kw):
    minted = mint_artifact_id("pattern_discovery", **kw)
    producer, moment = parse_id(minted)
    assert producer == "PATTERN_DISCOVERY"
    assert moment.tzinfo is timezone.utc
    assert "%s-%s" % (producer, moment.strftime("%Y%m%dT%H%MZ")) == str(minted)


@pytest.mark.parametrize(
    "bad",
    ["", "   ", "market-structure", "market structure", "market.structure",
     "MARKET_STRUCTURE-", "9LIVES", "café"],
)
def test_bad_producers_are_rejected_rather_than_repaired(bad, kw):
    with pytest.raises(IdFormatError):
        mint_artifact_id(bad, **kw)


def test_producer_may_not_mint_into_the_example_space(kw):
    """The schema says EXAMPLE refs must never be minted, cited or registered."""
    with pytest.raises(IdFormatError, match="EXAMPLE"):
        mint_artifact_id("EXAMPLE", **kw)


def test_illustrative_example_refs_do_not_parse_as_ids():
    """Deliberately malformed under the rule they illustrate, and must stay so."""
    for ref in [
        "BRIEF-EXAMPLE-20260814T0930Z",
        "PRODUCER-EXAMPLE-20260814T0930Z",
        "CONV-EXAMPLE-london-brief-fix",
        "PRODUCER-YYYYMMDDTHHMMZ",
        "HYP-overnight-high-fade",
        "CONV-nonpush-sign-preopen",
    ]:
        assert parse_id(ref) is None


def test_minted_id_is_a_plain_string_for_every_downstream_purpose(kw):
    minted = mint_artifact_id("macro", **kw)
    assert isinstance(minted, str)
    assert "artifact_id: %s" % minted == "artifact_id: " + str(minted)
    assert minted == str(minted)
    assert {minted: 1}[str(minted)] == 1
