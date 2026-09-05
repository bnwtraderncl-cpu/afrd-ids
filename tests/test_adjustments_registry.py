"""`id_adjustments.md`: the guard reads `id`, and must never read `superseded_id`.

WHY THIS FILE EXISTS
--------------------
The guard reads id-bearing YAML keys and never scans text, which is what keeps
the retired "Was" column in `frontmatter_schema.md` rule 13 out of the
high-water mark. That was the right call, and it left adjustment records as a
class of id claim nothing could check: the corrected values were real, current
ids, and no key held them.

`afrd/system/id_adjustments.md` gives them a key. Its `id` is the id as it now
stands and IS read. Its `superseded_id` is retired and must NOT be -- and in
this registry the retired value is routinely LATER than the one that replaced
it, because a -12h correction moves an id backwards. Reading one would block
minting for hours against an id no artifact carries, which is the exact failure
the key-based design prevents everywhere else.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from afrd_ids import OrderingGuardError, mint_artifact_id, scan_vault

FRONT = "---\ntype: system\nstatus: draft\n---\n\n# AFRD ID Adjustments Registry\n\n"


def stamp(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) + delta).strftime("%Y%m%dT%H%M%SZ")


def write_registry(vault: Path, body: str) -> Path:
    path = vault / "afrd" / "system" / "id_adjustments.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FRONT + body, encoding="utf-8")
    return path


@pytest.fixture
def kw(empty_vault, tmp_path):
    return {"vault_root": empty_vault, "market_db": tmp_path / "absent.sqlite"}


# --------------------------------------------------------------------------
# the load-bearing one
# --------------------------------------------------------------------------

def test_a_superseded_id_cannot_become_the_high_water_mark(empty_vault, kw):
    """A retired value nine hours in the future must not block a mint."""
    retired = "MARKET_STRUCTURE-%s" % stamp(timedelta(hours=9))
    write_registry(
        empty_vault,
        "```yaml\n"
        "- id: MARKET_STRUCTURE-20260905T013000Z\n"
        "  identifies: >-\n"
        "    the consistency-chosen id\n"
        "  superseded_id: %s\n"
        "  adjusted: 2026-09-05\n"
        "  status: corrected\n"
        "```\n" % retired,
    )

    latest = scan_vault(empty_vault).latest
    assert latest is not None, "the current value must still be read"
    assert latest.id == "MARKET_STRUCTURE-20260905T013000Z"
    assert latest.key == "id"
    assert latest.id != retired

    # And the mint goes through, rather than being blocked for nine hours.
    assert mint_artifact_id("macro", **kw).startswith("MACRO-")


def test_a_superseded_id_inside_prior_adjustments_is_not_read_either(empty_vault, kw):
    """The chain that preserves a double adjustment is retired values too."""
    retired = "MARKET_STRUCTURE-%s" % stamp(timedelta(hours=7))
    write_registry(
        empty_vault,
        "```yaml\n"
        "- id: MARKET_STRUCTURE-20260905T013000Z\n"
        "  superseded_id: MARKET_STRUCTURE-20260905T0130Z\n"
        "  adjusted: 2026-09-05\n"
        "  status: chosen\n"
        "  prior_adjustments:\n"
        "    - superseded_id: %s\n"
        "      adjusted: 2026-09-05\n"
        "      reason: >-\n"
        "        Corrected by -12h.\n"
        "    - superseded_id: null\n"
        "      adjusted: 2026-09-05\n"
        "      reason: >-\n"
        "        Chosen for consistency, not observed.\n"
        "```\n" % retired,
    )

    assert scan_vault(empty_vault).latest.id == "MARKET_STRUCTURE-20260905T013000Z"
    assert mint_artifact_id("macro", **kw).startswith("MACRO-")


def test_the_registry_as_it_really_is_reads_only_the_current_values(empty_vault, kw):
    """The live file's shape: every superseded value is LATER than its current
    one, because a -12h correction moves an id backwards. Reading the wrong key
    here does not fail subtly -- it picks 12 hours in the future, every time."""
    write_registry(
        empty_vault,
        "```yaml\n"
        "- id: BRIEF-20260904T223000Z\n"
        "  superseded_id: BRIEF-20260904T2230Z\n"
        "  adjusted: 2026-09-05\n"
        "  status: corrected\n"
        "  prior_adjustments:\n"
        "    - superseded_id: BRIEF-20260905T1030Z\n"
        "      adjusted: 2026-09-05\n"
        "```\n\n"
        "```yaml\n"
        "- id: MARKET_STRUCTURE-20260905T001000Z\n"
        "  superseded_id: MARKET_STRUCTURE-20260905T0010Z\n"
        "  adjusted: 2026-09-05\n"
        "  status: corrected\n"
        "  prior_adjustments:\n"
        "    - superseded_id: MARKET_STRUCTURE-20260905T1210Z\n"
        "      adjusted: 2026-09-05\n"
        "```\n\n"
        "```yaml\n"
        "- id: MARKET_STRUCTURE-20260905T013000Z\n"
        "  superseded_id: MARKET_STRUCTURE-20260905T0130Z\n"
        "  adjusted: 2026-09-05\n"
        "  status: chosen\n"
        "  prior_adjustments:\n"
        "    - superseded_id: MARKET_STRUCTURE-20260905T1330Z\n"
        "      adjusted: 2026-09-05\n"
        "```\n",
    )

    result = scan_vault(empty_vault)
    found = sorted(e.id for e in [result.latest] if e)
    assert result.ids_found == 3, "one id per entry, not one per id-shaped string"
    assert found == ["MARKET_STRUCTURE-20260905T013000Z"]
    assert all(e.key == "id" for e in [result.latest])


# --------------------------------------------------------------------------
# the other half: `id` IS read
# --------------------------------------------------------------------------

def test_a_current_id_in_the_registry_holds_the_high_water_mark(empty_vault, kw):
    """The gap this registry closes. A corrected id is a real id claim, and no
    filed note carries `MARKET_STRUCTURE-20260905T013000Z` as an artifact_id."""
    ahead = "MARKET_STRUCTURE-%s" % stamp(timedelta(hours=6))
    write_registry(
        empty_vault,
        "```yaml\n"
        "- id: %s\n"
        "  superseded_id: MARKET_STRUCTURE-20260905T0130Z\n"
        "  adjusted: 2026-09-05\n"
        "  status: corrected\n"
        "```\n" % ahead,
    )

    with pytest.raises(OrderingGuardError) as exc:
        mint_artifact_id("market_structure", **kw)
    assert exc.value.existing.id == ahead
    assert exc.value.existing.key == "id"


# --------------------------------------------------------------------------
# `id` is scoped to this one file
# --------------------------------------------------------------------------

def test_an_id_key_in_another_system_file_is_not_an_ordering_claim(empty_vault, kw):
    """`id` is generic. A future registry using it for something that is not an
    artifact id must not silently become an ordering claim."""
    ahead = "MACRO-%s" % stamp(timedelta(hours=8))
    (empty_vault / "afrd" / "system" / "conventions.md").write_text(
        "---\ntype: system\nstatus: draft\n---\n\n"
        "```yaml\n- id: %s\n  status: provisional\n```\n" % ahead,
        encoding="utf-8",
    )
    assert scan_vault(empty_vault).latest is None
    assert mint_artifact_id("macro", **kw).startswith("MACRO-")


def test_minted_by_is_still_read_in_the_conventions_registry(empty_vault, kw):
    """Scoping `id` must not have narrowed what was already being read."""
    ahead = "MARKET_STRUCTURE-%s" % stamp(timedelta(hours=4))
    (empty_vault / "afrd" / "system" / "conventions.md").write_text(
        "---\ntype: system\nstatus: draft\n---\n\n"
        "```yaml\n"
        "- ref: CONV-nonpush-sign-preopen\n"
        "  minted_by: %s\n"
        "  status: provisional\n"
        "```\n" % ahead,
        encoding="utf-8",
    )
    with pytest.raises(OrderingGuardError) as exc:
        mint_artifact_id("macro", **kw)
    assert exc.value.existing.key == "minted_by"


def test_a_registry_with_no_entries_is_not_an_error(empty_vault, kw):
    write_registry(empty_vault, "No adjustments have been recorded.\n")
    assert scan_vault(empty_vault).latest is None
    assert mint_artifact_id("macro", **kw).startswith("MACRO-")
