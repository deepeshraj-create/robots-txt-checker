# Stage 10 gate review (P8)

Date: 2026-12-07. Branch `master`, reviewed on HEAD `ed369b1` (P6). Every criterion is the
readiness report §9 list (`docs/STAGE_10_READINESS_REPORT.md`), judged under the A9 thresholds
(§13.2). Fixture and offline only; no live site or archive was contacted.

## Verdict: **BLOCKED — not passed**

The Stage 10 gate is **not passed**. Under A9 T3, a §8 target that is NOT MET leaves the gate
unpassed on that criterion "until the user decides: accept it as a limitation, or approve separate
work". Three things wait on a user decision:

1. **T1 (time) NOT MET**: queued path, Mix A, 307.7 s in one of three runs (287.7 s and 291.5 s in
   the others).
2. **T2 (memory) NOT MET**: the synchronous path peaks at 686,940,160 to 762,621,952 bytes in all
   six runs. The queued path stays at 196,579,328 to 209,276,928 bytes. A9's T2 says "in each run"
   and, unlike T1, does not limit itself to the queued path; this review reads it over both paths.
   If the user reads T2 as the queued path only (like T1), T2 is MET on the same figures.
3. **Criterion 7 (full suite passes) NOT MET**: one failing test,
   `tests/unit/test_capability_matrix.py::test_nothing_on_the_not_yet_list_is_actually_covered`
   (R-10 covered but still listed as not yet). The fix, removing R-10 from `NOT_YET`, needs the
   user's approval (O10). Issue 44.

No mandatory criterion was failed by a safety control: no-crawl, SSRF, escalation and confirmation
checks all pass.

## Phases

| Phase | Status | Commit (parent) |
|---|---|---|
| P0 | Decision register approved | — |
| P1 | Accepted and committed | `6952380` (`b850b78`) |
| P2 | Committed | `77c56c1` (`6952380`) |
| P3 | Committed | `a306a1e` (`77c56c1`) |
| P4 | Committed | `b9ba1c6` (`a306a1e`) |
| P5 | Committed | `6e39b46` (`b9ba1c6`) |
| P6 | Committed | `ed369b1` (`6e39b46`) |
| P7a, P7b, P7c | **NOT EXECUTED** (not authorised): no live site, no live archive | — |
| P8 | This review; committed with it | — |

## Criteria (readiness report §9)

| # | Criterion | Result | Evidence |
|---|---|---|---|
| 1 | The five §11 reports exist, generated from actual runs, with exact commands and raw numbers | **MET** | `ADAPTER_BENCHMARK.md` (§11.1), `CLOUDFLARE_VALIDATION.md` (§11.2), `NO_CRAWL_VALIDATION.md` (§11.3), `PERFORMANCE.md` (§11.4), `SECURITY_SUMMARY.md` (§11.5); each names its command, commit, date and evidence |
| 2 | Adapter report: rates, latency p50/p95 (p99 exploratory), CPU, peak RSS, cold start, footprint, installation; a plain statement on browser cost | **MET with gaps** | Playwright "not justified on this evidence" (value not measured on fixtures, O2); Playwright tree peak RSS NOT MEASURED (149 processes); Camoufox did not launch (`spawn UNKNOWN`, issue 19): no figures |
| 3 | Cloudflare report: fixture confusion matrix; live labelled or "Not executed" | **MET** | 85 samples; 8/8 hard checks; live: NOT EXECUTED |
| 4 | No-crawl report: zero bait, sitemap and subresource hits | **MET** | 11/11 checks; the only non-`/robots.txt` requests are the listed harness self-check (urllib), verified against the published request log |
| 5 | Performance report against the §8 targets | **Report MET; targets NOT MET** | T1 NOT MET, T2 NOT MET, T6 pass (see above; issue 43) |
| 6 | Security summary: SSRF, pip-audit, bandit, upload tests, accepted risks; clean or exceptions documented | **MET** | 7/7 checks, re-run in P8: 662 security test cases passed; bandit `src` 0 results; bandit `benchmarks` findings all documented; pip-audit 133 packages, 0 vulnerabilities (the one A10 online run, P3) |
| 7 | Full test suite, no-crawl suite, type checks, lint, import contracts and security checks pass | **NOT MET** | 1 failed, 3,525 passed (issue 44); everything else passes (table below) |
| 8 | No fabricated figures; mock results labelled; live labelled and dated | **MET** | Every report is "Result class: fixture"; no live row exists; the P6 T2 scope correction and re-derivation are disclosed in the report |
| 9 | All ten §12 commands in `tasks.ps1` and the `Makefile`; `Makefile` UNVERIFIED | **MET (Makefile UNVERIFIED)** | `tests/benchmarks/test_task_parity.py` passes; `make` is not installed on this host |
| 10 | No escalation after `challenge_detected`, `access_denied` or `rate_limited` in any benchmark run | **MET** | Cloudflare: 28 stopped samples, 0 attempts after a stop; positive control escalated only past `connection_failure`. P5 and P6 run single adapters (no ladder) |

