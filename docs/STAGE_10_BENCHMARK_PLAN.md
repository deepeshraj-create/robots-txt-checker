# Stage 10 benchmark and validation plan

- **Status:** planning document. Written 2026-12-07 and corrected the same day after the user's
  review. **P0 decisions approved by the user on 2026-12-07, with four corrections**; they are
  recorded in `STAGE_10_READINESS_REPORT.md` §13 and applied below (§M rewritten; B1, B2, B4
  datasets and statistics filled in). Nothing here has been run, and no number in it is a result.
- **Authority:** the mission specification, §8, §10 and §11. Requirement ids (S10-n) are from
  `STAGE_10_REQUIREMENT_MATRIX.md`; approval ids (A-n) are from `STAGE_10_READINESS_REPORT.md` §7.
- **Thresholds:** only two numbers come from the specification, both in §8 "Performance". The
  user decided on 2026-12-07 (A9, T1–T9) that **no other numeric threshold is added**:
  everything else is reported only, except the design invariants named as hard checks (zero
  escalations, zero provider `CONFIRMED`, the B4 concurrency invariants, zero no-crawl hits).
  The methodology parameters (sampling interval, repetitions, datasets) were approved under A6
  and A8; they are not acceptance thresholds.

## Test classes

| Class | Meaning | Approval |
|---|---|---|
| **Offline (unit)** | Pure functions on in-memory data. No sockets. | The plan |
| **Fixture** | Local fixture servers on loopback; real sockets, no outside host. | The plan |
| **Live** | Real public hosts. `-m live` only, deselected by default, never in CI, labelled live and dated (§10). | **Separately, per run (A1b)** |

**A fixture result is never presented as live validation.** If no live run is approved, every
report's live section reads "**Not executed**: no live validation was approved", and nothing
else.

Every report records:
- the command lines, the commit, the date and the host (OS, CPU, RAM, Python and library versions);
- the raw data file (CSV or JSONL) beside the summary;
- for any result that came from a fake or a mock, the label "mock" (§0.1).

---

## N. Benchmark network isolation (applies to B1–B5)

**Requirement (user, 2026-12-07):** the benchmark may reach only its explicitly configured local
fixture servers. It must not reach:
- other private addresses;
- metadata endpoints;
- reserved or link-local addresses;
- any destination supplied through benchmark input.

Production SSRF behaviour is not changed.

**The setting is not used.** The earlier draft relied on `retrieval.allow_private_addresses=true`.
That setting is **not used** by the benchmark: under it, `ssrf.py` `_is_local_fixture_range`
opens all of 127.0.0.0/8 and RFC 1918 (`10/8`, `172.16/12`, `192.168/16`), with any port
≥ 1024. That is broader than the fleet needs.

**The mechanism: a fixture allow-list guard, built from test tooling only.**

1. **Fleet manifest.** The fleet starts first and writes a manifest: the exact set of
   `(address, port)` pairs it is listening on. The manifest is produced by the fleet, not read
   from benchmark input.
2. **`FixtureOnlyGuard` (in `benchmarks/`, not in `src/`).** It subclasses the production
   `SsrfGuard` and keeps its interface: `check_literal`, `resolve_and_check`, `check_pinned`,
   `decisions`.
   - Before anything else, it refuses with `SsrfBlockedError` any host that is not an IP literal
     in the manifest, and any port that is not that literal's manifest port.
   - Only then does it run the production classification.
   - Effective rule: allowed = manifest pairs only. Every other address is refused, including
     other 127.x addresses, RFC 1918, 169.254.169.254, CGNAT, multicast, reserved, ULA and
     IPv4-mapped forms.
   - The production metadata, multicast, broadcast and reserved refusals still run as a second
     check.
3. **`BenchmarkContainer` (in `benchmarks/`).** It subclasses `interfaces/composition.py`
   `Container` and overrides `ssrf_guard()` to return a `FixtureOnlyGuard`. The production
   wiring makes this enough: every adapter, and the probe, receives its guard through
   `ssrf_factory=self.ssrf_guard` or `self.ssrf_guard()` (composition.py lines 181, 196, 224, 247,
   415, 421). The container's `ssrf` field (line 649) is also set to a `FixtureOnlyGuard`.
4. **Queued path.** `create_app(container=…)` (`interfaces/api/app.py` line 710) accepts the
   benchmark container, so the API and its worker run with the guard.
