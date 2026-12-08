# Performance report addendum: Fix 1 and Fix 2 (§11.4, against §8)

**Result class: fixture.** Dated 2026-12-08.

This addendum adds to the §11.4 performance report (`docs/reports/PERFORMANCE.md`). It does not
replace it.

- **The P6 report is historical.** It and `docs/reports/evidence/performance_summary.json` record
  the P6 run at `ed369b1` (T1 and T2 NOT MET). Both stay byte-for-byte as committed.
- **This addendum is the current §8 verdict.** It records the re-run after Fix 1 and Fix 2.

## 1. Provenance

| Item | Value |
|---|---|
| P6 baseline | `ed369b1`: `docs/reports/PERFORMANCE.md`, `docs/reports/evidence/performance_summary.json` |
| Fix 1 | `c70bee21f58383e338e98920f1bb1de677929f14`: `SqlAnalysisRepository.put_origin_projection` writes the four projection tables with one bulk `insert()` each |
| Fix 2 | `e4c57b918f31d8a696d36d5763162f89b6995e9e` ([ADR 0027](../adr/0027-a-run-streams-each-origin-and-keeps-a-summary.md)): a run hands each origin to a consumer once it is stored, and keeps an `OriginSummary` instead of the analysis |
| Command | `python -m benchmarks performance --evidence-dir var/bench/fix2 --summary var/bench/fix2/fix2_summary.json` |
| Run started / summary written | 2026-12-08T03:00:21Z / 2026-12-08T03:40:01Z |
| Commit recorded by the harness | `c70bee21f58383e338e98920f1bb1de677929f14`, `working_tree_clean: false` |
| Raw evidence | `var/bench/fix2/20261208T030021Z-performance/` (git-ignored) |
| Committed summary | `docs/reports/evidence/performance_summary_fix2.json`: a byte-identical copy of `var/bench/fix2/fix2_summary.json`, SHA-256 `341c9b1eca785de8d6c474de726fddfbc4926562cab8367f7042b08e00444646` |
| Host | Windows 11 (10.0.26300), 16 logical CPUs, 16,831,942,656 bytes RAM, CPython 3.12.4 |

### Why the harness recorded `c70bee2` with an unclean tree

The run was made on `c70bee2` before Fix 2 was committed, with the Fix 2 changes in the working
tree. The harness records the commit and whether the tree was clean; it does not record the diff.

The code it measured is the code later committed as `e4c57b9`:

- the five measured source files were last written between 02:35:10Z and 02:41:50Z:
  - `application/use_cases/analyse_run.py`;
  - `infrastructure/reporting/json_report.py`;
  - `interfaces/cli/main.py`;
  - `benchmarks/run_platform.py`;
  - `benchmarks/cloudflare.py`;
- the run started at 03:00:21Z;
- those files were committed unchanged in `e4c57b9`.

A clean-commit re-run was considered and **not made**. Readiness criterion 1 asks for reports
"generated from actual runs" with "exact commands and raw numbers", and that is met. No Stage 10
criterion or A9 threshold requires a clean working tree.

## 2. Dataset and configuration

These are unchanged from P6 (A6 B4):

- 1,000 origins on 1,000 distinct loopback hosts, seed `20261207`;
- **Mix A** (decides §8): 100% valid. Sizes: 60% under 2 KB, 30% 2–32 KB, 10% 32–256 KB;
- **Mix B** (reported only): 85% valid, 5% 404, 5% 403, 3% 5xx, 2% slow;
- 3 runs per path and mix;
- default politeness, HTTP adapter only, a temporary SQLite file per run (O11);
- every request passes `FixtureOnlyGuard` (ADR 0026).

## 3. Measurements

Peak RSS is the one-process tree's `PeakWorkingSetSize`, counted by a Windows Job Object. It is
defensible only when `TotalProcesses == 1`, which holds in every run below (ADR 0026, A9 T2).

| Run | Path | Mix | Wall (s) | Origins/s | State | Processes | Tree peak RSS (bytes) | Peak in flight | Max in flight per host | Paths requested |
|---|---|---|---|---|---|---|---|---|---|---|
| queued-A-1 | queued | A | 163.7 | 6.11 | completed | 1 | 187,924,480 | 2 | 1 | /robots.txt 1000 |
| queued-A-2 | queued | A | 163.7 | 6.11 | completed | 1 | 186,720,256 | 1 | 1 | /robots.txt 1000 |
| queued-A-3 | queued | A | 165.2 | 6.05 | completed | 1 | 190,750,720 | 1 | 1 | /robots.txt 1000 |
| queued-B-1 | queued | B | 152.4 | 6.56 | completed_with_failures | 1 | 189,087,744 | 4 | 1 | /robots.txt 1000 |
| queued-B-2 | queued | B | 149.3 | 6.70 | completed_with_failures | 1 | 187,809,792 | 3 | 1 | /robots.txt 1000 |
| queued-B-3 | queued | B | 157.1 | 6.37 | completed_with_failures | 1 | 191,995,904 | 3 | 1 | /robots.txt 1000 |
| synchronous-A-1 | synchronous | A | 129.9 | 7.70 | completed | 1 | 155,484,160 | 1 | 1 | /robots.txt 1000 |
| synchronous-A-2 | synchronous | A | 131.5 | 7.60 | completed | 1 | 156,516,352 | 1 | 1 | /robots.txt 1000 |
| synchronous-A-3 | synchronous | A | 130.9 | 7.64 | completed | 1 | 156,848,128 | 1 | 1 | /robots.txt 1000 |
| synchronous-B-1 | synchronous | B | 154.7 | 6.46 | completed_with_failures | 1 | 157,937,664 | 1 | 1 | /robots.txt 1000 |
| synchronous-B-2 | synchronous | B | 145.2 | 6.89 | completed_with_failures | 1 | 157,982,720 | 1 | 1 | /robots.txt 1000 |
| synchronous-B-3 | synchronous | B | 147.2 | 6.80 | completed_with_failures | 1 | 158,871,552 | 1 | 1 | /robots.txt 1000 |