A9 thresholds: T1 NOT MET; T2 NOT MET; T3 applied; T4, T5, T7 reported only; T6 pass; T8 pass
(criterion 4); T9 pass (94.42% overall, 98% `domain/robots`).

## Full validation re-run (B6)

`docs/reports/evidence/p8_gates.txt` (raw logs `var/bench/p8-gates/`, git-ignored):

| Gate | Result |
|---|---|
| `ruff check .` | pass |
| `ruff format --check .` | pass, 326 files |
| `mypy --strict src tests scripts benchmarks` | pass, 272 files |
| `lint-imports` | 4 kept, 0 broken |
| `scripts/export_openapi.py --check` | up to date |
| `alembic upgrade head` (scratch SQLite) | 3 migrations to `65f9f365e9b2` |
| `pytest --cov --cov-fail-under=85` | **1 failed**, 3,525 passed, 3 skipped; coverage 94.42% |
| `coverage report --include="*/domain/robots/*" --fail-under=95` | 98% |
| `pytest -m nocrawl` | 623 passed, 2 skipped |
| `pytest -m "nocrawl and browser"` | 23 passed, 21 skipped (Camoufox) |
| `pytest -m "nocrawl and camoufox" -rs` | 21 skipped, each with the launch error |
| `pytest tests/benchmarks -m "slow or not slow"` | 211 passed, 1 skipped |
| `python -m benchmarks security` | 7/7 checks pass |
| `bandit -r src` | 0 results |

## Measurements

| What | Figure |
|---|---|
| Queued, Mix A (T1 decides) | 307.7, 287.7, 291.5 s; 3.2–3.5 origins/s |
| Queued, Mix B | 265.6, 265.8, 264.3 s |
| Synchronous, Mix A / B | 235.3, 241.7, 235.2 s / 240.8, 239.2, 244.9 s |
| Tree peak RSS, queued | 196,579,328–209,276,928 bytes (1 process each) |
| Tree peak RSS, synchronous | 686,940,160–762,621,952 bytes (1 process each) |
| Exports (1,000 origins) | JSON 566,180,623 B / 119.2 s; CSV 12,804,393 B / 119.2 s; XLSX 41,802,841 B / 219.1 s; TXT 345,653 B / 76.2 s |
| HTTP adapter (fixture) | median 14.6 ms, p95 1514.2 ms, tree peak RSS 120,897,536 B |
| curl_cffi | median 7.2 ms, tree peak RSS 105,566,208 B |
| Playwright | median 112.5 ms, tree peak RSS NOT MEASURED (149 processes) |

## NOT MEASURED, and why

- Playwright tree peak RSS: a multi-process tree has no defensible tree RSS (§M.6).
- Camoufox: every figure; the browser does not launch on this host (issue 19).
- Browser value on the §7.3.5 cases: no genuine local fixture exists (O2).
- Where P6's time and the synchronous path's memory go: no profiler was run (issue 43).
- Linux memory: designed, UNVERIFIED. PostgreSQL: not measured.
- Every live figure: P7a–P7c NOT EXECUTED.

## Issues

| Issue | Status |
|---|---|
| 6 Provider IP-range lists | **OPEN** (design document untracked and unchanged) |
| 41 sdist includes `.import_linter_cache/` | **OPEN**, not fixed |
| 42 curl_cffi gzip `oversize` | OPEN; fix proposed, not applied (production code) |
| 43 §8 targets not met | OPEN; profiling proposed, nothing changed (A12) |
| 44 R-10 ledger test fails | OPEN; the `NOT_YET` change needs approval (O10) |
| 12, 21 CI never run | OPEN (no remote) |
| 19 Camoufox does not launch | OPEN (external cause) |
| 29 live archive | DEFERRED (P7 not authorised) |
| 32 real-world rule files | DEFERRED (A6) |
| O1 Gates 6–8 formal review | Unresolved by decision; not represented as accepted |

The full register is `docs/PROGRESS.md` "Open issues".

## Decisions for the user

1. T1: accept as a limitation, or approve profiling and a fix (issue 43).
2. T2: confirm its scope (both paths, NOT MET; or the queued path, MET), then as for T1.
3. Issue 44: approve removing R-10 from `NOT_YET` (a test-only change), after which criterion 7
   can be re-run.
4. Issues 42 and 43: separate production approvals.
5. P7a–P7c: still not authorised.
