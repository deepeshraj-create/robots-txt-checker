# ADR 0027: A run hands each origin on as it is stored, and keeps only a summary

- **Status:** implemented on 2026-12-08 as Stage 10 Fix 2, on the user's approval of Option D
  from the Fix 2 investigation; **committed** on 2026-12-08 as `e4c57b9` (parent `c70bee2`), with
  the user's approval.
- **Authorised by:** the user's approval of Fix 2, Option D (2026-12-08), which fixed three
  choices: compact, non-retaining execution is the default; `retain_analyses=True` is the explicit
  opt-in; the CLI's output, including the JSON report byte for byte, is unchanged.
- **Scope:** `application/use_cases/analyse_run.py`, `infrastructure/reporting/json_report.py`,
  `interfaces/cli/main.py`, `benchmarks/run_platform.py`, `benchmarks/cloudflare.py` (opt-in
  only), tests. No migration, no dependency, no API change, no change to the queued path.

## Context

Stage 10 T2 (A9) asks for peak RSS under 500,000,000 bytes in each run. The queued path peaked at
about 200 MB; the synchronous path (`AnalyseRun.__call__`, which the CLI uses) peaked at
679–763 MB for 1,000 origins. The investigation measured why: `__call__` appended every
`OriginAnalysis` to a list and returned it in `RunResult`. That is about 553 KB per Mix A origin,
almost all of it parse and rule objects, and nothing else kept it alive. A scratch prototype that
kept a small tuple instead peaked at 155–158 MB.

Every caller needs the full analysis of an origin, but only one origin at a time:

- the CLI summary prints a block per origin, then totals;
- the CLI JSON report (`render_json`) built the **whole** document in memory. For 1,000 Mix A
  origins it measured **5,510,934,528 bytes** peak and a 923 MB file;
- the benchmark harness and the run state need only statuses and counts.

Reading the analyses back from storage instead (Option C) was rejected because it changes the
output. A rebuilt analysis has no skipped adapters, no stop reason and only the passive diagnosis
(`stored_results.py`). It also re-parses every file.

## Decision

1. **`AnalyseRun.__call__` takes a `consumer` and `retain_analyses` (default `False`).**
   - Each origin is handed to the consumer as a `CompletedOrigin` after its unit of work is
     committed and, for an input, after its history is stored. A `CompletedOrigin` carries the
     analysis, the origin id, the discovery outcome (`None` when discovery is off, as
     `RunResult.discovery` has no entry then), the history and the history changes.
   - The order is unchanged: inputs, then additional origins.
   - The run then drops the analysis unless the caller asked to keep it.
2. **`RunResult` gains `origins: tuple[OriginSummary, ...]`.**
   - An `OriginSummary` holds the key, the kind, the origin id, readable, succeeded, the
     retrieval and policy statuses and the stop reason.
   - `completed`, `failed`, the new `readable` and `input_summaries`, and the run's final state
     are computed from the summaries.
   - `analyses` and `inputs` keep their meaning but are empty unless `retain_analyses=True`.
   - A result built from analyses alone (a stored run, a fixture) derives its summaries from
     them, so `StoredResults` and the report writers are unchanged.
   - `discovery`, `history` and `history_changes` are kept as before.
3. **The CLI describes each origin as it arrives.**
   - Its summary lines go to an in-memory text buffer.
   - Its report block goes to `ReportStream`, an anonymous temporary spool, through the same
     `origin_document` as before.
   - After the run, the report is written: the head, then the spool, indented to the depth
     `json.dumps` gives it. It goes to `--output` through a temporary file renamed into place, as
     the exports write. Then the summary is printed.
   - A run that stops prints what it printed before, and writes no report.
   - A spool write error is held until the run is closed, so a full disk cannot leave a run
     `running`.
4. **The benchmark's synchronous path runs as the CLI does**: no retention, and statuses taken from
   the summaries. Its output fields are unchanged. The P4 Cloudflare harness reads every ladder,
   so it asks for `retain_analyses=True`.

## Consequences

- **Synchronous memory no longer grows with full analyses.** The measured figures are in
  `docs/reports/FIX2_SYNC_MEMORY.md` and `docs/LIMITATIONS.md` §2.35.
- **The CLI's report is built from a spool.** Peak memory is about one origin's document, not
  the whole report. The cost is disk space the size of the report, and the time to serialise each
  origin as it arrives.
- **Byte-identical output is a tested property, not an expectation.**
  - `tests/e2e/test_cli_streaming.py` compares stdout, stderr (without log records), the report
    bytes and the exit code with the previous code's output for the same run.
  - `tests/integration/test_run_streaming.py` compares `ReportStream` with `render_json`: indent
    2, 0, 1, 4 and compact; with no, one or several origins; with discovery and history.
- **A caller that read `RunResult.analyses` after a run must now ask for it.** The tests that do
  were changed to pass `retain_analyses=True`; no production caller other than the P4 harness
  needed it.
- **Not changed:**
  - `discovery`, `history` and `history_changes` are still kept per origin. With discovery and
    history on, their size is NOT MEASURED.
  - The summary text is held in memory until the run ends. It is small next to an analysis, but
    a file with very many warnings makes it larger (NOT MEASURED).
