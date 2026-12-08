# Stage 10 gate review (P8)

Date: 2026-12-07. Branch `master`, reviewed on HEAD `ed369b1` (P6). Every criterion is the
readiness report §9 list (`docs/STAGE_10_READINESS_REPORT.md`), judged under the A9 thresholds
(§13.2). Fixture and offline only; no live site or archive was contacted.

**Updated 2026-12-08** (see the addendum at the end): issue 44 resolved in `b296b77`; criterion 7
is now MET. The verdict is unchanged.

## Verdict: **BLOCKED — not passed**

The Stage 10 gate is **not passed**. Under A9 T3, a §8 target that is NOT MET leaves the gate
unpassed on that criterion "until the user decides: accept it as a limitation, or approve separate
work". Two things wait on a user decision:

1. **T1 (time) NOT MET**: queued path, Mix A, 307.7 s in one of three runs (287.7 s and 291.5 s in
   the others).
2. **T2 (memory) NOT MET**: the synchronous path peaks at 686,940,160 to 762,621,952 bytes in all
   six runs. The queued path stays at 196,579,328 to 209,276,928 bytes. A9's T2 says "in each run"
   and, unlike T1, does not limit itself to the queued path; this review reads it over both paths.
   If the user reads T2 as the queued path only (like T1), T2 is MET on the same figures.

Resolved since the review: **criterion 7** was a third blocker at the review (one failing test,
`tests/unit/test_capability_matrix.py::test_nothing_on_the_not_yet_list_is_actually_covered`,
issue 44). The user approved the fix; it is committed as `b296b77` and the full suite passes.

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
| P8 | This review | `c4fdf1f` (`ed369b1`) |
| Issue 44 fix | Test only, approved 2026-12-08 | `b296b77` (`c4fdf1f`) |

## Criteria (readiness report §9)

| # | Criterion | Result | Evidence |
|---|---|---|---|
| 1 | The five §11 reports exist, generated from actual runs, with exact commands and raw numbers | **MET** | `ADAPTER_BENCHMARK.md` (§11.1), `CLOUDFLARE_VALIDATION.md` (§11.2), `NO_CRAWL_VALIDATION.md` (§11.3), `PERFORMANCE.md` (§11.4), `SECURITY_SUMMARY.md` (§11.5); each names its command, commit, date and evidence |
| 2 | Adapter report: rates, latency p50/p95 (p99 exploratory), CPU, peak RSS, cold start, footprint, installation; a plain statement on browser cost | **MET with gaps** | Playwright "not justified on this evidence" (value not measured on fixtures, O2); Playwright tree peak RSS NOT MEASURED (149 processes); Camoufox did not launch (`spawn UNKNOWN`, issue 19): no figures |
| 3 | Cloudflare report: fixture confusion matrix; live labelled or "Not executed" | **MET** | 85 samples; 8/8 hard checks; live: NOT EXECUTED |
| 4 | No-crawl report: zero bait, sitemap and subresource hits | **MET** | 11/11 checks; the only non-`/robots.txt` requests are the listed harness self-check (urllib), verified against the published request log |
| 5 | Performance report against the §8 targets | **Report MET; targets NOT MET** | T1 NOT MET, T2 NOT MET, T6 pass (see above; issue 43) |
| 6 | Security summary: SSRF, pip-audit, bandit, upload tests, accepted risks; clean or exceptions documented | **MET** | 7/7 checks, re-run in P8: 662 security test cases passed; bandit `src` 0 results; bandit `benchmarks` findings all documented; pip-audit 133 packages, 0 vulnerabilities (the one A10 online run, P3) |
| 7 | Full test suite, no-crawl suite, type checks, lint, import contracts and security checks pass | **MET** (2026-12-08) | Full suite 3,526 passed, 0 failed, 3 skipped after `b296b77`; at the review 1 failed, 3,525 passed (issue 44, resolved); everything else passes (table below) |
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
| `pytest --cov --cov-fail-under=85` | **1 failed**, 3,525 passed, 3 skipped; coverage 94.42%. Re-run 2026-12-08 after `b296b77`: 3,526 passed, 0 failed, 3 skipped; coverage 94.39% |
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
| 44 R-10 ledger test fails | **RESOLVED** 2026-12-08 in `b296b77` (approved) |
| 12, 21 CI never run | OPEN (no remote) |
| 19 Camoufox does not launch | OPEN (external cause) |
| 29 live archive | DEFERRED (P7 not authorised) |
| 32 real-world rule files | DEFERRED (A6) |
| O1 Gates 6–8 formal review | Unresolved by decision; not represented as accepted |

The full register is `docs/PROGRESS.md` "Open issues".