### Median and p95

With n = 3, p95 is the slowest run.

| Path, mix | P6 baseline (s) | Fix 2 median (s) | Fix 2 p95 (s) | P6 peak RSS (bytes) | Fix 2 peak RSS (bytes) |
|---|---|---|---|---|---|
| Queued A | 307.7, 287.7, 291.5 | 163.7 | 165.2 | 196,579,328–199,311,360 | 186,720,256–190,750,720 |
| Queued B | 265.6, 265.8, 264.3 | 152.4 | 157.1 | 199,131,136–209,276,928 | 187,809,792–191,995,904 |
| Synchronous A | 235.3, 241.7, 235.2 | 130.9 | 131.5 | 761,679,872–762,621,952 | 155,484,160–156,848,128 |
| Synchronous B | 240.8, 239.2, 244.9 | 147.2 | 154.7 | 686,940,160–688,021,504 | 157,937,664–158,871,552 |

The P6 figures are copied from `docs/reports/PERFORMANCE.md`. The intermediate Fix 1 run (queued
Mix A 162.4, 159.6 and 161.2 s) is in `docs/reports/FIX2_SYNC_MEMORY.md`.

### Exports (T7, reported only)

These are exports of the stored run `queued-A-1`.

| Export | Seconds | Size (bytes) | Tree peak RSS (bytes) | Processes |
|---|---|---|---|---|
| JSON | 115.3 | 566,180,558 | 137,216,000 | 1 |
| CSV (zip) | 118.3 | 12,804,684 | 122,982,400 | 1 |
| XLSX | 221.0 | 41,803,407 | 135,659,520 | 1 |
| TXT | 76.3 | 345,653 | 122,576,896 | 1 |

### CLI `analyse --output`

This was a scratch measurement, not part of the harness: one run per configuration, 1,000 origins.
Method and scripts: `docs/reports/FIX2_SYNC_MEMORY.md` §2.

| Configuration | Peak RSS (bytes) |
|---|---|
| Before Fix 2 (`c70bee2`): run, then `render_json` of the whole document, Mix A, indent 2 | 5,510,934,528 |
| Fix 2, Mix A, indent 2 | 184,795,136 |
| Fix 2, Mix A, `--compact` | 169,787,392 |
| Fix 2, Mix B, indent 2 | 185,581,568 |

## 4. Verdicts (A9, readiness report §13.2)

| Threshold | Verdict | Evidence |
|---|---|---|
| **T1:** queued Mix A under 300 s in each of 3 runs | **MET** | 163.7, 163.7, 165.2 s |
| **T2:** tree peak RSS under 500,000,000 bytes in each run, one-process tree | **MET** | All 12 runs on both paths; highest 191,995,904 (queued-B-3); highest synchronous 158,871,552. The P8 question (does T2 cover both paths?) no longer changes the verdict |
| **T3:** a §8 miss blocks until the user decides | **Nothing to decide** | No §8 target is NOT MET or NOT MEASURED in this record |
| **T6:** concurrency invariants | **PASS** | All five true in all 12 runs: `peak_jobs_within_global_concurrency`, `at_most_one_request_in_flight_per_host`, `no_job_handed_to_two_workers`, `only_robots_txt_requested`, `every_request_answered` |
| **T7:** exports | Reported only | Table above |

## 5. Limits and caveats

- **One Windows host and one run per date.**
  - Linux memory is UNVERIFIED (ADR 0026).
  - PostgreSQL is not measured.
- **Fixture latency is near zero.** On a real network the time would be longer; throughput here is
  an upper bound.
- **The synchronous runs were 3–9% slower than in the Fix 1 run** (on a different day, same host).
  The cause is NOT MEASURED. These runs do no more work per origin.
- **Memory with discovery or history on is NOT MEASURED.** `RunResult` still keeps their
  per-origin outcomes, and neither is on in the benchmark.
- **The CLI figures are from one scratch run each.** They are not part of the tracked harness.
- **Clean-commit provenance:** see §1.
