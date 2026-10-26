"""The ordering guard: what it catches, what it deliberately ignores, its cost.

The guard is tested by controlling the VAULT, never by moving a clock. That is
not squeamishness -- there is no supported way to hand this package a time, so a
test that faked one would be testing a path that does not exist.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from afrd_ids import (
    DuplicateIdError,
    OrderingGuardError,
    mint_artifact_id,
    mint_brief_id,
    scan_vault,
)
from conftest import write_note


def stamp(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) + delta).strftime("%Y%m%dT%H%M%SZ")


@pytest.fixture
def kw(empty_vault, tmp_path):
    return {"vault_root": empty_vault, "market_db": tmp_path / "absent.sqlite"}


# --------------------------------------------------------------------------
# it fires
# --------------------------------------------------------------------------

def test_guard_fires_on_a_future_artifact_id(empty_vault, kw):
    ahead = "MARKET_STRUCTURE-%s" % stamp(timedelta(hours=6))
    write_note(empty_vault / "afrd" / "research" / "note.md", artifact_id=ahead)

    with pytest.raises(OrderingGuardError) as exc:
        mint_artifact_id("market_structure", **kw)

    assert ahead in str(exc.value)
    assert exc.value.candidate in str(exc.value)
    assert exc.value.candidate.startswith("MARKET_STRUCTURE-")
    assert exc.value.existing.id == ahead


def test_guard_fires_on_a_future_brief_ref(empty_vault, kw):
    """The +12h bug's real shape: two briefs minted from a UTC+12 local clock."""
    ahead = "BRIEF-%s" % stamp(timedelta(hours=12))
    write_note(empty_vault / "afrd" / "briefs" / "b.md", brief_ref=ahead)

    with pytest.raises(OrderingGuardError) as exc:
        mint_brief_id(**kw)
    assert ahead in str(exc.value)


def test_guard_fires_across_id_types(empty_vault, kw):
    """One time-ordered space: a future brief blocks an artifact id and vice versa."""
    write_note(
        empty_vault / "afrd" / "briefs" / "b.md",
        brief_ref="BRIEF-%s" % stamp(timedelta(hours=3)),
    )
    with pytest.raises(OrderingGuardError):
        mint_artifact_id("statistician", **kw)


