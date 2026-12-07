# Stage 10 readiness report

- **Status:** assessment only. Written 2026-12-07 and corrected the same day after the user's
  review. The corrections cover network isolation, memory measurement, live validation, `bench`
  and the `Makefile`, R-10, issue 6 approvals and consistency.
  **Stage 10 conditionally approved by the user on 2026-12-07 (test and tooling only). P0
  decisions approved the same day with four corrections; the final register is §13.** No
  implementation phase has started; P1 waits for the user's review of §13.
- **Companion documents:**
  - `STAGE_10_REQUIREMENT_MATRIX.md`
  - `STAGE_10_EXECUTION_PLAN.md`
  - `STAGE_10_BENCHMARK_PLAN.md`
  - `ISSUE_6_PROVIDER_RANGE_DESIGN.md`
- **Authority:** the original mission specification,
  `../Claude outputs/CLAUDE_CODE_PROMPT_Robots_Intelligence_Platform.md`, read in full and read only.

**Conclusion: READY WITH PREREQUISITES** (see §12).

---

## 1. Original Stage 10 requirements

The specification has no Stage 10 section of its own. Stage 10 is:

- **§9, row 10**:
  - Work: "Benchmarks, security, performance, Cloudflare validation, no-crawl validation";
  - Gate: "Reports generated from real runs (section 11)".
- **§11**, "VALIDATION REPORTS (generated from actual runs; include exact commands and raw numbers)":
  - 11.1 Adapter benchmark;
  - 11.2 Cloudflare validation report;
  - 11.3 No-crawling validation report;
  - 11.4 Performance report;
  - 11.5 Security summary.
- Pulled in by those:
  - §8 "Performance" targets: "1,000 origins via HTTP adapter in under 5 minutes on a laptop at
    default politeness limits, and peak RSS under 500 MB without browsers";
  - §8 "Security": "pip-audit and bandit clean, or exceptions documented";
  - §10 "Live smoke tests": opt-in `-m live`, never in CI, labelled live and dated;
  - §12: the `bench` command;
  - §13 deliverables 11–15;
  - §14: "Docs and the reports in section 11 generated from real runs";
  - §0.1: no fabricated figures, mock results labelled.

**NOT FOUND:**
- a Stage 10 section with its own subsections;
- any numerical threshold other than the two §8 targets;
- dataset sizes;
- an accuracy target;
- a definition of "real runs" beyond "actual runs".

Full detail is in the requirement matrix, §1–§2.

## 2. Baseline and Git status

| Item | Value | Status |
|---|---|---|
| Branch / HEAD before this exercise | `master` / `b850b782900c905a85e4989f9c50bdf7f39ddbd7` | VERIFIED |
| Remote | none (`git remote -v` empty) | VERIFIED |
| Working tree before | clean (`git status --short` empty) | VERIFIED |
| Code since the last validated commit | `git diff --stat 200de55 HEAD -- src tests migrations pyproject.toml uv.lock` is empty | VERIFIED |
| Latest commits | `b850b78` docs (Stage 9 closure); `200de55` HTMX; `3dc835a` issue 40; `992ad5b`, `a0457e9`, `7b6b322`, `e2ddcf3`, `97e2e21` (Stages 9e–9a) | VERIFIED |
| Stage 9 | Accepted by the user on 2026-12-07 (PROGRESS, "Stage 9 closing review") | VERIFIED (record) |
| Stages 6–8 | Gates passed per PROGRESS. The user's formal review of Gates 6–8 was paused (PROGRESS line ~28, the note kept). **Formal acceptance: UNRESOLVED.** Per the user's decision O1 (2026-12-07), this does not block Stage 10 preparation or fixture-only testing, and Stage 10 never represents them as accepted. | DOCUMENTED ONLY for acceptance; behaviour PARTIALLY VERIFIED by the tests below |
| ADRs | 0001–0025 present. 0021–0024 "proposed, awaiting review"; 0025 implemented and committed. | VERIFIED (listing and status lines) |
| Migrations | 3: `6aeab3e51def` → `a1887e87c5b6` → `65f9f365e9b2` (head). `alembic upgrade head` on an empty DB reached head this session. | VERIFIED |
| Tests (counted this session) | 3,409 collected; 92 deselected by default (`live` 5, `browser` 79, `camoufox` 29, overlapping) | VERIFIED |
| Full suite (this session, on `200de55`, identical code) | 3315 passed, 0 failed, 2 skipped; 94.39%; parser 98% | VERIFIED |
| Re-run this exercise on `b850b78` | security-related unit and integration (`-k "ssrf or upload or challenge or provider or capability or managed or escalation or redirect or policy"`): **504 passed**. `-m nocrawl`: **623 passed, 2 skipped**. | VERIFIED |
| API (24 operations on 22 paths in `docs/api/openapi.json`) and dashboard | Contract, fuzz and E2E tests passed on `200de55` | VERIFIED |
| Benchmark infrastructure | `benchmarks/README.md` only; no harness; no `bench` target; no `Makefile` | VERIFIED absent |
| Live tests | Only two cassette recorders in `tests/live/`; no live smoke test | VERIFIED |
| Memory measurement | No `psutil` or similar in dependencies. The plan uses stdlib `ctypes` (a Windows Job Object) over the whole process tree (benchmark plan §M). | VERIFIED (dependency list) |
| Benchmark isolation | `Container.ssrf_guard()` supplies every adapter's and the probe's guard (composition.py lines 181, 196, 224, 247, 415, 421), and `create_app(container=…)` accepts an injected container (app.py line 710). A test-tooling guard can therefore be injected without a production change (benchmark plan §N). | VERIFIED by inspection; not exercised at runtime |
| `make` | Not installed on this host (`command -v make`: not found) | VERIFIED |
| Camoufox | Does not launch on this host (`spawn UNKNOWN`); 21 no-crawl browser tests skip | VERIFIED (Stage 9 run) |
| pip-audit | Never run | VERIFIED (records and CI never executed) |
| CI | Written, never executed (no remote) | VERIFIED |

