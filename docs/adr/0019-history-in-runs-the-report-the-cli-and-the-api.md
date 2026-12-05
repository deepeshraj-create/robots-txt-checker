# ADR 0019 — History in runs, the report, the CLI and the API

- **Status:** accepted (Stage 7e, 2026-12-05)
- **Builds on:** [ADR 0017](0017-robots-txt-history-from-the-archives.md) (collection and storage),
  [ADR 0018](0018-snapshot-diffs-and-the-policy-timeline.md) (diffs and the timeline),
  [ADR 0016](0016-certificate-transparency-and-the-common-crawl-index.md) (what is sent to a third party)

## Context

Stages 7c and 7d built archive collection, storage, diffs and the per-bot timeline, but nothing
called them: `history.enabled` was warned about at startup and did nothing. Brief §7.6 and the
API contract (`/origins/{id}/history`, `/origins/{id}/history/diff`) need them reachable. Three
questions had to be settled:

1. which origins in a run get history;
2. what may be sent to a public archive;
3. what the API diffs, and from where.

## Decision

### 1. Input origins only, after the live analysis

`AnalyseRun` collects history for an **input** origin, after its live analysis has been stored,
when `HistoryOptions.enabled` is on. It then stores the outcome (`store_history`) in its own unit
of work and explains it (`ExplainHistory`, storage only) with the run's agents, probe paths and
parser profile. The result is `RunResult.history` and `RunResult.history_changes`, keyed by
origin.

An additional origin found by discovery is one hop from the evidence. Its live robots.txt is
analysed, but its history was not asked for, so the archives are not asked about it. This keeps
the third-party questions a run asks proportional to what the operator typed.

History is collected whatever the live result was: the legacy tree's "only when UNKNOWN" rule is
not kept (REUSED, Stage 7c). The live result is never altered. It is the last point of the
timeline, labelled `live`.

### 2. Never an IP address or a single-label name

`domain/history/snapshots.py` `archive_refusal` answers "not asked" for an IP literal or a
single-label name (`localhost`, an intranet host). `CollectHistory` checks it before any source is
called. Each switched-on archive gets an `ArchiveReport` carrying the reason, and the status is
`not_requested`, not `source_unavailable`: the archive did not fail, it was not asked.

This is the line ADR 0016 drew for Certificate Transparency and the Common Crawl index. A public
archive holds nothing useful for a private address, and the question itself would disclose one.
A side effect is that a run against the loopback fixture can never reach a real archive. That is
proven with the container's own unpatched archive sources.

### 3. Report, CLI, API

- **JSON report:** each origin has a `history` block, or `null` when history was off. The block
  carries status, a note, the per-archive reports, the kept snapshots (with `raw_sha256` or the
  fetch error), the unreadable count, the diffs and the per-bot timeline. Each period has a
  `summary` from `PolicyPeriod.describe()`.
- **CLI:** `analyse --history` uses the configured archives. `--archive wayback|cc` is
  repeatable, replaces the configured choice and implies `--history`. `--max-snapshots N` is
  clamped to at least 1. The summary prints the status, one line per archive and one line per
  timeline period.
- **API:**
  - `GET /api/v1/origins/{id}/history` lists the stored snapshots, oldest first. The list is empty
    for an origin with none; an unknown origin is a 404.
  - `GET /api/v1/origins/{id}/history/diff?from_sha256=…&to_sha256=…&agent=…` diffs two of **this
    origin's** versions. A version is an archived snapshot's `raw_sha256` or the latest live body.
    A hash that is not one of them is a 404, so the endpoint can never diff arbitrary stored
    documents.
  - Both routes read storage only and make no request.
  - `HistorySnapshotOut` gained `archive`, `original_url`, `truncated` and `error`.
    `HistoryDiffOut` gained `readable` and `bots` (one line per changed bot). The committed
    OpenAPI document was regenerated.

### 4. The startup warning is lifted

`history.enabled` is no longer in the "not implemented yet" list. Passive DNS remains there.

## Consequences

- A run with history makes, per input domain-name origin, the archive requests of ADR 0017 and
  nothing else. The origin itself still receives only `/robots.txt`; a test checks the fixture
  server's log.
- History adds latency to a run: archive answers are slow and the Common Crawl index often answers
  502/504. Collection is sequential per origin, inside the run. A background job is Stage 9.
- `/history/diff` defaults to the `*` token. A caller wanting GPTBot passes `agent=GPTBot`; the
  timeline in the report uses the run's agents.
- The history of discovered origins is not collected. If wanted, it is a separate, explicit run
  with those origins as inputs.