5. **Synchronous path.** `robots-intel analyse` builds its own container, so it cannot be given
   the guard. The benchmark calls the same use case (`AnalyseRun`) in-process through
   `BenchmarkContainer` instead, and the report says so. The CLI binary itself is not used
   against the fleet.
6. **Settings stay as they are.** `allow_private_addresses` stays **false** and `environment`
   is not `production`. The redirect policy (`RobotsOnlyPolicy`) is unchanged.
7. **Input check (defence in depth).** The harness refuses, before submitting, any input origin
   that is not in the manifest.

**Tests for the mechanism** (`benchmarks/tests/` or `tests/unit/`; fixture or offline only):

| Test | Expected |
|---|---|
| A manifest pair | allowed; the decision is recorded |
| A manifest address with another port | refused |
| A loopback address not in the manifest (e.g. 127.0.0.1 when only 127.0.1.x are listed) | refused |
| 10.0.0.1, 172.16.0.1, 192.168.1.1, 100.64.0.1 | refused |
| 169.254.169.254, `fd00:ec2::254`, 0.0.0.0, 255.255.255.255, 224.0.0.1 | refused |
| `::1`, `fd00::1`, `::ffff:127.0.1.5` (mapped form of a listed address) | refused unless listed in that exact form |
| A hostname, even one resolving to a manifest address | refused (literals only) |
| A redirect from a fleet origin to an off-manifest address, using the fixture's `_redirect_to_private` and `_redirect_to_metadata` scenarios | refused at the hop |
| `check_pinned` with an address the guard never approved | refused |
| `BenchmarkContainer` wiring | each adapter factory and the probe return a `FixtureOnlyGuard`; a test fails if any path builds a plain `SsrfGuard` |
| Production unchanged | `tests/unit/test_ssrf_guard.py` and `tests/nocrawl/` pass unmodified; default `Settings()` has `allow_private_addresses == False` |

**If the override proves insufficient**, for example a code path that builds its own guard, the
phase stops. Making the guard injectable there is a production change. It is proposed separately,
with its own approval (A12), and is never worked around by turning on `allow_private_addresses`.

---

## M. Memory measurement (applies to B1 and B4)

Rewritten on 2026-12-07 after the user's P0 correction 2: "The 500 MB requirement is specifically
peak RSS. … Establish a defensible process-tree RSS measurement. If that cannot be established,
report the 500 MB target as NOT MEASURED. Do not substitute another memory metric to claim a pass."

**Approval A8 (given 2026-12-07):** standard library and OS interfaces only (`ctypes` on
Windows, `/proc` and cgroup files on Linux). No new dependency; `psutil` would need separate
approval and an ADR.

### M.1 What "peak RSS" means here

- **RSS** is the memory of a process that is resident in physical RAM, shared pages included.
- **Windows** has no field called RSS. Its counterpart is the process **working set**
  (`WorkingSetSize`), and the OS keeps that process's lifetime maximum as **`PeakWorkingSetSize`**.
  The OS tracks it continuously; it is **not sampled**. Treating the working set as Windows' RSS
  is an interpretation, and every report states it.
- **Linux:** `VmRSS` is the current RSS, and **`VmHWM`** is the peak RSS (the "high-water mark")
  that the kernel keeps for the process. It is not sampled either.

### M.2 What is measured: the platform's process tree

- **The tree:** the process that runs the app or use case, and every descendant it starts. For
  browser rungs, that means the Playwright driver (Node) and every browser process (main, GPU,
  renderer, utility).
- **Not in the tree:** the load-generating harness and the fixture fleet. Each is a separate
  process outside the tree, and each is reported separately.
- **Why a separate process:** the platform under test runs as a **child process** of the
  harness, so the harness is never counted:
  - queued path: uvicorn serving `create_app(container=BenchmarkContainer)`, with **no `--reload`
    and one worker** (`--reload` adds a supervisor process);
  - synchronous path: a child process that calls `AnalyseRun`.

### M.3 When a tree peak RSS can be defended

A process-tree peak RSS is defensible **only when the tree is one process for the whole run**. The
tree's peak RSS is then exactly that process's OS-tracked peak.

**When the tree has two or more processes, no exact figure exists:**
- Summing working sets counts a shared page once for every process that maps it.
- A sampled sum can miss a peak that falls between samples.
- Adding up per-process peaks combines maxima that may never have happened at the same moment.
- Commit (private bytes) is a different quantity from residence.

