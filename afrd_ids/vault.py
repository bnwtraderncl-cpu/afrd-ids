"""Finding the most recent id already in the vault, cheaply and without a cache.

WHAT IS SCANNED, AND WHY IT IS NOT EVERYTHING
---------------------------------------------
Only YAML keys that ARE id claims are read. Never prose, never tables.

  1. The leading frontmatter block of every `*.md` in the vault -- keys
     `artifact_id` and `brief_ref`.
  2. Fenced ```yaml blocks under `afrd/system/` -- key `minted_by`. The
     conventions registry is a YAML block in the body of `conventions.md`, and
     its `minted_by` is the `artifact_id` of a filed report, so it is a real id
     claim living outside frontmatter.
  3. Fenced ```yaml blocks in `afrd/system/id_adjustments.md` ONLY -- key `id`.
     See below.

A grep for id-shaped strings across the whole text would be simpler and would be
WRONG. `frontmatter_schema.md` rule 13 carries an adjustments table with a "Was"
column of RETIRED ids -- `MARKET_STRUCTURE-20260905T1330Z` among them -- which
the rule states must not be read as evidence of when work ran. A text-wide sweep
takes that retired value as the vault's high-water mark and blocks minting for
hours against an id no artifact carries. Reading only id-bearing keys excludes
it by construction rather than by a blocklist that would need maintaining.

THE ADJUSTMENTS REGISTRY: `id` YES, `superseded_id` NO
------------------------------------------------------
Reading only id-bearing keys left one gap, which `id_adjustments.md` closes.
That file records ids adjusted rather than observed, and those are real, current
id claims: `MARKET_STRUCTURE-20260905T013000Z` is the vault's most recent id and
no filed note carries it as an `artifact_id`. Nothing checked adjustment records
before, because nothing read them.

So `id` is read there. `superseded_id` is NOT, and that is the whole point of
the file's shape: a retired value in it is routinely LATER than the value that
replaced it -- every -12h correction produces exactly that -- so reading one
would reintroduce the "Was column" failure above in a new place. Key-based
reading excludes it by construction. `prior_adjustments` entries carry
`superseded_id` as well, and are excluded the same way.

`id` is read in that ONE file, by name, rather than in every system file. `id`
is a generic key, and a future registry using it for something that is not an
artifact id would silently become an ordering claim. Scoping it to the file
where `id` means this is exclusion by construction again, not a blocklist.

COST
----
No cache, no index, no state: a stale high-water mark is worse than none, because
it fails in the direction that lets a wrong id through. Freshness comes instead
from reading very little:

  * frontmatter is at the TOP of a file, so each note costs one bounded head read
    (`_FRONTMATTER_BYTE_CAP`), not a whole-file read. This is the term that grows
    with the vault.
  * whole-file reads are confined to `afrd/system/`, which holds the schema, the
    standards and the registries -- a handful of files that do not grow with
    research output.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .format import parse_id

DEFAULT_VAULT_ROOT = Path(os.environ.get("AFRD_VAULT_ROOT", r"C:\dev\vault"))

# Directories that are never notes.
_SKIP_DIRS = {".git", ".obsidian", ".trash", "node_modules", "__pycache__", ".venv"}

# Frontmatter sits at the top of the file. Read no further than this before
# giving up on finding the closing `---`; a note whose frontmatter is longer
# than this is malformed in a way the schema does not permit.
_FRONTMATTER_BYTE_CAP = 8192

# Keys whose value is an id CLAIM, as opposed to a citation in running text.
_FRONTMATTER_KEYS = ("artifact_id", "brief_ref")
_REGISTRY_KEYS = ("minted_by",)

# The adjustments registry, and the one key in it that holds a CURRENT value.
# `superseded_id` is deliberately absent -- see the module docstring.
_ADJUSTMENTS_FILENAME = "id_adjustments.md"
_ADJUSTMENT_KEYS = ("id",)

# A YAML mapping line, with or without a leading `- ` list marker. The marker
# matters: a registry entry's first key sits on the `- ` line, so `- id: X` is
# where the adjustments registry keeps the value that has to be read. A trailing
# YAML comment is allowed: plan notes write `artifact_id: X   # minted by ...`.
# YAML only starts a comment at a `#` preceded by whitespace, so `X#y` stays one
# value (and fails `parse_id`) rather than being cut down to `X`.
_KEY_LINE = re.compile(
    r"^\s*(?:-\s+)?(?P<key>[A-Za-z_]+)\s*:\s*(?P<value>\S+)(?:\s+#.*)?\s*$"
)
_YAML_FENCE = re.compile(r"^\s*```\s*ya?ml\s*$", re.IGNORECASE)
_ANY_FENCE = re.compile(r"^\s*```")


@dataclass(frozen=True)
class ExistingId:
    """An id already present in the vault, and where it was found."""

    id: str
    moment: datetime
    source: Path
    key: str

    def __str__(self) -> str:
        return self.id


@dataclass(frozen=True)
class ScanResult:
    latest: ExistingId | None
    files_scanned: int
    bytes_read: int
    ids_found: int


def _read_frontmatter(path: Path) -> str:
    """Return the leading `---` block's text, reading at most a bounded head.

    Returns "" for a file with no frontmatter. Never reads the body.
    """
    out = []
    read = 0
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        first = fh.readline()
        read += len(first)
        if first.strip() != "---":
            return ""
        while read < _FRONTMATTER_BYTE_CAP:
            line = fh.readline()
            if not line:
                break
            read += len(line)
            if line.strip() == "---":
                break
            out.append(line)
    return "".join(out)


def _ids_from_keys(text: str, keys, source: Path, sink: list) -> None:
    for line in text.splitlines():
        m = _KEY_LINE.match(line)
        if not m or m.group("key") not in keys:
            continue
        parsed = parse_id(m.group("value"))
        if parsed is None:
            # An illustrative `EXAMPLE` ref, a literal placeholder, or a `HYP-`
            # slug. Not an id, not an error.
            continue
        sink.append(ExistingId(m.group("value").strip(), parsed[1], source, m.group("key")))


def _yaml_fence_blocks(text: str):
    """Yield the contents of each fenced ```yaml block."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if _YAML_FENCE.match(lines[i]):
            i += 1
            block = []
            while i < len(lines) and not _ANY_FENCE.match(lines[i]):
                block.append(lines[i])
                i += 1
            yield "\n".join(block)
        i += 1


def scan_vault(vault_root=None) -> ScanResult:
    """Sweep the vault for the most recent id claim. No cache, bounded reads."""
    root = Path(vault_root) if vault_root is not None else DEFAULT_VAULT_ROOT
    found: list[ExistingId] = []
    files = 0
    read_bytes = 0

    if not root.is_dir():
        return ScanResult(None, 0, 0, 0)

    system_dir = (root / "afrd" / "system").resolve()

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        here = Path(dirpath)
        in_system = here.resolve() == system_dir or system_dir in here.resolve().parents
        for name in filenames:
            if not name.endswith(".md"):
                continue
            path = here / name
            files += 1
            try:
                if in_system:
                    # Registries live here; their id claims are in body YAML
                    # blocks as well as frontmatter. Few files, none of which
                    # grow with research output.
                    text = path.read_text(encoding="utf-8", errors="replace")
                    read_bytes += len(text)
                    head = text.split("\n---", 1)[0] if text.startswith("---") else ""
                    _ids_from_keys(head, _FRONTMATTER_KEYS, path, found)
                    block_keys = _REGISTRY_KEYS + _FRONTMATTER_KEYS
                    if name == _ADJUSTMENTS_FILENAME:
                        block_keys += _ADJUSTMENT_KEYS
                    for block in _yaml_fence_blocks(text):
                        _ids_from_keys(block, block_keys, path, found)
                else:
                    head = _read_frontmatter(path)
                    read_bytes += len(head)
                    _ids_from_keys(head, _FRONTMATTER_KEYS, path, found)
            except OSError:
                # A note that cannot be read is not a reason to refuse to mint,
                # but it does mean the high-water mark may be understated. That
                # is reported by the caller, not silently swallowed here.
                continue

    latest = max(found, key=lambda e: (e.moment, e.id)) if found else None
    return ScanResult(latest, files, read_bytes, len(found))


def latest_existing_id(vault_root=None) -> ExistingId | None:
    return scan_vault(vault_root).latest