## 3. Requirement-by-requirement summary

| Id | Requirement | Implementation | Verification | Approval needed |
|---|---|---|---|---|
| S10-1 | §11.1 Adapter benchmark (and R-10) | Missing (adapters exist) | VERIFIED absent | A6, A8; A5 optional; A1a–A1c for live; R-10 ledger change |
| S10-2 | §11.2 Cloudflare validation | Classifier implemented; report and labelled corpus missing | PARTIALLY VERIFIED | A6, A9; A1a–A1c for live |
| S10-3 | §11.3 No-crawl report | Harness implemented (623 passed); report missing | VERIFIED (harness) | The plan only |
| S10-4 | §11.4 Performance vs §8 | Missing; distinct-host fleet and isolation guard needed | VERIFIED absent | A6, A8, A9 |
| S10-5 | §11.5 Security summary | Controls implemented; pip-audit never run; summary missing | PARTIALLY VERIFIED | A10 |
| S10-6 | §11 report discipline | Process | n/a | None |
| S10-7 | §10 live smoke tests | Marker only | VERIFIED | A1a (build), A1b (each run), A1c (publish) |
| S10-8 | §12: all ten commands in **both** `tasks.ps1` and `Makefile` (A11 option (c)) | Missing; no `Makefile`; `make` not installed here | VERIFIED absent | A11 (given: option (c)) |

By category:
- **Implemented and verified:** the no-crawl harness; the SSRF guard and upload controls; bandit
  clean; the classifier tests; the job worker's concurrency bound.
- **Implemented but not validated as the specification asks:** provider and challenge
  classification (no confusion matrix); adapters (no benchmark); concurrency (no 1,000-origin
  run).
- **Partial:** the security summary inputs (pip-audit missing); the live marker (no smoke test).
- **Missing:** the benchmark harness; the isolation guard; whole-tree memory measurement; the five
  reports; the ten §12 commands in `tasks.ps1` and the `Makefile`.
- **Deferred or outside Stage 10:** the matrix, §4.

## 4. Outstanding issue assessment