None of these is a tree RSS, so none is used as one. **The tree's peak RSS is then reported as
NOT MEASURED.**

**How "one process" is established, with no sampling:**
- **Windows:** the platform runs inside a Job Object (`CreateJobObjectW`,
  `AssignProcessToJobObject`, breakaway disallowed), so every descendant is added to the job by
  the OS. At the end of the run, `JOBOBJECT_BASIC_ACCOUNTING_INFORMATION.TotalProcesses` gives the
  number of processes **ever** in the job, short-lived ones included. `TotalProcesses == 1` means
  the tree was one process throughout.
- **Linux (designed, not verifiable on this host):**
  - the platform runs in its own cgroup v2;
  - the count of processes ever in the group needs a kernel-maintained counter. If none is
    available on the host, the Linux tree is **NOT MEASURED**, rather than inferred from samples;
  - it stays **unverified** until it runs on a Linux host (CI has never run; issue 12).

**Reading the peak:**
- **Windows:** `GetProcessMemoryInfo` → `PROCESS_MEMORY_COUNTERS_EX.PeakWorkingSetSize`, read
  through the harness's own handle to the process.
- **Linux:** `/proc/<pid>/status` → `VmHWM`.
- **Timing of the read, to be verified in P1:** whether the counter can still be read after the
  process exits while the handle is open. If it cannot, the harness reads it after the workload
  completes and before it asks the process to exit. The report then states that shutdown is
  excluded.

### M.4 What is reported

| Figure | Exact or sampled | Use |
|---|---|---|
| `TotalProcesses` of the job (Linux: the equivalent, if available) | Exact | Decides whether a tree RSS can be stated |
| **Peak RSS of the process tree**: the single process's `PeakWorkingSetSize` (Linux `VmHWM`), when `TotalProcesses == 1` | Exact | **The only figure compared with the §8 500 MB target**. Otherwise: **NOT MEASURED** |
| Per-process `PeakWorkingSetSize`, one row per process | Exact per process | Informative; **never summed** into a tree figure |
| `PeakJobMemoryUsed`, the peak committed private memory of the job | Exact, but a **commit** measure, not RSS | Informative, labelled "commit, not RSS"; never compared with the RSS target |
| Process count and summed working set over time, every **100 ms** (A8) | Sampled | A timeline only, labelled "sampled observation: not a peak and not a bound"; never compared with any target |

**Rules:**
- No figure is relabelled as another.
- A parent-process-only figure is never presented as the tree.
- When `TotalProcesses > 1`, the tree peak RSS reads "NOT MEASURED (N processes; no exact tree
  RSS on this OS)".

### M.5 Limitations (stated in every report)

- On Windows, "RSS" means the working set (M.1).
- A multi-process tree has no defensible peak RSS by this method, so browser rungs never get one
  (M.3).
- Linux is designed but unverified.
- Whether `PeakWorkingSetSize` can be read after exit is unverified until P1.
- The 100 ms samples can miss short-lived processes and short peaks. That is why they decide
  nothing.
- Antivirus, the OS file cache and the page-file state affect the figures, so the report records
  the conditions.
- **"500 MB" in bytes:** the specification does not say whether it means 500 × 10⁶ or
  500 × 2²⁰ bytes. The comparison uses the stricter figure, **500,000,000 bytes**, and the report
  gives the raw byte count, so either reading can be checked.

### M.6 The 500 MB target (§8): "peak RSS under 500 MB **without browsers**"

- **Where it applies:** only to the HTTP-adapter performance run (B4), over the platform's
  process tree. It does not apply to browser runs.
- **Pass:** `TotalProcesses == 1` and `PeakWorkingSetSize` < 500,000,000 bytes, in **each** of
  the 3 runs.
- **NOT MET:** a run with `TotalProcesses == 1` reaches 500,000,000 bytes or more.
- **NOT MEASURED:** in any run, `TotalProcesses > 1`, or the peak cannot be read. No other metric
  is substituted.
- **NOT MET or NOT MEASURED:** the Stage 10 gate is **not passed** on this criterion until the user
  decides what follows. The options are to accept it as a limitation, or to approve separate work
  (A12).

---

## B1. Adapter benchmark (S10-1, §11.1; R-10)

