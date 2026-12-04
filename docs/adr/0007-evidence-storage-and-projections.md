# 0007 — Immutable evidence, content addressing, and the projection pattern

Date: 2026-12-04
Status: Accepted
Stage: 4

## Context

A retrieval attempt produces more evidence than a schema wants to model
up front: status line, headers, TLS details, the redirect chain, timings,
every SSRF decision, the adapter's own diagnostics, and the body. Stage 6's
Cloudflare diagnostics will read fields from that record that Stage 4 cannot
predict, and Stage 10's validation will re-derive conclusions from attempts
captured months earlier.

Three forces pull against each other:

1. **Diagnosis needs the whole record.** The legacy system stored a reduced
   summary and repeatedly could not answer "why did you classify it that way?"
   after the fact (`docs/AUDIT.md` R-08). An answer that cannot be re-derived
   from stored evidence is an opinion.
2. **Querying needs columns.** "Every origin whose retrieval was challenged in
   this run" must not be a JSON scan over millions of rows.
3. **Re-analysis must not refetch.** Changing the parser must not mean asking
   every origin again. That is both impolite and a different measurement:
   the document may have changed.

The options considered were a fully normalised schema, a JSON document per
attempt, or a document plus derived columns.

## Options

### A. Fully normalised attempt schema

Every header, hop and timing as rows. Queryable everywhere, and strongly
typed. Rejected: the shape is not yet known. Stage 6 would need a migration
per diagnostic signal, and an attempt captured before that migration would
have no place to put the field it already carried, so historical evidence
would be silently poorer than new evidence.

### B. One JSON document per attempt, nothing else

Simple and lossless. Rejected on force 2: the common queries — count by status,
list challenged origins in a run, find attempts needing reparse — become table
scans, and neither SQLite nor Postgres will index what it cannot see.

### C. Document as the authority, scalar columns and child rows as a projection

Chosen. The `AdapterExecution` JSON document is the record of what happened.
A small set of scalar columns (`status`, `http_status`, `provider`,
`challenge_class`, `final_url`, `duration_ms`, `raw_sha256`) and the
`redirect_hops` rows are **derived from that document in the same
transaction**.

The usual objection to a projection is drift. It does not apply here, because
**an attempt is immutable**: it is written once, never updated. There is no
second write that could update the document and forget the columns. A test
asserts the projection matches the document for every attempt it writes, and
`AdapterExecution` is reconstructed from the document on read, never from the
columns.

## Decision

1. **Raw bodies are content-addressed and stored once.** SHA-256 of the exact
   bytes is the primary key of `raw_documents`. Two origins serving identical
   robots.txt files share one row; so do a thousand captures of an unchanged
   file, which is what makes history affordable. The body is capped at
   512 KiB with a `truncated` flag — RFC 9309 §2.5 requires parsing at least
   500 KiB, so a document truncated at the cap is still parseable to the extent
   the RFC demands, and the flag says the rest was discarded rather than absent.
2. **Bytes, not text.** The body is stored as it arrived. Encoding detection is
   a parse-time concern and a parse-time *finding*; decoding on the way in would
   throw away the evidence needed to report a mis-declared charset or a BOM.
3. **`AdapterExecution` is authoritative.** `SqlAttemptRepository.add` strips
   the body from the document (it is in `raw_documents`, keyed by digest),
   stores the rest as JSON, and writes the projection in the same transaction.
   `_to_record` rehydrates the body reference on read.
4. **Attempts are append-only.** No code path updates an attempt row. A retry
   is a new attempt with its own id, so the sequence of attempts for a resource
   is itself evidence.
5. **Re-analysis reads stored bytes, keyed by parser version.**
   `documents_needing_reparse` finds documents whose newest `ParseResult` was
   produced by an older parser version. Changing the parser and re-running
   touches no network at all.
6. **The analysis child tables are deferred to Stage 8.** The ER model's
   normalised groups, rules, bot policies and findings tables are built with
   the parser that populates them. Stage 4 stores the parse result as a
   document for the same reason as above: the shape is not settled, and
   guessing it now would mean migrating it later.
7. **Cookie values never enter evidence.** Names may — `__cf_bm` present is a
   provider signal and the diagnosis needs it — but the value after `=` is a
   session credential, is redacted on the way in, and `Finding` raises if a
   `cookie_name` basis carries a `=`.

## Consequences

**Good**

- An attempt from Stage 4 remains fully diagnosable by Stage 6 code that did
  not exist when it was captured; no field is lost because the schema lacked a
  column for it.
- Common queries hit indexed columns.
- Re-analysis is free and does not disturb any origin.
- Deduplication makes repeated capture of unchanged files cheap, which is the
  normal case for history.

**Bad, and accepted**

- A field only in the document is not indexable without a migration that adds
  it to the projection. Accepted: that migration can backfill from the
  documents already stored, which option A could not.
- `truncated` must be checked wherever a parse result is interpreted. A
  truncated document can produce a *wrong* policy, not merely an incomplete
  one, if the discarded tail held the matching rule. Every consumer must treat
  it as a reason to qualify a conclusion.
- The projection must be written by the repository, not by the caller. That is
  enforced by the repository being the only writer of attempt rows.
- SQLite stores JSON as text, so a document query is a scan there. Acceptable:
  document queries are for diagnosis of a known origin, not for listings.

## Verification

- `tests/integration/test_repositories.py` — the projection matches the
  document, including the `redirect_hops` rows; a body is retrievable by digest
  after a round trip; identical bodies from two origins produce one row; the
  `truncated` flag survives; `documents_needing_reparse` selects on parser
  version.
- `tests/unit/test_codec.py` — the JSON codec is lossless and strict: byte-exact
  bodies including invalid UTF-8, naive datetimes refused, unknown fields
  refused, ambiguous unions refused.
- `tests/integration/test_migrations.py` — `compare_metadata` reports no drift
  between the models and the migration head.

## References

- `src/robots_intel/infrastructure/persistence/tables.py`
- `src/robots_intel/infrastructure/persistence/repositories.py`
- `src/robots_intel/infrastructure/persistence/codec.py`
- `docs/AUDIT.md` R-08 (legacy evidence was not re-derivable)
- RFC 9309 §2.5 (500 KiB parse minimum)