## Decisions for the user

1. T1: accept as a limitation, or approve profiling and a fix (issue 43).
2. T2: confirm its scope (both paths, NOT MET; or the queued path, MET), then as for T1.
3. ~~Issue 44: approve removing R-10 from `NOT_YET` (a test-only change), after which criterion 7
   can be re-run.~~ **Done 2026-12-08:** approved and committed as `b296b77`; criterion 7 MET.
4. Issues 42 and 43: separate production approvals.
5. P7a–P7c: still not authorised.

## Addendum (2026-12-08)

Issue 44 is **RESOLVED** by `b296b77` (parent `c4fdf1f`; one file,
`tests/unit/test_capability_matrix.py`, test only). R-10 was removed from `NOT_YET` after its
coverage was checked as genuine: AUDIT §8 asks for honest reporting and for an adapter benchmark
that does not assume browsers are better; `tests/benchmarks/test_adapter_benchmark.py` tests the
second, and a mutation check showed it (a `verdict` that assumes a browser is better, or judges
one that never ran, fails those tests). The referenced-id set did not change (46 CF and 13 R ids).

| Command | Result |
|---|---|
| `uv run pytest tests/unit/test_capability_matrix.py` | 52 passed |
| `uv run pytest --cov --cov-fail-under=85` | 3,526 passed, 0 failed, 3 skipped; coverage 94.39% |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | 98% |

**Criterion 7 is MET.** The verdict stays **BLOCKED, not passed**: T1 NOT MET; T2 NOT MET under
the currently applied reading of A9 (both paths); P7a–P7c NOT EXECUTED; Gates 6–8 formally
unresolved; issues 6 and 41 OPEN; issues 42 and 43 unchanged.

## Addendum 2 (2026-12-08): closure review on HEAD `e4c57b9`

The verdict and tables above are the P8 record at `ed369b1` and are not changed. This addendum
records what changed since then, judged under the same criteria (readiness report §9) and
thresholds (§13.2).

| # | Criterion | P8 result | Now | Evidence |
|---|---|---|---|---|
| 1 | Five §11 reports from actual runs | MET | MET | Plus `PERFORMANCE_ADDENDUM_FIX2.md` (§11.4) and the `SECURITY_SUMMARY.md` addendum (§11.5) |
| 2 | Adapter report | MET with gaps | Unchanged | — |
| 3 | Cloudflare report; live labelled or "Not executed" | MET | MET; live **"Not executed"** accepted by the user, 2026-12-08 | — |
| 4 | No-crawl report | MET | MET | `only_robots_txt_requested` also holds in all 12 Fix 2 runs |
| 5 | Performance against §8 | Report MET; targets NOT MET | **MET** | T1: 163.7, 163.7, 165.2 s. T2: all 12 runs under 500,000,000 bytes, highest 191,995,904. T6 pass. `PERFORMANCE_ADDENDUM_FIX2.md` |
| 6 | Security summary | MET | MET, refreshed | bandit `benchmarks` 16 findings, 16 documented (B311 at `performance.py:92` added in P6); `src` 0; pip-audit 133 audited, 0 vulnerable (2026-12-08) |
| 7 | Full suite, no-crawl, types, lint, contracts, security | MET | **MET** on HEAD | Full suite: 3,555 passed, 0 failed, 3 skipped; 94.49% coverage; `domain/robots` 98%. No-crawl: 623 passed, 2 skipped. Browser no-crawl: 23 passed, 21 skipped. Benchmarks: 211 passed, 1 skipped. ruff, format, mypy, lint-imports (4 kept), OpenAPI, alembic and bandit `src` clean (`docs/PROGRESS.md` "Stage 10 closure") |
| 8 | No fabricated figures; live labelled | MET | MET | Every new figure is "Result class: fixture" |
| 9 | §12 commands; `Makefile` UNVERIFIED | MET (UNVERIFIED) | Unchanged. The user retained the parity-test evidence under A11 (c) on 2026-12-08 | `tests/benchmarks/test_task_parity.py` |
| 10 | No escalation after a stop | MET | MET | — |

**Changes since P8:**
- **T3:** no §8 target is NOT MET or NOT MEASURED any more, so nothing waits on a T3 decision.
- **Gates 6–8:** accepted by the user on 2026-12-08, with limitations recorded
  (`docs/REVIEW_GATES_6_7_8.md` §13).
- **Issue 43:** resolved by `c70bee2` and `e4c57b9`.
- **Still OPEN:** issues 6, 29 (deferred), 31, 34, 41 and 42.

**Stage 10 acceptance is the user's decision.** This addendum does not mark Stage 10 accepted.
