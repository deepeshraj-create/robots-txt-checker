# Stage 10 requirement matrix

- **Status:** planning document. Written 2026-12-07 and corrected the same day after the user's
  review. Nothing here is implemented. Stage 10 was conditionally approved on 2026-12-07 (test
  and tooling only), and the P0 decisions were approved the same day with four corrections.
  Approval ids (A-n, O-n, T-n) refer to `STAGE_10_READINESS_REPORT.md` §7 and §13.
- **Authority:** the original mission specification,
  `../Claude outputs/CLAUDE_CODE_PROMPT_Robots_Intelligence_Platform.md` (306 lines, read in full,
  read only). Section numbers below are that document's.
- **Baseline:** `master` at `b850b78`. Code is identical to `200de55`: `git diff --stat 200de55 HEAD --
  src tests migrations pyproject.toml uv.lock` is empty.

Verification statuses: **VERIFIED** (direct inspection or a test run in this session),
**DOCUMENTED ONLY**, **PARTIALLY VERIFIED**, **UNVERIFIED**.

---

## 1. How the specification defines Stage 10

The specification has **no Stage 10 section of its own**. Stage 10 is defined by one row of the
§9 gate table, which points to §11. The other requirements below are pulled in by that row's
words ("benchmarks, security, performance, Cloudflare validation, no-crawl validation") or by
§13 and §14, which name the §11 reports.

| Ref | Original wording (quoted) |
|---|---|
| §9, "STAGES AND GATES", row 10 | Stage "10 Validation"; Work "Benchmarks, security, performance, Cloudflare validation, no-crawl validation"; Gate "Reports generated from real runs (section 11)" |
| §9, row 11 (for the boundary only) | "11 Release": "Docs, final ZIP + verification, run instructions"; gate "Clean checkout → install → full test suite passes" |
| §11 heading | "VALIDATION REPORTS (generated from actual runs; include exact commands and raw numbers)" |
| §0.1 | "Never fabricate test results, benchmark numbers, screenshots or validation reports. … Mock-based results must be labelled as mock results and never presented as proof of live production access." |

**NOT FOUND in the specification:** a Stage 10 section with its own subsections; any numerical
threshold except the two in §8 "Performance"; a definition of "real runs" beyond §11's "actual
runs"; dataset sizes for the live samples; an accuracy target for the Cloudflare report.

---

## 2. Requirements in Stage 10 scope

### S10-1: Adapter benchmark

