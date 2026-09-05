# afrd-ids

The one place an AFRD `artifact_id` or `brief_ref` is derived.

```python
from afrd_ids import mint_artifact_id, mint_brief_id

aid = mint_artifact_id("market_structure")   # MARKET_STRUCTURE-20260905T0408Z
bid = mint_brief_id()                        # BRIEF-20260905T0408Z

for w in aid.warnings:                       # rule 13: the producer must surface these
    report.add_finding_note(w)
```

The returned value is a `str` subclass, so it drops into frontmatter, f-strings
and YAML exactly like the plain string the schema describes, while still
carrying `.warnings`, `.clock` and `.scan`.

Diagnostics, minting nothing:

```
python -m afrd_ids check
```

## Why it exists

`afrd/system/frontmatter_schema.md` rule 13 makes the timestamp in an
`artifact_id` a claim that it orders correctly against every other artifact in
the vault. Nothing else establishes sequence, and a wrong clock breaks that
claim **silently** — a wrong id and a right id are the same shape, so no format
rule can tell them apart.

A recent bug had producers read the **local** clock (UTC+12) and append `Z`,
minting four ids twelve hours in the future. The machine clock was correct; the
derivation was not. The fix is not a stricter format. It is to have exactly one
derivation, checked.

## What it guarantees

**UTC, from one clock read.** `datetime.now(timezone.utc)`, in `format.py`, and
nowhere else. No public function takes a time, a timezone, or a pre-formatted
stamp. `format_stamp` *refuses* a naive or non-UTC datetime rather than
converting one, because converting is what made the original bug invisible:
it produces the right id from the wrong input and leaves nothing to notice.
`tests/test_no_local_time.py` asserts all of this against the package source.

**The schema's format, not one invented here.** `PRODUCER-YYYYMMDDTHHMMZ` and
`BRIEF-YYYYMMDDTHHMMZ`, minute precision, no counter, producer prefix uppercased.
`tests/test_format.py` checks minted ids against a pattern transcribed from the
schema and against the ids already filed in the vault.

**Ordering guard.** Before returning, the vault is scanned for the most recent
existing id. If the candidate would sort earlier, `OrderingGuardError` is raised
with both ids and nothing is returned. Rule 13 forbids the obvious repair, so the
guard does not nudge the timestamp forward: an adjusted id cannot be told from an
observed one.

**Clock cross-check.** The harvester's `runs.offset_evidence` already records,
per run, this host's UTC measured against the broker's tick stream. That is
compared against the system clock on every mint. A material disagreement still
mints — rule 13 says mint what the clock said and declare the doubt separately —
and returns a warning the caller must surface.

## What the ordering guard reads, and what it does not

Only YAML keys that **are** id claims:

| Where | Keys |
|---|---|
| the leading frontmatter block of every `*.md` in the vault | `artifact_id`, `brief_ref` |
| fenced ```` ```yaml ```` blocks under `afrd/system/` | `minted_by` (and the two above) |

Never prose, never tables. A text-wide grep for id-shaped strings would be
simpler and would be **wrong**: rule 13's adjustments table carries a "Was"
column of retired ids, including `MARKET_STRUCTURE-20260905T1330Z`, which the
rule states must not be read as evidence of when work ran. A text sweep of this
vault today returns exactly that value as the high-water mark and blocks minting
for hours against an id no artifact carries. Reading only id-bearing keys
excludes it by construction rather than by a blocklist someone has to maintain.

The same reasoning excludes `MARKET_STRUCTURE-20260905T0130Z`, which the schema
records as "a reading of no clock at all" and which is not the `artifact_id` of
any filed note.

### Cost

No cache, no index, no state. A stale high-water mark is worse than none: it
fails in the direction that lets a wrong id through. Freshness comes from
reading very little instead —

* frontmatter is at the **top** of a file, so the term that grows with the vault
  is one bounded head read per note (8 KB cap), not a whole-file read;
* whole-file reads are confined to `afrd/system/` — the schema, the standards
  and the registries, a handful of files that do not grow with research output.

Measured: **5 ms** over the vault as it stands (16 notes, 102 KB read, 13 id
claims), and **~130 ms** over a synthetic 2 000-note / 40 MB vault, of which
98 KB is read. Roughly 65 µs per note, dominated by the file open rather than by
the bytes.

## What the clock cross-check can and cannot catch

It catches sub-grid drift (a large `residual_seconds` on an accepted
`tick_vs_utc` estimate), a clock that has moved **backwards** past a run the
broker feed vouched for, and **staleness** — reported explicitly, because "no
recent evidence" is not "clock fine".

It does **not** catch a gross host-clock error that was already in force when the
last harvest ran: `detect_offset` rounds the observed delta to a 15-minute grid,
so a whole-hour host error is absorbed into the chosen offset and leaves the
residuals small. What happens instead is that the harvester's own timezone check
fails and the run **aborts without writing evidence**. A gross host error
therefore does not produce misleading evidence; it stops producing evidence. That
is why staleness is a warning here and not a footnote.

The database is opened read-only with a short busy timeout, and every failure
path — absent, locked, empty, corrupt, no `runs` table, malformed JSON — returns
`status="unavailable"` and **mints anyway**. A helper that cannot issue an id
because a database is busy is worse than the problem it solves.

## Where it sits

```
C:\dev\vault\           notes. read-only from here.
C:\dev\afrd-data\       the MT5 harvester. its sqlite is read-only from here,
                        through the storage contract in its own db.py docstring.
C:\dev\afrd-ids\        this.
```

This package writes to neither. Paths default to those above and are overridable
per call or by `AFRD_VAULT_ROOT` / `AFRD_MARKET_DB`.

Producers are **not** yet wired to this. That is a separate step.

## Tests

```
python -m pytest tests -q
```

Requires `pytest`. No other dependency; standard library only.