| Issue | Current status (evidence) | Spec reference | Mandatory for Stage 10? | Recommendation | Approval / ADR |
|---|---|---|---|---|---|
| 6 IP-range lists | OPEN. Port only; `grep ProviderRange` finds no adapter or caller. | §7.4 (Stage 6) | No. The Cloudflare report must state the signal is absent. | **Separate design decision** (`ISSUE_6_PROVIDER_RANGE_DESIGN.md`) | Steps I2 (verify sources), I3 (scope change, with the ADR), I4 (implement) and I5 (refresh requests) are each **not given**. Only I1 (this design, no requests) is given. |
| 12, 21 CI never executed | OPEN. No remote. | §12; §14 | Not by §9 row 10. §14 requires security checks to pass, which runs locally. | **Separate decision**, before Stage 11 | Yes: remote, GitHub |
| 15, 16, 18 API fields | OPEN (`schemas.py` inspected: no TLS or ladder fields; `GroupOut.crawl_delay` singular) | §7.8; §6.2 | No | **Retain as accepted limitation** (Stage 9 acceptance) | Only if you want them done |
| 19 Camoufox | OPEN. Does not launch here (MSIX redirection, root cause recorded). | §11.1 ("per adapter") | Its benchmark row is in scope; "could not launch" is an honest result | **Address in Stage 10 as reported data.** A launch on another host is optional. | A5 (host choice). Never live. |
| 29 live archive | OPEN. Cassettes only. | §7.6, §9 row 7 | No | **Defer**, or join the live sample (P7) if approved | Yes (external archive) |
| 31 bot catalogue | OPEN. No entry `verified: true` (bots.yaml inspected). | §7.5 permits `unverified` | No | **Defer**: a separate approved task | Yes: reading operator pages |
| 32 rule speed, real files | OPEN | No spec target | No | **Address in Stage 10 only as an optional measurement**; threshold needs approval | Yes: dataset and threshold |
| 34 Content-Signal `use` | OPEN, awaiting approval (`ContentSignals` has `search`, `ai_input`, `ai_train` only) | §7.5 | No | **Separate decision** (small domain change) | Yes |
| 37 test-run hang | OPEN, not reproduced | None | No | **Retain as watch item**; close only after evidence | No |
| 38 queued options | Accepted limitation (422) | §7.2, §7.3 | No | **Retain as accepted limitation** | No |
| 39 process-local controls | Accepted limitation | §7.3 | Affects any multi-process benchmark; the plan uses one process | **Retain**; the performance report states it | No |
| R-10 | `NOT_YET` in `test_capability_matrix.py`. AUDIT: "Camoufox never run against a real site … much slower than Edge"; resolution "the adapter benchmark must not assume browsers are better". | AUDIT §8; §11.1 ("State plainly whether browser adapters justify their cost, and do not assume they are better") | **Yes**: the §11.1 statement is its evidence | **Address in Stage 10** (P5). It is satisfied by measured browser cost and value against the HTTP baseline, and the plain statement derived from them (benchmark plan B1). It is **not** satisfied by a bare test reference. It leaves `NOT_YET` only through a test that guards a real benchmark property; otherwise its reason is updated to cite the report. | Yes: the test-file change |
| 26, 27 queued path only | Mitigated | §7.3 | Affects the CLI-path throughput figure | **Retain**; measure both paths | No |
| 13, 28 | Mitigated | None | No | **Close only after sufficient evidence** | No |

No issue's status is changed by this report.

## 5. Benchmark strategy and metrics

See `STAGE_10_BENCHMARK_PLAN.md`. Summary:

| Benchmark | Class | Threshold |
|---|---|---|
| B1 adapters | Fixture under §N isolation; whole-tree memory (§M); live only with A1a–A1c | None; reported only (A9 T4). Latency: median and p95 primary, p99 exploratory and low-confidence. The R-10 statement is derived from measured cost and value. |
| B2 Cloudflare | Offline and fixture; live only with A1a–A1c | Zero escalations after a challenge, refusal or rate limit (spec §4, §7.3.6); zero provider `CONFIRMED`. Accuracy reported only (A9 T5). |
| B3 no-crawl | Fixture | Zero bait, sitemap and subresource hits (spec §4, §10) |
| B4 performance | Fixture fleet of 1,000 distinct loopback hosts under §N isolation | **< 5 min for 1,000 origins** (queued path, Mix A, each of 3 runs; T1); **peak RSS < 500 MB without browsers**: the tree peak RSS, only when `TotalProcesses == 1`, otherwise NOT MEASURED (T2, §M.6). Concurrency invariants hard (T6); the rest reported only. |
| B5 security | Offline, plus pip-audit online (A10) | pip-audit and bandit clean or exceptions documented (§8); every §7.3.1 class blocked |
| B6 regression | Existing suite | Existing gates (85% / 95%); nothing new |