| Field | Content |
|---|---|
| 1. Reference | §11.1 "Adapter benchmark"; §13 deliverable 11 "Adapter benchmark report"; §5 ("… → remaining reports → benchmarks"); AUDIT R-10 |
| 2. Requirement | Quoted: "(`benchmarks/`, using a real harness, not estimates): per adapter, success rate, valid-response rate, latency p50/p95/p99, CPU time, peak RSS, cold-start time, install footprint (disk, extra binaries), installation steps. Run against the fixture server (deterministic) and, separately, an opt-in live sample. State plainly whether browser adapters justify their cost, and do not assume they are better." |
| 3. Implementation | **P5 (2026-12-07): report generated** — `docs/reports/ADAPTER_BENCHMARK.md` by `python -m benchmarks adapters`: HTTP and curl_cffi 20 passes, Playwright 10, over the 13 fixture scenarios; median latency HTTP 14.6 ms, curl_cffi 7.2 ms, Playwright 112.5 ms; tree peak RSS HTTP 120,897,536 and curl_cffi 105,566,208 bytes (one process), Playwright NOT MEASURED (149 processes); Camoufox did not launch (`spawn UNKNOWN`); browser value not measured on fixtures, so Playwright is "not justified on this evidence"; R-10 stays `NOT_YET` pending approval. *Before P5:* **Missing.** `benchmarks/` holds only `README.md` ("Performance and parity harnesses land in Stage 10"). The four adapters exist: `infrastructure/retrieval/http.py`, `curl.py`, `browser.py`, `camoufox.py`. |
| 4. Verification | VERIFIED absent (directory listing). Adapter behaviour: VERIFIED by the full suite on `200de55` this session (3315 passed). |
| 5. Evidence | `tests/integration/test_http_adapter.py`, `test_curl_adapter.py`, `test_browser_adapter.py`, `test_camoufox_adapter.py`; the Prometheus `retrieval_seconds` histogram (`infrastructure/observability/metrics.py`) |
| 6. Files | `benchmarks/` (new), `tests/fixtures/server.py` (reuse), `infrastructure/retrieval/*`, `tests/unit/test_capability_matrix.py` (holds R-10 in `NOT_YET`) |
| 7. Missing | The harness. CPU-time, peak-RSS and cold-start measurement. Install footprint. The live sample. **No memory library is a dependency** (`psutil` is absent). The plan measures the **whole process tree** with stdlib `ctypes` (a Windows Job Object), including browser subprocesses, and adds no dependency (benchmark plan §M). A tree peak RSS is defensible only when the tree is one process (`TotalProcesses == 1`), so **browser rows report the tree peak RSS as NOT MEASURED**, with per-process peaks listed but never summed (§M.3, P0 correction 2). **Camoufox does not launch on this host** (issue 19), so its row will say so. |
| 8. Validation | A fixture run under the benchmark's network isolation (benchmark plan §N), repeated as approved (A6: 20 passes for HTTP and curl_cffi, 10 for browsers, one warm-up discarded), producing raw per-request numbers. **Median and p95 are the primary latency statistics; p99 is reported as exploratory and low-confidence** with its sample count (P0 correction 1). Value scenarios (§7.3.5) give the benefit side. The optional live sample needs A1a–A1c; without them it is reported "Not executed". |
| 9. Deliverable | `benchmarks/` harness; `docs/reports/ADAPTER_BENCHMARK.md` with raw data files |
| 10. Acceptance | §9: generated from real runs; §11: exact commands and raw numbers; §11.1: a plain statement on whether browser adapters justify their cost, derived from measured cost **and** value (benchmark plan B1, "R-10 and §11.1"). **No numeric threshold in the specification, and none added (A9 T4).** The specification's "p50/p95/p99" are all reported; p99 carries the low-confidence label. |
| 11. Dependencies | Benchmark foundation (execution plan P1); A8 memory method; A5 (not given) for a Camoufox row with numbers |
| 12. Risks | Windows timer resolution; noisy laptop; browser cold start dominated by disk cache state; no defensible tree RSS for multi-process browser trees (§M.3); no value-scenario fixture exists yet (O2); Camoufox row empty |
| 13. Approval | Fixture part: the plan, A6, A8 (given 2026-12-07). Live sample: **A1a, A1b, A1c** (never Camoufox). R-10 ledger change in `test_capability_matrix.py`: approval, and only through a test of a real benchmark property, never a bare reference. |

### S10-2: Cloudflare validation report

| Field | Content |
|---|---|
| 1. Reference | §11.2 "Cloudflare validation report"; §13 deliverable 12; §9 row 10 "Cloudflare validation"; §7.4 for what is classified |
| 2. Requirement | Quoted: "fixture-based detection and classification accuracy (confusion matrix), live observations clearly separated and labelled." |
| 3. Implementation | **P4 (2026-12-07): report generated** — `docs/reports/CLOUDFLARE_VALIDATION.md` by `python -m benchmarks cloudflare` over an 85-sample synthetic labelled corpus (`benchmarks/corpus/diagnostics/`, manifest-fixed): challenge 77/85, detected 84/85, provider 79/85 (reported only, A9 T5); 0 escalations after a stop status; 0 provider `CONFIRMED`; 14 misclassifications listed as findings; live section NOT EXECUTED; IP-range signal absent (issue 6). *Before P4:* **Classifier implemented; report missing.** `domain/diagnostics/providers.py`, `challenges.py`, `managed_robots.py`; classes include managed challenge, JS challenge, Turnstile, interactive CAPTCHA, block page, rate-limit page, none, unspecified (`challenges.py`). |
| 4. Verification | PARTIALLY VERIFIED. Tests exist and passed on `200de55`: `test_challenge_classification.py` (40 test functions), `test_provider_detection.py` (18), `test_managed_robots_block.py` (14). No labelled corpus and no confusion matrix exist. No live signal has ever been seen (LIMITATIONS §2.10, §2.11). |
| 5. Evidence | The tests above; LIMITATIONS §2.10–§2.11 |
| 6. Files | `domain/diagnostics/*`, `tests/unit/test_challenge_classification.py`, `tests/fixtures/server.py` (`_challenge`) |
| 7. Missing | A labelled fixture corpus (one sample per class and provider, plus negatives); a harness that runs the classifier over it and prints the matrix; the live part. **The IP-range signal of §7.4 does not exist (issue 6)**, so the report must state that this signal is absent. |
| 8. Validation | Offline: the domain classifier over the corpus, and the same corpus served by the fixture server through the full ladder, under the benchmark's network isolation (benchmark plan §N). Live: only with A1a–A1c; otherwise "Not executed". |
| 9. Deliverable | `docs/reports/CLOUDFLARE_VALIDATION.md` with the matrix and per-sample results |
| 10. Acceptance | Matrix generated from a run; live observations separated and labelled; zero escalations after a challenge, refusal or rate limit; zero provider `CONFIRMED`. **Accuracy: reported only, every misclassification listed as a finding (A9 T5, 2026-12-07); no numeric threshold.** |
| 11. Dependencies | Corpus provenance: samples must be synthetic or sanitised, never real captured third-party pages with identifiers |
| 12. Risks | A self-made corpus measures agreement with our own signatures, not real-world accuracy. The report must say so. |
| 13. Approval | Fixture part: the plan, A6 (about 85 samples), A9 (T5). Given 2026-12-07. Live observations: **A1a, A1b, A1c**; otherwise the live section reads "Not executed". |