| Item | Plan |
|---|---|
| Objective | Per adapter (HTTP, curl_cffi, Playwright, Camoufox), measure the §11.1 metrics, and give actual evidence of browser-adapter **cost and value**, as R-10 requires (see "R-10" below). |
| Environment | Fixture, under §N isolation. Optional live sample (A1b). **Camoufox: fixture only, never live.** On this host it does not launch (`spawn UNKNOWN`, issue 19); its row reports that error unless another host is approved (A5). |
| Dataset (A6, approved 2026-12-07) | **The 13 existing fixture scenarios** of `tests/fixtures/server.py`: valid, `redirect_once`, 404, 403, 429, 5xx, challenge, soft-404, `wrong_type`, `no_content_type`, oversize, gzipped, slow. **Value scenarios**, where a different client could legitimately succeed (§7.3.5: "a protocol or TLS-stack incompatibility, or a JS-only response that is not a challenge"): **none exist today** (VERIFIED by reading `server.py`). They are built as test-only fixtures in `benchmarks/` where a genuine local fixture is possible, without changing `tests/fixtures/server.py` (O2). Where none can be built, the report says "value not measured on fixtures". **Repetitions:** HTTP and curl_cffi, 20 passes (about 260 samples each); Playwright, 10 passes (about 130 samples); Camoufox the same as Playwright if it launches, otherwise its exact launch error. **Warm-up:** one pass, discarded. |
| Method | Each adapter fetches the dataset in a fresh platform process, with memory per §M. Cold start: process start to the first completed fetch, with no warm-up, **5 fresh processes per adapter**, reporting the median and the maximum. Install footprint: on-disk size of each optional extra's packages plus browser binaries, and the installation steps from `docs/WINDOWS.md`. |
| Metrics (§11.1) | Success rate; valid-response rate; **latency: median (p50) and p95 are the primary statistics**; **p99 is reported only as exploratory and low-confidence**, with the sample count beside it (P0 correction 1: about 130–260 samples leave very few observations above p99, so it is not presented as reliable); CPU time (whole tree: job-object accounting on Windows, cgroup `cpu.stat` on Linux); peak RSS per §M (HTTP and curl_cffi: the tree's peak RSS if `TotalProcesses == 1`; browser rungs: the tree's peak RSS is **NOT MEASURED** (§M.3), and per-process peaks are listed but never summed); cold-start time; install footprint; installation steps |
| Expected result | Not predicted. The specification says not to assume browsers are better. |
| Acceptance | The report exists, from a real run, with raw numbers. It contains a plain statement on whether browser adapters justify their cost, derived from the measured cost and value figures. **Numeric thresholds: none (A9, T4, approved 2026-12-07): latency, CPU, cold start and footprint are reported only.** |
| Evidence | `docs/reports/ADAPTER_BENCHMARK.md`, `docs/reports/evidence/adapter_*.jsonl` (moved from `data/`, which `.gitignore` ignores; P3, 2026-12-07), commands, host, commit. Live rows only if A1b was approved and run; otherwise "Not executed". |

### R-10 and §11.1

- **R-10** (AUDIT §8): "Camoufox never run against a real site; always presents a generated
  identity; canvas pixels vary per visit even in `stable` mode; launches only from a relocated
  build; much slower than Edge."
- **Its stated resolution:** "Honest reporting in LIMITATIONS.md; the adapter benchmark must not
  assume browsers are better."
- **The link to §11.1** is the sentence "State plainly whether browser adapters justify their
  cost, and do not assume they are better."

**What genuinely satisfies R-10:**
1. Measured **cost** for each browser rung against the HTTP baseline, on the same dataset and
   host: latency, CPU time and peak memory of the whole tree, cold start, install footprint.
2. Measured **value**: the success and valid-response rates on the value scenarios above, beside
   the HTTP baseline, so any benefit is shown and not assumed.
3. The plain statement, which follows from 1 and 2 and cites the figures.
4. For Camoufox: either measured figures from an approved host (A5), or the exact launch error.
   "Never run against a real site" stays true by the standing restriction, and stays in
   `docs/LIMITATIONS.md` §2.3.

**What does not satisfy it:** a test that merely mentions "R-10" so that
`tests/unit/test_capability_matrix.py` stops listing it in `NOT_YET`.
- **Recommendation:** R-10 leaves `NOT_YET` only if a test is written that guards a real property
  of the benchmark. Example: the report generator's verdict comes from the measured comparison,
  and it refuses to state that a browser is justified without cost and value data for that
  browser and for the HTTP baseline.
- Otherwise R-10 stays in `NOT_YET`, with its reason updated to point at the report.
- Either change edits a test file, so it is called out in phase P5 and needs approval.