- **§N, network isolation:** the benchmark never turns on `allow_private_addresses`. A test-tooling
  `FixtureOnlyGuard`, injected through a `BenchmarkContainer`, allows only the fleet's exact
  `(address, port)` pairs. Production SSRF code is unchanged.
- **§M, memory:** a Windows Job Object over the platform's process tree, with browser
  subprocesses included; stdlib `ctypes` only; Linux designed but unverified. A tree peak RSS is
  stated only for a one-process tree (`TotalProcesses == 1`); otherwise NOT MEASURED. No other
  memory metric is substituted for RSS.
- **Live:** if not approved, every live section reads "Not executed".

## 6. Proposed execution phases

See `STAGE_10_EXECUTION_PLAN.md`:

| Phase | Content |
|---|---|
| P0 | Decisions |
| P1 | Benchmark foundation: isolation guard, memory measurement, harness, the ten §12 commands in `tasks.ps1` and the `Makefile` |
| P2 | No-crawl report |
| P3 | Security summary |
| P4 | Cloudflare validation |
| P5 | Adapter benchmark and R-10 evidence |
| P6 | Performance |
| P7a | Live infrastructure (A1a; code only, no requests) |
| P7b | Live execution (A1b, per run) |
| P7c | Live observations (A1c); otherwise "Not executed" |
| P8 | Gate |

- P2, P3 and P4 can run independently after P0.
- P5, P6 and P7a need P1. P7b needs P7a; P7c needs P7b.
- P8 is last.
- All planned work is test and tooling only. Any production change is stopped and proposed
  separately.

## 7. Dependencies and approvals register

None of these is assumed from earlier discussions. **The answers given on 2026-12-07 are in
§13, which supersedes the "Default if not approved" column wherever an item was decided.**

| # | Item | Needed for | Default if not approved |
|---|---|---|---|
| A1a | Build the opt-in live test infrastructure: code only, skips without a site list, never selected in CI | §10, P7a | Not built |
| A1b | Execute live tests: per run, naming the site list, adapters and date; HTTP, curl_cffi and Playwright only, **never Camoufox** | §11.1 live sample, §11.2 live observations, §10 smoke | **Not executed** |
| A1c | Produce and publish live observations from A1b's output | §11.1, §11.2 live sections | Live sections read "Not executed"; fixture results are never presented as live |
| A2 | Archive retrieval against external services (issue 29) | Optional | Cassettes only; "Not executed" |
| A3 | Issue 6: steps I2 (verify provider URLs), I3 (scope change and ADR), I4 (implement), I5 (refresh requests), each separately | Not Stage 10 | Stays open and unimplemented; reports state the signal is absent |
| A4 | Bot catalogue verification (issue 31) | Not Stage 10 | Stays unverified |
| A5 | Camoufox: another host or environment (fixture only) | §11.1 Camoufox row with numbers | Row reports the launch error |
| A6 | Benchmark datasets: B1 dataset, repetitions and warm-up; B2 corpus size; B4 mix and repetitions; issue 32 real files | B1, B2, B4 | Needed before P4–P6 |
| A7 | CI and a Git remote (issues 12, 21) | Not Stage 10 | CI stays unexecuted |
| A8 | Memory method per benchmark plan §M (stdlib `ctypes` Job Object; no dependency) and its sampling interval. `psutil` only with separate approval and an ADR. | B1, B4 | Needed before P1 task 2 |
| A9 | Every **THRESHOLD REQUIRES USER APPROVAL**; which memory figure decides the §8 500 MB target; whether a §8 miss fails the gate | Gate | **Decided 2026-12-07: T1–T9** (§13.2) |
| A10 | `pip-audit` online query | §11.5 | Reported "not run"; the §8 pip-audit condition "unmet" |
| A11 | §12 commands: (a) `bench` in both `tasks.ps1` and a `Makefile` (the Stage 10 minimum); (b) a `Makefile` mirroring all `tasks.ps1` commands plus `bench`; (c) all ten §12 names in both files | §12 (S10-8) | **Decided 2026-12-07: (c)** (§13) |
| A12 | Any production change found necessary, including making a guard injectable, fixing a misclassification, a performance fix or a dependency upgrade | Only if a phase finds one | Stop and propose |

**Once the plan is approved, these can proceed on local fixtures without further approval** (each
still needs the dataset and method answers it lists):
- P1 (after A6, A8 and A11);
- P2;
- P3 except pip-audit;
- the P4 fixture part (an accuracy pass or fail needs A9);
- the P5 and P6 fixture runs, reported against the §8 targets.