### S10-3: No-crawling validation report

| Field | Content |
|---|---|
| 1. Reference | §11.3; §13 deliverable 13; §9 row 10 "no-crawl validation"; §4; §10 "No-crawling test suite" |
| 2. Requirement | Quoted: "request logs summary proving only permitted resources were requested." |
| 3. Implementation | **P2 (2026-12-07, uncommitted): report generated** — `docs/reports/NO_CRAWL_VALIDATION.md` plus `NO_CRAWL_VALIDATION.requests.jsonl`, by `python -m benchmarks nocrawl`; gate PASSED (0 bait, sitemap, sub-resource hits; Camoufox rows skipped). *Before P2:* **Harness implemented; report missing.** `tests/nocrawl/` (6 files). `FixtureServer` records every request (`record`, `paths`, `bait_hits` in `tests/fixtures/server.py`). |
| 4. Verification | VERIFIED: `-m nocrawl` gave 623 passed, 2 skipped on `200de55` this session. The summary report does not exist. |
| 5. Evidence | `tests/nocrawl/test_per_adapter_scope.py`, `test_network_level_scope.py`, `test_retrieval_policy.py`, `test_probe_sends_no_request.py`, `test_discovery_scope.py`, `test_history_scope.py`, `test_tree_contains_no_crawler.py` |
| 6. Files | `tests/nocrawl/*`, `tests/fixtures/server.py`, `benchmarks/` or `scripts/` (report generator) |
| 7. Missing | A run that collects the fixture server's request logs across adapters and the orchestrator, and writes a summary: every path requested, by adapter, with zero bait hits. Camoufox rows are skipped on this host (issue 19). |
| 8. Validation | Fixture only |
| 9. Deliverable | `docs/reports/NO_CRAWL_VALIDATION.md` plus the raw request log |
| 10. Acceptance | From §4/§10: the only paths requested are `/robots.txt` and permitted redirect targets; sitemaps and bait pages get **zero** hits; browser adapters make zero subresource requests. This is the specification's own criterion. |
| 11. Dependencies | None beyond the plan |
| 12. Risks | Low. Skipped Camoufox rows must be shown as skipped, never as passed. |
| 13. Approval | No extra approval (fixture only) |

### S10-4: Performance report