## B2. Cloudflare and provider diagnostics validation (S10-2, §11.2)

| Item | Plan |
|---|---|
| Objective | Detection and classification accuracy as a confusion matrix, fixture-based. Live observations kept separate. |
| Environment | Offline: the domain classifier over the corpus. Fixture: the same corpus served through the full ladder under §N isolation, which also proves the orchestrator stops after a challenge. Live: only A1b. |
| Dataset | A **labelled synthetic corpus**: each challenge class (managed, JS, Turnstile, interactive CAPTCHA, block page such as 1020, rate-limit page, none) and each provider signal set (Cloudflare, Akamai, Fastly, Imperva, CloudFront, Sucuri, other, none), plus negatives such as a bare 403. Built from documented markers. No real captured third-party page with identifiers. **Size (A6, approved 2026-12-07): about 85 samples**: 7 challenge classes × 5 variants (header only, body only, both, status variants); 8 provider signal sets × 5; 10 negatives. Labels are fixed and the manifest (SHA-256 per sample) written before the first run. |
| Method | The expected label is fixed before the run. Compare the classifier output with it, and compute a matrix per axis with confidence levels. |
| Metrics | Confusion matrix per axis; per-class precision and recall; count of provider `CONFIRMED` results (by design zero, ADR 0010); count of escalations after a challenge, refusal or rate limit |
| Acceptance | **Zero escalations** after `challenge_detected`, `access_denied` or `rate_limited` (spec §4, §7.3.6, "Never escalate"). Matrix generated from a run (§11.2). Zero provider `CONFIRMED` results (ADR 0010). **Accuracy: reported only, with every misclassification listed as a finding (A9, T5, approved 2026-12-07); no numeric threshold.** |
| Evidence | `docs/reports/CLOUDFLARE_VALIDATION.md`, the corpus manifest with SHA-256 per sample, the raw outputs; a live section only if A1b ran, otherwise "Not executed" |
| Caveats | A self-made corpus measures agreement with our own signatures, not real-world accuracy. The provider **IP-range signal is absent** (issue 6), and the report says so. |

## B3. No-crawl validation (S10-3, §11.3)

| Item | Plan |
|---|---|
| Objective | Prove from the request logs that only permitted resources were requested. |
| Environment | Fixture (the existing `tests/nocrawl/` setup; §N applies when the benchmark fleet is used) |
| Dataset | The fixture server's bait: homepage, product, login, sitemap, internal links |
| Method | Run the no-crawl scenarios per adapter and for the orchestrator; collect the `FixtureServer` request records; summarise by adapter and path |
| Metrics | Requests by path and adapter; bait hits; sitemap hits; browser subresource requests |
| Acceptance | From §4 and §10, the specification's own criterion: only `/robots.txt` and permitted redirect targets; **0** bait hits; **0** sitemap hits; **0** browser subresource requests. Camoufox rows say "skipped: does not launch", never "passed". |
| Evidence | `docs/reports/NO_CRAWL_VALIDATION.md`, the raw request log |

## B4. Performance, memory and concurrency (S10-4, §11.4, §8)