**Nothing live, and nothing for issue 6, proceeds on plan approval.**

## 8. Security considerations

All proposed work keeps the standing restrictions:
- robots.txt only;
- no homepages, no sitemap fetches;
- no CAPTCHA solving, bypass, proxy rotation, residential proxies, cookie replay or fingerprint
  spoofing;
- stop on challenge, refusal and rate limit;
- fixtures in automated tests;
- live only with approval;
- Camoufox never against real sites;
- SSRF, DNS pinning, redirect validation, allow-lists, request blocking and rate limiting
  untouched.

Three points need care:
1. **Benchmark network isolation (corrected).**
   - The earlier draft's `allow_private_addresses=true` is **dropped**: it would open all of
     127/8 and RFC 1918 with any port ≥ 1024.
   - Instead, a test-tooling `FixtureOnlyGuard` (a subclass of `SsrfGuard`, in `benchmarks/`)
     allows only the fleet's exact `(address, port)` pairs, and refuses everything else: other
     private addresses, metadata, reserved, link-local, ULA, mapped forms, hostnames and any
     input-supplied destination. It is injected through `BenchmarkContainer.ssrf_guard()` and
     `create_app(container=…)`.
   - Production SSRF code, settings and defaults are unchanged.
   - Its tests are listed in benchmark plan §N.
   - If any path cannot be given the guard, the phase stops (A12).
2. **Politeness is not relaxed to reach the §8 target.** The target says "at default politeness
   limits". The fleet gives each origin its own host instead.
3. **Live work is three separate approvals (A1a–A1c).** The `live` marker stays deselected by
   default and out of CI. No live request is authorised by approving the plan.

## 9. Stage 10 acceptance criteria (from the specification)

Each criterion cites the specification line it comes from. Nothing here adds a threshold.

| # | Criterion | Source |
|---|---|---|
| 1 | The five §11 reports exist, each "generated from actual runs", with "exact commands and raw numbers" | §9 row 10 gate; §11 heading; §14 |
| 2 | The adapter report gives per-adapter success rate, valid-response rate, latency p50/p95/p99 (median and p95 primary; p99 labelled exploratory and low-confidence, with n), CPU time, peak RSS, cold-start time, install footprint and installation steps, from the fixture server; it "State[s] plainly whether browser adapters justify their cost", from measured cost and value (R-10) | §11.1; AUDIT R-10 |
| 3 | The Cloudflare report has a fixture-based confusion matrix, with "live observations clearly separated and labelled", or "Not executed" | §11.2; §10 |
| 4 | The no-crawl report proves "only permitted resources were requested": zero bait, sitemap and subresource hits | §11.3; §4; §10 |
| 5 | The performance report covers throughput, memory and concurrency "against the section 8 targets": 1,000 origins via the HTTP adapter "in under 5 minutes … at default politeness limits", and "peak RSS under 500 MB without browsers", the latter judged only on a defensible process-tree peak RSS, otherwise NOT MEASURED (§13 T2) | §11.4; §8 |
| 6 | The security summary has SSRF results, pip-audit, bandit, upload tests and accepted risks; pip-audit and bandit "clean, or exceptions documented" | §11.5; §8 |
| 7 | "Full test suite, no-crawl suite, type checks, lint, import contracts and security checks pass" | §14 |
| 8 | No fabricated figures; mock results labelled; live results "labelled live and dated" | §0.1; §10 |
| 9 | All ten §12 commands provided in both `tasks.ps1` and the `Makefile`; running the `Makefile` reported UNVERIFIED until a host with `make` runs it | §12; A11 option (c) |
| 10 | No escalation after `challenge_detected`, `access_denied` or `rate_limited` in any benchmark run | §4; §7.3.6 |

Pass or fail on anything else follows §13.2 (A9, decided 2026-12-07).

## 10. Recommended first implementation phase

**P0, then P1**, with P2 alongside.
- P2 needs no new decision, is fixture-only and test-only, and turns the existing 623-test harness
  into the §11.3 report.
- P1 starts with the network isolation: the fleet on distinct loopback addresses, its manifest,
  `FixtureOnlyGuard`, `BenchmarkContainer`, and the §N tests. The performance target depends on
  distinct hosts, and every later phase depends on the isolation.

