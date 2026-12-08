# Stage 10 Fix 2: synchronous-path memory (evidence, 2026-12-08)

## What this report covers

This is the evidence for Fix 2 (ADR 0027): a run hands each origin to its consumer as it is
stored, and keeps only a compact summary. The full analyses are kept only when the caller asks for
them.

- **Code base:** commit `c70bee2` (Fix 1) plus the Fix 2 changes, uncommitted when measured and
  committed unchanged afterwards as `e4c57b9` (2026-12-08). The provenance check and the official
  §11.4 verdict are in `docs/reports/PERFORMANCE_ADDENDUM_FIX2.md`.
- **Data:** fixture only, 1,000 origins on 1,000 distinct loopback hosts, seed 20261207, default
  politeness, HTTP adapter only. No live site.
- **Memory measure:** peak RSS of a one-process tree counted by a Windows Job Object
  (`PeakWorkingSetSize`; ADR 0026). Every figure below is MEASURED unless it is labelled
  otherwise.
- **Historical evidence is unchanged:** `docs/reports/PERFORMANCE.md` and
  `docs/reports/evidence/performance_summary.json` (P6) are not modified. Their SHA-256 hashes were
  checked before and after the run.

## 1. The Stage 10 benchmark (`python -m benchmarks performance`)

- **Evidence:** `var/bench/fix2/20261208T030021Z-performance/`, summary
  `var/bench/fix2/fix2_summary.json` (git-ignored).
- **Runs:** 3 per path and mix. With 3 runs, p95 is the slowest run.

### Time

| Path, mix | P6 baseline (s) | Fix 1 (s) | Fix 2 (s) | Fix 2 median / p95 (s) |
|---|---|---|---|---|
| Queued A | 307.7, 287.7, 291.5 | 162.4, 159.6, 161.2 | 163.7, 163.7, 165.2 | 163.7 / 165.2 |
| Queued B | 265.6, 265.8, 264.3 | 152.7, 149.3, 153.3 | 152.4, 149.3, 157.1 | 152.4 / 157.1 |
| Synchronous A | 235.3, 241.7, 235.2 | 119.5, 121.4, 123.5 | 129.9, 131.5, 130.9 | 130.9 / 131.5 |
| Synchronous B | 240.8, 239.2, 244.9 | 141.5, 139.2, 139.3 | 154.7, 145.2, 147.2 | 147.2 / 154.7 |

### Peak RSS

| Path, mix | P6 baseline (bytes) | Fix 1 (bytes) | Fix 2 (bytes) |
|---|---|---|---|
| Queued A | 196,579,328–199,311,360 | 185,675,776–193,036,288 | 186,720,256–190,750,720 |
| Queued B | 199,131,136–209,276,928 | 195,690,496–198,270,976 | 187,809,792–191,995,904 |
| Synchronous A | 761,679,872–762,621,952 | 753,221,632–753,422,336 | **155,484,160–156,848,128** |
| Synchronous B | 686,940,160–688,021,504 | 678,879,232–679,669,760 | **157,937,664–158,871,552** |

### Verdicts

- **T1 MET:** all three queued Mix A runs are under 300 s (163.7, 163.7, 165.2 s).
- **T2 MET:** all 12 runs are under 500,000,000 bytes. The highest is 191,995,904 (queued B-3);
  the highest synchronous run is 158,871,552.
- **T6 pass:** all five invariants hold in all 12 runs.
- **Run states are unchanged:** every Mix A run `completed`; every Mix B run
  `completed_with_failures` (queued: 870 done and 130 failed jobs).

### Synchronous time

The synchronous runs are slower than in the Fix 1 run: Mix A by 7–9%, Mix B by 3–9%. The cause is
NOT MEASURED. The two runs were on different days on the same host, and this host's speed drifted
within the Fix 1 session (see the export note below). These runs keep no analyses and do no more
work per origin than before.

### Exports

Exports read stored data and are not affected by this change. The P6 baseline, then this run:

| Export | P6 baseline | Fix 2 |
|---|---|---|
| JSON | 119.2 s | 115.3 s (566,180,558 bytes) |
| CSV | 119.2 s | 118.3 s |
| XLSX | 219.1 s | 221.0 s |
| TXT | 76.2 s | 76.3 s |

## 2. The CLI with `--output` (scratch measurement; not part of the benchmark)

- **What ran:** the real command: `interfaces/cli/main.py` `_analyse`, with argument parsing, the
  summary and the report.
- **The one substitution:** `build_container` returns the benchmark container, so every request
  passes `FixtureOnlyGuard`. The production CLI builds its own container and cannot take that
  guard.
- **Scripts:** in `var/bench/fix2/scripts/` (git-ignored); not part of the tracked harness.
- **Runs:** one per configuration.

| Configuration | Peak RSS (bytes) | Time in `_analyse` (s) | Report size (bytes) | Exit |
|---|---|---|---|---|
| Before (`c70bee2`): the run, then `render_json` of the whole document, Mix A, indent 2 | **5,510,934,528** | 127.7 + 57.4 to render | 923,451,953 | – |
| Fix 2, Mix A, indent 2 | **184,795,136** | 213.1 | 923,452,560 | 0 |
| Fix 2, Mix A, `--compact` | **169,787,392** | 175.3 | 566,759,443 | 0 |
| Fix 2, Mix B, indent 2 | **185,581,568** | 203.4 | 809,252,243 | 1 (`EXIT_INCOMPLETE`, as expected) |

- **The "before" figure is a scratch re-creation** from the Fix 2 investigation: the committed
  `AnalyseRun` followed by `render_json`, which is what the old `_write_report` did, without the
  CLI's argument parsing or summary printing.
- **Report sizes differ by a few hundred bytes** between runs. Each run has its own run, origin and
  correlation ids and its own timestamps.
- **What `--output` now costs:** disk space the size of the report while the spool exists, and the
  time to serialise each origin as it is stored.

## 3. Output compatibility (tests)

- **`tests/e2e/test_cli_streaming.py`** (12 tests):
  - The real command's stdout, stderr (without log records) and exit code, and its report bytes
    (`--output FILE` and `--output -`, indented and `--compact`), compared with the previous
    code's output for the same run. The reference is `render_json` and a verbatim copy of the
    previous `_print_summary`.
  - Covers one origin, four mixed origins, and discovery.
  - A run stopped by `DomainError` prints only the reason, writes no report and exits 3.
  - A spool failure surfaces after the run is closed (`completed`, not `running`).
- **`tests/integration/test_run_streaming.py`** (12 tests):
  - Consumer order and timing, discovery and history hand-off, and summaries and counts against
    full analyses.
  - `ReportStream` byte-equal to `render_json`: indent 2, 0, 1, 4 and compact; no origins, one,
    several; discovery and history.
  - No `OriginAnalysis` is alive after a run that did not keep them; a run that keeps them leaves
    exactly that many.
  - A failed report file leaves neither the target nor a partial file.
- **Mutation checks** (scratch, runtime patches only): an extra byte in the spool, wrong run
  counts and dropped discovery lines each fail these tests.

## 4. Limits

- **One host, one run per CLI configuration.** Windows only; Linux memory UNVERIFIED (ADR 0026).
- **History and discovery switched on are NOT MEASURED for memory.** `RunResult` still keeps their
  per-origin outcomes. Neither is on in the benchmark.
- **The CLI's history path is covered at the stream level only.** The CLI would need archive
  fixtures it cannot be given, so its history output is tested through `ReportStream` against
  `render_json`, not through the command.