| Field | Content |
|---|---|
| 1. Reference | §11.4 "Performance report"; §8 "Performance"; §13 deliverable 14; §9 row 10 "performance" |
| 2. Requirement | §11.4 quoted: "throughput, memory, concurrency behaviour against the section 8 targets." §8 quoted: "Targets to measure (not assume): 1,000 origins via HTTP adapter in under 5 minutes on a laptop at default politeness limits, and peak RSS under 500 MB without browsers." |
| 3. Implementation | **P6 (2026-12-07): report generated** — `docs/reports/PERFORMANCE.md` by `python -m benchmarks performance`, 12 runs of 1,000 origins: T1 **NOT MET** (queued Mix A 307.7, 287.7, 291.5 s); T2 **NOT MET** (synchronous path 686,940,160–762,621,952 bytes in all six runs; queued path 196,579,328–209,276,928 bytes); T6 invariants pass; exports JSON 566 MB/119.2 s, CSV 119.2 s, XLSX 219.1 s, TXT 76.2 s. Issue 43. *Before P6:* **Missing.** No harness and no figure (LIMITATIONS §2.8). |
| 4. Verification | VERIFIED absent. Concurrency machinery is VERIFIED by tests (job worker, deterministic since `3dc835a`). |
| 5. Evidence | `application/use_cases/job_worker.py`, `queued_run.py`; `infrastructure/system.py` `TokenBucketRateLimiter`; `config.py` `global_concurrency`, `browser_concurrency` |
| 6. Files | `benchmarks/`, `tests/fixtures/server.py` (or a new benchmark fixture fleet) |
| 7. Missing | A 1,000-origin dataset; a fleet that serves it; RSS sampling; the run itself. **Design point found in this review:** the rate limiter is keyed by host name, not by port (`analyse_origin.py` `_hold(resource.origin.host)`; `http.py` `acquire(current.host)`). 1,000 origins on one loopback address would be one host, at most one request per second: at least 1,000 s, so the target could not be met by construction. The fleet needs 1,000 distinct hosts. Also, the synchronous path (`AnalyseRun`, the CLI) is sequential; only the queued path runs origins concurrently (issue 27). |
| 8. Validation | Fixture fleet of distinct loopback hosts under the benchmark's network isolation (benchmark plan §N). Two paths: the queued path through `create_app(container=…)`, and the synchronous `AnalyseRun` in-process (the CLI binary builds its own container and cannot be given the isolation guard). Memory measured over the platform's process tree (§M). |
| 9. Deliverable | `docs/reports/PERFORMANCE.md` with raw timings and memory samples |
| 10. Acceptance | **From §8:** 1,000 origins via the HTTP adapter in **< 5 minutes**, and peak RSS **< 500 MB** without browsers, over the complete process tree of the platform under test (§M). Both are "targets to measure (not assume)". **Decided (A9, 2026-12-07):** T1, the queued path with Mix A under 5 minutes in each of 3 runs; T2, the tree peak RSS (the single process's OS-tracked `PeakWorkingSetSize`, Linux `VmHWM`) under 500,000,000 bytes in each run, **only when `TotalProcesses == 1`**, otherwise **NOT MEASURED**, with no other memory metric substituted (benchmark plan §M.6); T3, a miss or NOT MEASURED leaves the Stage 10 gate unpassed on that criterion until the user decides; T6, the concurrency invariants are hard checks. |
| 11. Dependencies | Benchmark foundation (P1); the distinct-host fleet; the isolation guard; A6, A8, A9 |
| 12. Risks | **Network isolation:** the benchmark does **not** use `allow_private_addresses`, which would open all of 127/8 and RFC 1918. A test-tooling `FixtureOnlyGuard` allows only the fleet's exact `(address, port)` pairs; production SSRF code is unchanged (§N). If some code path cannot be given that guard, the phase stops and a production change is proposed separately (A12). **Loopback hosts:** Windows serving 127.0.0.2 and up is **PARTIALLY VERIFIED**: a scratch socket test on 2026-12-07 bound and connected to three such addresses. The limiter keys on the host string by inspection, not yet at runtime. **Fixture latency** is near zero, so the result is an upper bound on throughput, not a real-network figure. |
| 13. Approval | A6 (dataset: Mix A decides, Mix B reported only; 3 runs per path), A8 (memory method), A9 (T1–T3, T6). All given 2026-12-07. |

### S10-5: Security summary

| Field | Content |
|---|---|
| 1. Reference | §11.5 "Security summary"; §8 "Security"; §13 deliverable 15; §9 row 10 "security" |
| 2. Requirement | §11.5 quoted: "SSRF test results, pip-audit, bandit, upload tests, and any accepted risks." §8 quoted, in part: "dependency audit (pip-audit) and bandit clean, or exceptions documented." |
| 3. Implementation | **P3 (2026-12-07): summary generated** — `docs/reports/SECURITY_SUMMARY.md` by `python -m benchmarks security`: 19 classes VERIFIED, 0 gaps; bandit `src` 0 issues; bandit `benchmarks` 15 findings, each a documented exception; pip-audit (A10, one online run) 133 packages, 0 vulnerabilities. *Before P3:* **Controls implemented; summary missing.** SSRF guard `infrastructure/network/ssrf.py`; upload handling `infrastructure/inputs/upload.py`; API and dashboard controls (Stage 9 closing review). |
| 4. Verification | PARTIALLY VERIFIED. bandit exit 0 on `200de55` this session; SSRF tests (`test_ssrf_guard.py`, 27 test functions) passed in the full run; upload tests exist in `test_api_runs.py`, `test_dashboard.py`, `test_exports.py`. **`pip-audit` has never been run** (online query). |
| 5. Evidence | As above; `test_api_security.py`; `test_logging_redaction.py` |
| 6. Files | Tests only; the report generator |
| 7. Missing | The pip-audit run; collecting SSRF and upload test results into one report; a list of accepted risks drawn from LIMITATIONS |
| 8. Validation | Offline: SSRF, upload, bandit. Online: pip-audit (queries a vulnerability database, not a target site) |
| 9. Deliverable | `docs/reports/SECURITY_SUMMARY.md` |
| 10. Acceptance | §8: pip-audit and bandit **clean, or exceptions documented** |
| 11. Dependencies | Approval for the pip-audit online query |
| 12. Risks | pip-audit results change over time; record the date and database |
| 13. Approval | **A10** for pip-audit (outbound query): **given 2026-12-07 for one run.** Without it, pip-audit is reported "not run" and the §8 pip-audit condition "unmet". The offline parts: the plan only. |

### S10-6: Report discipline (applies to S10-1 to S10-5)

| Field | Content |
|---|---|
| 1. Reference | §11 heading; §0.1; §0.2; §14 bullet "Docs and the reports in section 11 generated from real runs." |
| 2. Requirement | Every report from an actual run, with exact commands and raw numbers; mock results labelled as mock; live results labelled live and dated (§10) |
| 3–5. Status | Process requirement; applies when the reports are written. The project already records commands in PROGRESS (VERIFIED by reading it). |
| 10. Acceptance | Each report carries its command lines, host description, date, commit, and the raw data file |
| 13. Approval | No |

### S10-7: Opt-in live sample and live smoke tests

| Field | Content |
|---|---|
| 1. Reference | §10 "Live smoke tests"; §11.1 "an opt-in live sample"; §11.2 "live observations clearly separated and labelled" |
| 2. Requirement | Quoted §10: "a separate, opt-in marker (`-m live`) against a handful of public sites, **never** in CI. Results must be labelled live and dated." |
| 3. Implementation | **Partial.** The `live` marker exists and is deselected by default (`pyproject.toml` markers; `tests/conftest.py`). Only two live files exist, both cassette recorders (`tests/live/test_record_discovery_cassettes.py`, `test_record_history_cassettes.py`). No live smoke test of retrieval exists. |
| 4. Verification | VERIFIED by inspection (marker text and file list) |
| 7. Missing | Three separate things, each approved on its own (execution plan P7): **(a) infrastructure**, a live smoke file that skips without an approved site list, plus a static test that CI never selects `live` (A1a, code only, no requests); **(b) execution**, a run against an approved list (A1b, per run); **(c) observations**, live report sections from (b)'s output only (A1c) |
| 10. Acceptance | Opt-in, deselected by default, never in CI, labelled live and dated. **If not approved, every live section reads "Not executed"**, and fixture results are never presented as live. |
| 12. Risks | Outbound traffic to third parties; politeness; results not reproducible |
| 13. Approval | **A1a, A1b, A1c, separately.** No live request is authorised by approving the plan. Camoufox is excluded from any live run (standing restriction). |

### S10-8: The §12 commands (`bench` and the other nine)

| Field | Content |
|---|---|
| 1. Reference | §12 "CI/CD": "Provide a `Makefile` **and** a `tasks.ps1` (PowerShell) exposing the same commands: … `bench` …" |
| 2. Requirement | §12 quoted: "Provide a `Makefile` **and** a `tasks.ps1` (PowerShell) exposing the same commands: `setup`, `lint`, `typecheck`, `test`, `test-nocrawl`, `e2e`, `bench`, `run`, `migrate`, `package`." |
| 3. Implementation | **Missing.** There is no `Makefile`, and `tasks.ps1` has no `bench` (VERIFIED by reading it). Of the ten §12 names, `tasks.ps1` has `lint`, `test` and `migrate`. It has `setup`, `typecheck`, `test-nocrawl` and `e2e` only under other names (`install`, `types`, `nocrawl`, `browser`), and lacks `bench`, `run` (it has `serve`) and `package`. `make` is not installed on this host (`command -v make`: not found). |
| 7. Missing | **Decided (A11, option (c), 2026-12-07): all ten §12 names in both `tasks.ps1` and a new `Makefile`**, with equivalent behaviour where possible (mapping in the execution plan, "The §12 commands"). The existing `tasks.ps1` names are kept. What stays open after Stage 10: the Docker image in §12's build job and the final ZIP (Stage 11). |
| 10. Acceptance | The ten names exist in both files (static `test_task_parity.py`). The `tasks.ps1` commands run here. `package` runs offline, or is reported unverified if the build backend is not cached. **Running the `Makefile` is reported as UNVERIFIED** until a host with `make` runs it; `make` is not installed here. |
| 13. Approval | **A11: option (c), given 2026-12-07.** |

---

## 3. Stage 10 acceptance, from the specification

- §9 gate: "Reports generated from real runs (section 11)": the five §11 reports exist and each
  was generated from an actual run.
- §14 (the parts that concern Stage 10): "Full test suite, no-crawl suite, type checks, lint,
  import contracts and security checks pass" and "Docs and the reports in section 11 generated
  from real runs".
- §0.1: no fabricated figures; mock and live labelled. §10: live results "labelled live and
  dated", and "Not executed" where no live run was approved.
- §12: all ten commands in both `tasks.ps1` and the `Makefile` (S10-8, A11 option (c)); running the
  `Makefile` is unverified on this host.
- §8, as the §11.4 and §11.5 targets: "1,000 origins … under 5 minutes", "peak RSS under 500 MB
  without browsers", and "pip-audit and bandit clean, or exceptions documented".
- No other numerical threshold applies: the user decided on 2026-12-07 (A9) that none is added.
- Gates 6–8: their formal review stays **unresolved** (O1). That does not block Stage 10's fixture
  work, and Stage 10 does not represent them as accepted.

---

## 4. Items that are NOT Stage 10 by the specification

These were found open, but the specification places them elsewhere. They are listed so that none
is silently folded into Stage 10.

| Item | Specification reference | Stage it belongs to | Note |
|---|---|---|---|
| Issue 6, provider IP-range lists | §7.4 | 6 (Master Agent) | Separate ADR; see `ISSUE_6_PROVIDER_RANGE_DESIGN.md` |
| `trace <url>` CLI | §8 "Observability" | No stage named; nearest is 4/9 | LIMITATIONS §2.29 |
| Docker image build; migrations up/down in CI | §12 | 4 (foundation, "CI file valid") | LIMITATIONS §2.29. The ten §12 commands, including `package` (a wheel and sdist), are now Stage 10 work (S10-8, A11 option (c)). |
| CI never executed (issues 12, 21) | §12; §14 | 4 / 11 | Needs a git remote |
| Postgres "tested in CI" | §3 "Data" | 4 | Not checked in this review: CI has no Postgres service (VERIFIED by reading `ci.yml`) |
| `vulture` dead-code check | §8 "Code quality" | No stage named | LIMITATIONS §2.29 |
| `SETUP.md`, `COMMANDS.md`, final ZIP | §13 items 6, 16, 18; §9 row 11 | 11 | |
| API projection gaps (issues 15, 16, 18) | §7.8; §6.2 | 9 (accepted with limitations) | |
| Bot catalogue verification (issue 31) | §7.5 "Mark any entry you could not verify as `unverified`" | 8 | The specification permits unverified entries |
| Content-Signal `use` (issue 34) | §7.5 | 8 | Awaiting approval |
| Queued-run options, process-local controls (issues 38, 39) | §7.2, §7.3 | 9 (accepted limitations) | Issue 39 matters for any multi-process benchmark |
| Live archive run (issue 29) | §7.6; §9 row 7 "never live in CI" | 7 | Could join the opt-in live sample (S10-7) with approval |
| Rule-analysis speed on real files (issue 32) | No target in the specification | Project decision (PROGRESS deferred it to Stage 10) | Threshold requires approval |
| Test-run hang (issue 37) | None | n/a | Watch item |