## 11. Outstanding risks and blockers

| Risk or blocker | Effect | Mitigation |
|---|---|---|
| Rate limiter keyed by host name | 1,000 origins on one address cannot meet §8 | Distinct loopback hosts (bind check passed; limiter by inspection) |
| Isolation guard cannot reach some code path | The benchmark would need broader SSRF relaxation | Wiring checked by inspection (§2); a test fails if a plain guard is built; otherwise stop and propose (A12), never `allow_private_addresses` |
| Synchronous path is sequential (issue 27); the CLI binary cannot take the isolation guard | The synchronous figure may miss the target; it is measured through `AnalyseRun` in-process, not the binary | Report both paths and say how each was driven; any fix is a separate production proposal |
| Windows has no exact tree RSS for a multi-process tree | Browser rows, and any multi-process HTTP tree, have no defensible tree peak RSS | Stated only when `TotalProcesses == 1`; otherwise NOT MEASURED (§13 T2). No substitute metric. |
| `make` not installed here | The `Makefile` cannot be executed on this host | Check it by reading it and by `test_task_parity.py`; report running it as UNVERIFIED |
| Exports built in the request (§2.26) | Memory and time on 1,000 origins unknown | Measure in B4 |
| Camoufox does not launch here | §11.1 row without numbers | Honest row, or approved other host |
| pip-audit online | §8 "pip-audit … clean" cannot be shown without it | Approval A10 |
| No thresholds beyond §8 | No pass or fail for most metrics | Approval A9, decided before the runs |
| Self-made diagnostic corpus | Measures agreement with our own signatures | Stated in the report; optional live observations |
| Windows timer and noise | Latency percentiles noisy | Repetitions; host load recorded |
| Gates 6–8 formal review paused | Stage 10 validates their code without that sign-off | Decided (O1): not blocking for preparation and fixture-only testing; their acceptance stays explicitly UNRESOLVED |

**Blockers before implementation:** approval of this plan (given conditionally, 2026-12-07); A6,
A8, A9 and A11 (answered 2026-12-07, §13); the user's review of the revised register (pending).

## 12. Readiness recommendation

**READY WITH PREREQUISITES.**

Why:
- The code is green on the current HEAD: 3315 passed; 504 security-related and 623 no-crawl tests
  re-run on `b850b78`.
- The tree is clean, and Stage 9 is accepted.
- The work Stage 10 asks for is reports from real runs. It can be built test-only on the existing
  fixtures.
- What is missing is the harness, not the platform.

Prerequisites, in order:
1. Your approval of this plan, the phases and the "test and tooling only" boundary (**given
   conditionally 2026-12-07**), including the
   §N isolation guard in place of `allow_private_addresses`.
2. Answers to A6, A8, A9 and A11: **answered 2026-12-07 with corrections** (§13).
3. A decision on A10 (pip-audit online): **approved for one run** (§13).
4. Optional, each separate: A1a, A1b, A1c (live); A2 (archive); A5 (Camoufox host): **not
   given**.
5. **The user's review of the revised §13 register: pending.** P1 does not start before it.

Issue 6, CI, the API fields, bot verification and Content-Signal `use` are **not** prerequisites.
They are outside Stage 10 by the specification.

## 13. P0 decision register (final, revised 2026-12-07)

**Record:**
- The user conditionally approved Stage 10 on 2026-12-07, test and tooling only.
- The user approved P0 the same day with four corrections:
  1. **A6 statistics:** median and p95 are the primary latency statistics, and p99 is exploratory
     and low-confidence.
  2. **A8/A9 memory:** "peak RSS" only. It must come from a defensible process-tree RSS, or the
     target is NOT MEASURED, with no substitute metric.
  3. **A11:** option (c).
  4. **O1:** Gates 6–8 stay formally unresolved.
- Every other recommendation was approved as presented.
- Nothing has been implemented. **P1 waits for the user's review of this register.**

### 13.1 Decisions