| Item | Plan |
|---|---|
| Objective | Throughput, memory and concurrency against the §8 targets |
| Environment | A fixture fleet of **1,000 distinct hosts**: one loopback address per origin (127.0.x.y), all served by one asyncio process, under §N isolation. The reason is that the rate limiter is keyed by host name (see the matrix, S10-4). On 2026-12-07 a scratch socket test showed that Windows accepts connections on 127.0.0.2, 127.0.3.200 and 127.0.250.250 with no setup. The full guard and limiter behaviour is checked at runtime in phase P1. |
| Dataset (A6, approved 2026-12-07) | 1,000 origins. **Mix A (decides §8):** 100% valid robots.txt files, sizes from a fixed seeded distribution: 60% under 2 KB, 30% 2–32 KB, 10% 32–256 KB. **Mix B (reported only, never against §8):** 85% valid, 5% 404, 5% 403, 3% 5xx, 2% slow. These proportions are a methodology choice, not a measurement, and the report says so. |
| Method | (a) **Queued path (decides §8, T1):** a uvicorn child process (no `--reload`, one worker) serving `create_app(container=BenchmarkContainer)`; create a run through the API, and time from Start until the run closes. (b) **Synchronous path (reported only):** a child process running `AnalyseRun` through `BenchmarkContainer` (sequential today, issue 27). Memory per §M. **3 runs per path and mix.** Browsers off. Default politeness unchanged (1 request per second per host, `global_concurrency` 8, `config.py` lines 52 and 64). |
| Metrics | Wall time for 1,000 origins; origins per second; the §M figures for the platform tree; jobs in flight over time; per-host request spacing |
| Acceptance (A9, approved 2026-12-07) | **Time (T1):** the queued path, Mix A, under 5 minutes in **each** of the 3 runs. **Memory (T2):** per §M.6. Peak RSS of the process tree under 500,000,000 bytes in each run, defensible only when `TotalProcesses == 1`; otherwise **NOT MEASURED**, and no other metric is substituted. **A miss or NOT MEASURED (T3):** reported as such; the Stage 10 gate is not passed on that criterion until the user decides. |
| Concurrency checks (T6, hard pass or fail) | Peak jobs ≤ `global_concurrency`; at most one in-flight request per host; no job handed to two workers. These are invariants of the existing design, not new performance numbers. |
| Exports (T7) | Time and memory of each export format for the 1,000-origin run. **Reported only; no threshold.** |
| Issue 32 | **Deferred** (A6): real files would need an approved source and a download. Not in Stage 10. |
| Caveat | Fixture latency is near zero, so throughput is an upper bound for real networks, and the report says so |
| Evidence | `docs/reports/PERFORMANCE.md`, timings, memory samples, host, configuration (including the §N manifest size) |

## B5. Security summary (S10-5, §11.5)

| Item | Plan |
|---|---|
| Objective | One report of SSRF results, pip-audit, bandit, upload tests and accepted risks |
| Environment | Offline and fixture for SSRF, upload and bandit. pip-audit queries an online database (A10). |
| Dataset | `test_ssrf_guard.py`, `test_network_level_scope.py`, the upload tests, `test_api_security.py`, `test_logging_redaction.py`, and the §N isolation tests |
| Method | JUnit XML output per suite, then a summary; `pip-audit --strict` over the exported lockfile, as CI does; bandit as CI does |
| Acceptance | §8: pip-audit and bandit **clean, or exceptions documented**. §7.3.1: every listed class blocked, rechecked at every redirect hop. If A10 is not approved, pip-audit is reported as **not run**, and the §8 pip-audit condition as **unmet**. |
| Evidence | `docs/reports/SECURITY_SUMMARY.md`, JUnit XML, pip-audit JSON, bandit output, date |

## B6. Regression and platform validation (§14)

Run once at the end of Stage 10 and recorded, as §14 requires ("Full test suite, no-crawl suite,
type checks, lint, import contracts and security checks pass"):
- the full suite with the existing coverage gates (85% overall and 95% for `domain/robots`,
  already enforced; no new thresholds);
- the no-crawl suite;
- the browser E2E;
- mypy, ruff, format and import contracts;
- the OpenAPI and report-schema checks;
- bandit;
- an Alembic upgrade on an empty database, plus the migration tests.

## B7. Archive retrieval (issue 29)

The specification puts archives in Stage 7, with "never live in CI". The offline evidence is the
replayed cassettes. A live archive run happens only with approval (A2), and is reported as "Not
executed" otherwise.

---

## Decisions (P0, approved by the user on 2026-12-07 with corrections)

The full register is in `STAGE_10_READINESS_REPORT.md` §13. As it affects this plan:

| Id | Decision |
|---|---|
| A6 | Approved: the datasets and repetitions in B1, B2 and B4. Median and p95 are the primary latency statistics; p99 is exploratory and low-confidence (correction 1). Issue 32 deferred. |
| A8 | Approved, as rewritten in §M after correction 2: stdlib and OS interfaces only; a Job Object over the platform tree; sampling every 100 ms for the timeline only |
| A9 | Approved as T1–T9 (readiness report §13). The 500 MB target is judged only on a defensible tree peak RSS (§M.6), otherwise NOT MEASURED, with no substitute metric (correction 2). A miss or NOT MEASURED leaves the gate unpassed on that criterion until the user decides. |
| A10 | Approved: one online `pip-audit` run (B5) |
| A1a / A1b / A1c | **Not given.** Deferred until after P6; each needs its own approval. Live sections read "Not executed". |
| A5 | **Not given.** The Camoufox row reports its launch error. |
| A12 | Standing rule: any production change found necessary is stopped, recorded and proposed separately |
