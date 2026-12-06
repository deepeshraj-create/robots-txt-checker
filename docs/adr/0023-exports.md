# ADR 0023 — Exports: four formats from storage, streamed, recorded

- **Status:** proposed (Stage 9c, 2026-12-07), awaiting review
- **Builds on:**
  - [ADR 0022](0022-the-authenticated-api.md) §3 — the rebuilt read model, `StoredResults`;
  - ADR 0019 — the JSON report's history block;
  - ADR 0020 — analysis recomputed from stored bytes.
- **Brief §7.7:**
  - JSON (schema-versioned, JSON Schema committed);
  - CSV (one row per origin, separate CSVs for rules and bot policies);
  - XLSX (Summary, Origins, Bot Matrix, Rules, Warnings, Diagnostics, History; frozen headers,
    autofilter);
  - TXT;
  - large reports stream;
  - exports are recorded as ExportRecords.

## Decision

1. **Built from storage only.** `ExportRun` (application) hands origins to a writer one at a time
   from `StoredResults.iter_origins`. That method pages 200 origin rows at a time and rebuilds each
   origin from its stored attempts. No request is made, and nothing that was not stored is
   written.
2. **One writer per format** (`infrastructure/reporting/exports.py`), behind the `ReportWriter`
   protocol. Each writes to a temporary file beside its target and renames it only on success; a
   partial file is deleted.
3. **JSON = the CLI report, streamed.**
   - Each origin goes through `json_report.origin_document`, the function `build_report` uses, so
     a streamed export and an in-memory report cannot differ per origin.
   - Differences from the CLI report:
     - the `run` block is written last, because its counts are taken while streaming;
     - an `export` block records the export id and options;
     - `inputs.duplicates` is empty with a note, because a stored run does not keep collapsed
       duplicate rows.
   - `docs/api/report.schema.json` is generated from `infrastructure/reporting/report_schema.py`,
     so its enums come from the domain. It is committed and checked with
     `scripts/export_report_schema.py --check`.
   - Both producers are validated against the schema in tests.
4. **CSV = a ZIP of tables.** The tables are origins, rules, bot policies, warnings, findings,
   directives, plus history when asked. The columns are defined once in `reporting/tables.py` and
   shared with the XLSX writer. Each table streams to its own scratch file, and the files are then
   zipped with a README.
5. **XLSX.**
   - Written with openpyxl's write-only workbook, sheets in the brief's order.
   - Every sheet has the header row frozen at `A2` and an autofilter over its used range.
   - The Bot Matrix has one column per catalogue bot, with the origin's policy status beside the
     verdicts.
   - History and Diagnostics say in a row when they were excluded, so "excluded" never reads as
     "none".
6. **Untrusted text is defused, never altered silently.**
   - CSV: a text cell starting with `= + - @`, tab or CR is prefixed with `'`.
   - XLSX: every text cell is stored as a string type, never a formula, and XML-illegal
     characters become U+FFFD.
   - A cell longer than Excel's 32,767 characters is cut and says so.
7. **Wording that cannot over-claim.** The columns are `provider_indicated`,
   `sitemaps_declared_never_fetched` and `bot_verified`. TXT says "indicated, never confirmed".
   An unreadable origin's policy is `unknown`, and its bots' verdicts are `unknown`.
8. **Recorded and downloaded by id.**
   - An `ExportRecord` (existing `exports` table, no migration) stores the server-side path, never
     returned.
   - `GET /runs/{id}/exports/{export_id}/download` streams the file (`FileResponse`). The response
     is `nosniff`, `no-store` and an attachment.
   - The stored path must resolve inside `analysis.export_dir`, so a tampered row cannot serve
     another file. A missing file is 410 `export_file_missing`.
9. **201, not 202.** The export is complete when the request answers, so `POST` returns 201 with
   the record. This changes the Stage 3 contract deliberately.

## Consequences

- An export runs inside the request. Memory holds one origin at a time, but time grows with the
  run. No large run was timed: performance is Stage 10, and the brief's memory target is unmeasured
  (`docs/LIMITATIONS.md` §2.8).
- Verdicts are recomputed with the current parser and catalogue (ADR 0022 §3); a catalogue change
  is noted on the origin.
- `analysis.export_dir` (default `var/exports`, already git-ignored) grows until files are deleted.
  There is no retention policy yet.
- The JSON Schema types the top level, every per-origin field, retrieval, bots, catalogue bots and
  rules field by field. The deeper evidence blocks are typed as objects with their required keys.