| Id | Decision | Status | Where applied |
|---|---|---|---|
| **A6** | **B1:** the 13 existing fixture scenarios. HTTP and curl_cffi: 20 passes (about 260 samples). Playwright: 10 passes (about 130). Camoufox: the same if it launches, otherwise its exact error. One warm-up pass discarded. Cold start: 5 fresh processes, median and maximum. **Latency: median and p95 are primary; p99 is exploratory and low-confidence, with n shown (correction 1).** **B2:** about 85 synthetic labelled samples (7 challenge classes × 5, 8 provider sets × 5, 10 negatives); labels and SHA-256 manifest fixed before the run. **B4:** 1,000 distinct loopback hosts. Mix A (decides §8): 100% valid, sizes 60% under 2 KB, 30% 2–32 KB, 10% 32–256 KB, seeded. Mix B (reported only): 85% valid, 5% 404, 5% 403, 3% 5xx, 2% slow. 3 runs per path and mix. **Issue 32:** deferred. | **Approved, corrected** | Benchmark plan B1, B2, B4 |
| **A8** | Standard library and OS interfaces only; no new dependency. The platform runs as a child process in a Windows Job Object; the harness and fleet are outside it. `TotalProcesses` (exact) says whether the tree was one process. The tree peak RSS is that process's `PeakWorkingSetSize` (Linux `VmHWM`). Samples every **100 ms**, for the timeline only. Linux designed, unverified. | **Approved, corrected** (§M rewritten) | Benchmark plan §M |
| **A9** | See §13.2 (T1–T9) | **Approved, corrected** | Benchmark plan B1, B2, B4, §M.6; execution plan P4–P6 |
| **A10** | One online `pip-audit` run over the pinned lockfile export. It sends package names and versions to a vulnerability database, never project data. Configured not to install anything (flags confirmed with `--help` first). JSON output kept for §11.5. A vulnerability found is a production change (A12). | **Approved** | Execution plan P3 |
| **A11** | **Option (c):** all ten §12 names in both `tasks.ps1` and a new `Makefile`, with equivalent behaviour where possible; the existing `tasks.ps1` names kept. Running the `Makefile` is **UNVERIFIED** until a host with `make` runs it. | **Approved, corrected** (was (a)) | Execution plan "The §12 commands"; matrix S10-8 |
| **O1** | The paused formal review of Gates 6–8 **does not prevent** Stage 10 preparation or fixture-only testing. **Their acceptance stays explicitly unresolved**; no Stage 10 document or report represents them as formally accepted. | **Approved, corrected** | This report §2 and §11; matrix §3 |
| O2 | Value scenarios (§7.3.5) do not exist as fixtures. Build them as test-only fixtures in `benchmarks/` where a genuine local fixture is possible, without changing `tests/fixtures/server.py`; otherwise report "value not measured on fixtures". | Approved | Benchmark plan B1 |
| O3 | Tool-path configuration only: `benchmarks` added to the mypy paths in `tasks.ps1` and `ci.yml`; pytest `pythonpath` in `pyproject.toml` only if the import needs it | Approved | Execution plan P1 |
| O4 | Harness and §N isolation tests in `tests/benchmarks/`, in the default suite: fixture only, fast, including the 10-host smoke. Full runs only through `bench`, never in `pytest`. | Approved | Execution plan P1 |
| O5 | ADR 0026 for the harness, the isolation guard and the memory method, written in P1 | Approved | Execution plan P1 |
| O6 | In P1: add the §12 commands to CLAUDE.md "Commands", and correct LIMITATIONS §2.29 (inconsistency 4 below) | Approved | Execution plan P1 |
| O7 = A5 | Camoufox on another host | **Not given.** The row reports the launch error. | Benchmark plan B1 |
| O8 = A1a, A1b, A1c | Live infrastructure, execution, observations | **Not given.** Deferred until after P6; each separately. Live sections read "Not executed". | Execution plan P7 |
| O9 = A12 | A production change found necessary is stopped, recorded with evidence and reproduction steps, proposed separately, and waits for approval | Approved (standing rule) | All phases |
| O10 | How R-10 leaves `NOT_YET` | Decided at P5 once data exists; otherwise its reason is updated | Execution plan P5 |
| O11 | B4 database: a temporary SQLite file per run | Approved | Benchmark plan B4 |
| O12 | Order P1, P2, P3, P4, P5, P6; one commit per phase, each with approval | Approved | Execution plan |
| A2, A3, A4, A7 | Archive live run; issue 6 steps I2–I5; bot verification; CI remote | **Not given**; outside Stage 10 | §7 |

### 13.2 Thresholds (A9)