def test_guard_fires_on_a_registry_minted_by(empty_vault, kw):
    """`minted_by` in conventions.md is a real id claim living outside frontmatter."""
    ahead = "MARKET_STRUCTURE-%s" % stamp(timedelta(hours=4))
    (empty_vault / "afrd" / "system" / "conventions.md").write_text(
        "---\ntype: system\nstatus: draft\n---\n\n"
        "## Registry\n\n"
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


def test_guard_fires_on_an_artifact_id_with_a_trailing_comment(empty_vault, kw):
    """Plan notes annotate the id in place; the comment must not hide the claim."""
    ahead = "PATTERN_DISCOVERY-%s" % stamp(timedelta(hours=2))
    note = empty_vault / "afrd" / "discoveries" / "run-1-plan.md"
    note.parent.mkdir(parents=True)
    note.write_text(
        "---\n"
        "type: plan\n"
        "artifact_id: %s   # minted by the helper at commit (schema rule 13); "
        "clock warning below\n"
        "---\n\nbody\n" % ahead,
        encoding="utf-8",
    )
    assert scan_vault(empty_vault).latest.id == ahead
    with pytest.raises(OrderingGuardError) as exc:
        mint_artifact_id("pattern_discovery", **kw)
    assert exc.value.existing.id == ahead


def test_a_hash_without_preceding_space_is_not_a_comment(empty_vault):
    """YAML starts a comment only at ` #`; `X#y` is one value, and not an id."""
    write_note(
        empty_vault / "afrd" / "research" / "n.md",
        artifact_id="MACRO-20260828T135200Z#draft",
    )
    assert scan_vault(empty_vault).latest is None


def test_the_guard_message_names_both_ids_and_forbids_adjusting(empty_vault, kw):
    ahead = "MACRO-%s" % stamp(timedelta(hours=1))
    write_note(empty_vault / "afrd" / "research" / "n.md", artifact_id=ahead)
    with pytest.raises(OrderingGuardError) as exc:
        mint_artifact_id("macro", **kw)
    msg = str(exc.value)
    assert ahead in msg and exc.value.candidate in msg
    assert "not" in msg.lower() and "adjust" in msg.lower()


def test_nothing_is_returned_when_the_guard_fires(empty_vault, kw):
    """It raises. It does not return a nudged id, and it does not return None."""
    write_note(
        empty_vault / "afrd" / "research" / "n.md",
        artifact_id="MACRO-%s" % stamp(timedelta(hours=2)),
    )
    try:
        mint_artifact_id("macro", **kw)
    except OrderingGuardError:
        return
    pytest.fail("the guard did not fire")


# --------------------------------------------------------------------------
# it does not fire
# --------------------------------------------------------------------------

def test_guard_passes_against_past_ids(empty_vault, kw):
    write_note(
        empty_vault / "afrd" / "research" / "old.md",
        artifact_id="PATTERN_DISCOVERY-20260211T1418Z",
    )
    write_note(
        empty_vault / "afrd" / "briefs" / "b.md", brief_ref="BRIEF-20260904T223000Z"
    )
    assert mint_artifact_id("market_structure", **kw).startswith("MARKET_STRUCTURE-")


def test_guard_passes_on_an_empty_vault(kw):
    assert mint_brief_id(**kw).startswith("BRIEF-")


def test_guard_passes_when_the_vault_does_not_exist(tmp_path):
    minted = mint_artifact_id(
        "macro",
        vault_root=tmp_path / "no-such-vault",
        market_db=tmp_path / "absent.sqlite",
    )
    assert minted.startswith("MACRO-")


def _provoke_duplicate(empty_vault, kw, attempts=25):
    """Plant a note carrying the id THIS second, then mint in the same second.

    A retry loop rather than a faked clock: there is no supported way to hand
    this package a time, so a test that supplied one would be testing a path
    that does not exist. Each attempt loses only if the second rolls over
    between planting and minting, which a handful of attempts makes negligible.
    """
    note = empty_vault / "afrd" / "research" / "n.md"
    for _ in range(attempts):
        same = "MACRO-%s" % datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        write_note(note, artifact_id=same)
        try:
            mint_artifact_id("macro", **kw)
        except DuplicateIdError as exc:
            return same, exc
    pytest.fail("could not land two mints in the same second in %d attempts" % attempts)


def test_an_equal_id_is_a_hard_failure(empty_vault, kw):
    """A duplicate is an IDENTITY failure and nothing is returned.

    Equal ids do not sort wrongly, so this is not an ordering problem -- it is
    worse. Two artifacts under one id make `minted_by`, `supersedes` and every
    citation ambiguous, and no later reader can repair that.

    This used to warn and return the id anyway, because rule 9 leaves no in-band
    remedy: no counter, and auto-suffixing forbidden. Second precision supplies
    the remedy the warning was standing in for -- mint again in one second --
    so the refusal now has somewhere for the producer to go.
    """
    same, exc = _provoke_duplicate(empty_vault, kw)
    assert isinstance(exc, DuplicateIdError)
    assert exc.candidate == same
    assert exc.existing.id == same


def test_the_duplicate_message_names_both_ids(empty_vault, kw):
    same, exc = _provoke_duplicate(empty_vault, kw)
    msg = str(exc)
    assert msg.count(same) >= 2, "both the candidate and the existing id must appear"
    assert "identity" in msg.lower()
    assert "second" in msg.lower(), "the message must state the remedy"


def test_a_duplicate_is_caught_by_the_ordering_guard_except(empty_vault, kw):
    """`DuplicateIdError` subclasses `OrderingGuardError` on purpose: a caller
    guarding "this id must not be issued" wants one `except`, not two."""
    note = empty_vault / "afrd" / "research" / "n.md"
    for _ in range(25):
        same = "MACRO-%s" % datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        write_note(note, artifact_id=same)
        try:
            mint_artifact_id("macro", **kw)
        except OrderingGuardError as exc:
            assert isinstance(exc, DuplicateIdError)
            return
    pytest.fail("could not land two mints in the same second")


# --------------------------------------------------------------------------
# what it deliberately does not read
# --------------------------------------------------------------------------

def test_retired_ids_in_prose_tables_are_not_the_high_water_mark(empty_vault, kw):
    """Rule 13's adjustments table carries RETIRED ids in a "Was" column.

    The rule states they must not be read as evidence of when work ran. A
    text-wide grep would take the retired value as the vault high-water mark and
    block minting for hours against an id no artifact carries.
    """
    retired = "MARKET_STRUCTURE-%s" % stamp(timedelta(hours=9))
    corrected = "MARKET_STRUCTURE-20260905T0130Z"
    (empty_vault / "afrd" / "system" / "frontmatter_schema.md").write_text(
        "---\ntype: system\nstatus: draft\n---\n\n"
        "### 13. artifact_id timestamps are a claim about ordering\n\n"
        "| What it identifies | Was | Now |\n|---|---|---|\n"
        "| the consistency-chosen id | `%s` | `%s` |\n" % (retired, corrected),
        encoding="utf-8",
    )
    minted = mint_artifact_id("market_structure", **kw)
    assert minted.startswith("MARKET_STRUCTURE-")
    assert scan_vault(empty_vault).latest is None


def test_illustrative_example_refs_are_not_the_high_water_mark(empty_vault, kw):
    write_note(
        empty_vault / "afrd" / "briefs" / "b.md",
        brief_ref="BRIEF-EXAMPLE-%s" % stamp(timedelta(hours=8)),
    )
    assert scan_vault(empty_vault).latest is None
    assert mint_brief_id(**kw).startswith("BRIEF-")


def test_a_citation_in_a_notes_body_is_not_an_id_claim(empty_vault, kw):
    """Research-note bodies cite ids in prose. Only frontmatter keys are claims."""
    note = empty_vault / "afrd" / "research" / "n.md"
    write_note(note, artifact_id="MACRO-20260828T1352Z")
    note.write_text(
        note.read_text(encoding="utf-8")
        + "\n\nThis supersedes MACRO-%s in the earlier draft.\n"
        % stamp(timedelta(hours=7)),
        encoding="utf-8",
    )
    assert scan_vault(empty_vault).latest.id == "MACRO-20260828T1352Z"


def test_hidden_directories_are_skipped(empty_vault, kw):
    ahead = "MACRO-%s" % stamp(timedelta(hours=5))
    write_note(empty_vault / ".git" / "x.md", artifact_id=ahead)
    write_note(empty_vault / ".trash" / "y.md", artifact_id=ahead)
    assert scan_vault(empty_vault).latest is None
    assert mint_artifact_id("macro", **kw).startswith("MACRO-")


# --------------------------------------------------------------------------
# cost
# --------------------------------------------------------------------------

def test_a_notes_body_is_never_read(empty_vault):
    """The term that grows with the vault must stay a bounded head read."""
    body = "x" * 2_000_000
    note = empty_vault / "afrd" / "research" / "huge.md"
    write_note(note, artifact_id="MACRO-20260828T1352Z")
    note.write_text(note.read_text(encoding="utf-8") + body, encoding="utf-8")

    result = scan_vault(empty_vault)
    assert result.latest.id == "MACRO-20260828T1352Z"
    assert result.bytes_read < 10_000, (
        "read %d bytes for one note: the scan is reading bodies" % result.bytes_read
    )


def test_scan_reports_what_it_read(empty_vault):
    for i in range(20):
        write_note(
            empty_vault / "afrd" / "research" / ("n%02d.md" % i),
            artifact_id="MACRO-202608%02dT1352Z" % (i + 1),
        )
    result = scan_vault(empty_vault)
    assert result.files_scanned == 20
    assert result.ids_found == 20
    assert result.latest.id == "MACRO-20260820T1352Z"


def test_no_state_is_written_anywhere(empty_vault, kw):
    """No cache, no index, no lock file: a stale high-water mark is worse than none."""
    before = {p.relative_to(empty_vault) for p in empty_vault.rglob("*")}
    mint_artifact_id("macro", **kw)
    mint_brief_id(**kw)
    assert {p.relative_to(empty_vault) for p in empty_vault.rglob("*")} == before