| # | Threshold | Decision |
|---|---|---|
| T1 | §8 time | The **queued path** with Mix A decides: under 5 minutes in **each** of the 3 runs. The synchronous path is reported only. |
| T2 | §8 memory, "peak RSS under 500 MB without browsers" | **Only** the process tree's peak RSS, defensible only when `TotalProcesses == 1`; then it is that process's OS-tracked `PeakWorkingSetSize` (Linux `VmHWM`), under 500,000,000 bytes in each run. Otherwise **NOT MEASURED**. Sampled working sets, summed per-process peaks and the job commit peak are different measurements; none is substituted, and none is called a bound on tree RSS (correction 2). |
| T3 | A §8 miss, or NOT MEASURED | Reported as "NOT MET" or "NOT MEASURED". The Stage 10 gate is **not passed** on that criterion until the user decides: accept it as a limitation, or approve separate work (A12). Politeness is never relaxed. |
| T4 | B1 latency, CPU, cold start, footprint | Reported only |
| T5 | B2 accuracy | Reported only; every misclassification listed. Hard checks: zero escalations after a challenge, refusal or rate limit; zero provider `CONFIRMED`. |
| T6 | B4 concurrency invariants | Hard pass or fail: peak jobs ≤ `global_concurrency`; ≤ 1 request in flight per host; no job handed to two workers |
| T7 | Exports at 1,000 origins | Reported only |
| T8 | B3 no-crawl | The specification's own: 0 bait, 0 sitemap, 0 subresource hits |
| T9 | Coverage | The existing 85% and 95% gates; no new gate |

### 13.3 Remaining measurement limitations

1. **RSS on Windows means the working set.** Windows has no field named RSS. The equivalence is an
   interpretation, stated in every report.
2. **No tree RSS for a multi-process tree.** Browser rungs therefore report the tree peak RSS as
   NOT MEASURED. If the HTTP tree ever has more than one process, the 500 MB target is NOT
   MEASURED.
3. **Reading after exit is unverified.** Whether `PeakWorkingSetSize` can be read after the process
   exits, through an open handle, is established in P1. If it cannot, the read happens before a
   controlled exit, and the report says shutdown is excluded.
4. **Linux is unverified.** It needs a kernel counter of processes ever in the cgroup. Without
   one, the Linux tree is NOT MEASURED.
5. **"500 MB" is not defined in bytes** by the specification. The stricter 500,000,000 bytes is
   used, and the raw byte count is reported.
6. **The 100 ms samples are a timeline only**, never a peak or a bound.
7. **Small p99 samples.** p99 from about 130–260 samples rests on very few observations, so it is
   exploratory and low-confidence.
8. **Near-zero fixture latency.** Throughput is an upper bound for real networks.
9. **Running the `Makefile` is unverified** until a host with `make` runs it.
10. **`package` is unverified if offline.** If the `hatchling` backend is not cached, `package`
    is reported unverified rather than fetched.

### 13.4 Decisions and the phases that need them

| Phase | Needs (all now answered) |
|---|---|
| P1 | A8, A11 (c), O3, O4, O5, O6; A6 for the smoke dataset |
| P2 | Nothing new |
| P3 | A10 |
| P4 | A6 (corpus), A9 T5 |
| P5 | P1; A6; A8; O2; O10 (A5 not given) |
| P6 | P1; A6; A8; A9 T1–T3, T6, T7 |
| P7a, P7b, P7c | A1a, A1b, A1c: **not given** |
| P8 | All of the above |

---

## Inconsistencies found in existing docs (proposed corrections; not made)

1. PROGRESS's "Gate 9 decision" lists "HTMX is not vendored" as a limitation. It is superseded by
   `200de55`. The closing-review section already says so, so no change is proposed.
2. `benchmarks/README.md` says the harnesses "land in Stage 10". That stays accurate.
3. CLAUDE.md "Commands" has no `bench` command. With O6, P1 adds the §12 commands; not now.
4. `docs/LIMITATIONS.md` §2.29 says "only `tasks.ps1` exists, and it has no `e2e`, `bench`, `run`
   or `package` target". `tasks.ps1` also lacks `setup`, `typecheck` and `test-nocrawl` under
   those names (it has `install`, `types`, `nocrawl`). Proposed: list all seven names; it is not
   corrected here. With A11 option (c) and O6, P1 adds all ten names and updates §2.29.
5. CLAUDE.md "Hard scope rules" will need a change only if issue 6 step I3 is approved (see its
   design).
