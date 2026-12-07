# Stage 10 execution plan

- **Status:** planning document. Written 2026-12-07 and corrected the same day after the user's
  review. **Stage 10 conditionally approved by the user on 2026-12-07 (test and tooling only).
  P0 decisions approved the same day with four corrections** (readiness report §13).
  **P1 has not started**; it waits for the user's review of the revised P0 register.
- **Authority:** the mission specification, §9 row 10 and §11.
- **Related plans:**
  - Requirements: `STAGE_10_REQUIREMENT_MATRIX.md`.
  - Methods: `STAGE_10_BENCHMARK_PLAN.md`; its sections §N (network isolation) and §M (memory)
    apply to every phase that runs the benchmark.
  - Approvals: `STAGE_10_READINESS_REPORT.md` §7.
  - Issue 6: `ISSUE_6_PROVIDER_RANGE_DESIGN.md`, outside Stage 10.

**Ground rules for every phase.**
- Test-only and tooling work is kept apart from production changes. A production change found
  necessary is stopped, reported and proposed separately: its own ADR where it is non-trivial,
  its own approval (A12), its own commit.
- One concern per commit, only with approval.
- Retrieval stays robots.txt only: no circumvention, and no live traffic without A1b.
- The benchmark reaches only its fixture fleet (§N). `allow_private_addresses` is never turned on
  for it.
- Rollback is a revert commit, never a history rewrite.

## Order and parallelism

```
P0 decisions ─┬─> P1 benchmark foundation ─┬─> P5 adapter benchmark ─┐
              │                            ├─> P6 performance ───────┤
              │                            └─> P7a live infra ─> P7b live run* ─> P7c live report*
              ├─> P2 no-crawl report ──────────────────────────────────┤
              ├─> P3 security summary (offline part) ──────────────────┼─> P8 gate
              └─> P4 Cloudflare validation (fixture) ──────────────────┘
* only if A1b is approved. Otherwise P7c records "Not executed".
```

- **Can run independently** after P0: P2, P3, P4.
- **Must be sequential:** P1 before P5, P6 and P7a; every phase before P8.

---

## P0. Decisions and approvals (no code)

| | |
|---|---|
| Objective | Settle what the specification leaves open, before any code |
| References | §8, §10, §11, §12 |
| Scope | The readiness report §7 register: A1a–A1c, A5, A6, A8, A9, A10, A11, A12 |
| Dependencies | None |
| Files | None now. When work starts: PROGRESS, and an ADR for the benchmark method (memory method, isolation guard). The ADR takes the next free number when written; issue 6 takes its own later. |
| Gate | Every register item answered or explicitly deferred |
| Risks | Thresholds chosen after seeing results would be biased; choose them first |
| Approvals | All of the register |
| **Outcome (2026-12-07)** | **Answered.** The register is in the readiness report §13. The user corrected four items: (1) latency statistics are median and p95, with p99 exploratory; (2) the 500 MB target is judged only on a defensible process-tree peak RSS, otherwise NOT MEASURED; (3) A11 is option (c), all ten §12 commands in both files; (4) Gates 6–8 stay formally unresolved, and that does not block fixture-only Stage 10 work. |

## P1. Benchmark foundation (test and tooling only)

**Status (2026-12-07): implemented and accepted by the user with the documented limitations;
commit awaiting approval.** Results are in
`docs/PROGRESS.md` ("Stage 10 P1"). P2 not started.

| | |
|---|---|
| Objective | A real harness, an isolated fixture fleet, and memory measurement |
| References | §11.1 ("`benchmarks/`, using a real harness"); §12 (all ten commands, A11 option (c)); benchmark plan §N, §M |
| Scope | `benchmarks/` package; fleet and manifest; `FixtureOnlyGuard` and `BenchmarkContainer` (§N); timing, CPU and memory helpers (§M: a Windows Job Object through `ctypes`, with `TotalProcesses` and `PeakWorkingSetSize`; Linux designed, unverified); result writer; **the ten §12 commands in both `tasks.ps1` and a new `Makefile`** (A11 option (c); see "The §12 commands" below) |
| Reuse | `tests/fixtures/server.py` (scenarios, request log); `create_app(container=…)`; `Container.ssrf_guard()`; `scripts/smoke_check.py` (pattern) |
| Dependencies | P0 (A6, A8, A11) |
| Files | **New:** `benchmarks/__init__.py`, `fleet.py`, `isolation.py`, `memory.py`, `timing.py`, `results.py`, `smoke.py`, `__main__.py`; `tests/benchmarks/__init__.py`, `test_isolation.py`, `test_memory.py`, `test_timing_results.py`, `test_smoke.py`, `test_task_parity.py`; `Makefile`; `docs/adr/0026-benchmark-harness-isolation-and-memory.md`. **Changed:** `benchmarks/README.md`; `tasks.ps1` (the §12 names; its header comment, which says there is no `Makefile`); `.github/workflows/ci.yml` and `tasks.ps1` (mypy paths gain `benchmarks`, O3); `pyproject.toml` (tool paths only, such as pytest `pythonpath`, and only if the import needs it, O3); `CLAUDE.md` (Commands, O6); `docs/LIMITATIONS.md` §2.29 (O6); `docs/PROGRESS.md`. **No new dependency. No file under `src/`, `migrations/` or `uv.lock`. No existing test or fixture changed.** |
| Tasks | 1. **Isolation first:** the fleet on distinct loopback addresses, the manifest, `FixtureOnlyGuard`, `BenchmarkContainer`, and the §N tests. A scratch socket test already showed Windows accepts 127.0.0.2, 127.0.3.200 and 127.0.250.250. 2. Memory helpers and their tests (§M): a descendant started in the job is counted in `TotalProcesses`, even after its parent exits; a one-process tree reports its `PeakWorkingSetSize`; a two-process tree reports the tree peak RSS as **NOT MEASURED**; **establish whether `PeakWorkingSetSize` is readable after exit through an open handle** (§M.3). 3. Timing and CPU helpers; median and p95, with p99 flagged exploratory. 4. Result writer. 5. The ten §12 commands in both files. 6. ADR 0026. |
| Tests | The §N isolation table; the memory helper tests above; percentile and writer unit tests; a 10-host smoke benchmark; `test_task_parity.py` (static: all ten §12 names in both files, and each pair runs the same underlying command where the platforms allow). Existing `test_ssrf_guard.py` and `tests/nocrawl/` unmodified and passing. |
| Deliverable | A harness that runs a 10-origin smoke benchmark, reaching only manifest pairs |
| Gate | All of the above pass; full suite and no-crawl suite still pass; coverage gates hold; `lint-imports` 4 kept |
| Risks | If any code path builds its own plain guard, the override is not enough. **Stop**, and propose making it injectable as a production change (A12). Never fall back to `allow_private_addresses`. |
| Rollback | Revert the P1 commit; nothing under `src/` changed |
| Approvals | The plan; A6, A8, A11 (option (c)); O3, O4, O5, O6. All given 2026-12-07 (readiness report §13). |

### The §12 commands (A11: option (c), approved 2026-12-07)

- **§12, quoted:** "Provide a `Makefile` **and** a `tasks.ps1` (PowerShell) exposing the same
  commands: `setup`, `lint`, `typecheck`, `test`, `test-nocrawl`, `e2e`, `bench`, `run`,
  `migrate`, `package`."
- **Requirement in full:** both files, with all ten commands. §12 is the CI/CD section. §9 assigns
  it to no stage by name; the nearest gate is Stage 4 ("CI file valid").
- **Today** (VERIFIED by reading `tasks.ps1`; there is no `Makefile`):

  | Command named in §12 | In `tasks.ps1` |
  |---|---|
  | `lint`, `test`, `migrate` | present |
  | `setup`, `typecheck`, `test-nocrawl`, `e2e` | present only as `install`, `types`, `nocrawl`, `browser` |
  | `bench`, `run`, `package` | absent (`serve` exists, not `run`) |

- **Decision (A11, option (c)):** all ten §12 names in **both** `tasks.ps1` and a new `Makefile`,
  with equivalent behaviour where possible. The existing `tasks.ps1` names stay as they are, so no
  existing workflow breaks.

  | §12 name | Behaviour (both files) | Existing `tasks.ps1` name kept |
  |---|---|---|
  | `setup` | `uv sync --all-extras` | `install` |
  | `lint` | `ruff check` | (same) |
  | `typecheck` | `mypy --strict src scripts tests migrations benchmarks` | `types` |
  | `test` | `pytest` (live, browser and camoufox deselected) | (same) |
  | `test-nocrawl` | `pytest -m nocrawl` | `nocrawl` |
  | `e2e` | `pytest tests/e2e` with a marker expression that selects its browser tests. The exact expression is confirmed in P1 with `--collect-only`, because `tests/conftest.py` deselects `browser` unless `-m` names it. | `browser` (differs: it also runs the no-crawl browser tests) |
  | `bench` | `python -m benchmarks`, the harness | (new) |
  | `run` | uvicorn serving `create_app`, bound to 127.0.0.1 | `serve` (differs: `serve` adds `--reload`) |
  | `migrate` | `alembic upgrade head` | (same) |
  | `package` | `uv build` (wheel and sdist into `dist/` of this tree) | (new) |

- **Limits of "equivalent where possible":**
  - **`package`:** builds the Python package only. The Docker image named in §12's build job, and
    the final ZIP (§13 item 16, Stage 11), stay open in LIMITATIONS §2.29. Building needs the
    `hatchling` backend; P1 runs it with uv's offline mode, so it fails rather than reaching the
    network if the backend is not cached. If it fails for that reason, it is reported unverified.
  - **`Makefile` recipes:** they assume a POSIX shell and `uv` on the path.
- **Verification limit:** `make` is not installed on this Windows host (`command -v make`: not
  found). The `Makefile` is checked here only by reading it and by `test_task_parity.py`.
  **Running it is reported as UNVERIFIED** until a host with `make` runs it. The `tasks.ps1` side is
  run here.

## P2. No-crawl validation report (test only)

**Status (2026-12-07): committed as `77c56c1`.** Report: `docs/reports/NO_CRAWL_VALIDATION.md`.

| | |
|---|---|
| Objective | The §11.3 report from request logs |
| References | §11.3, §4, §10 |
| Scope | Collect the `FixtureServer` request logs over the no-crawl scenarios per adapter and for the orchestrator; summarise |
| Dependencies | P0 only |
| Files | A test-only session hook that writes the request log; a summariser; `docs/reports/NO_CRAWL_VALIDATION.md` |
| Tests | Summariser unit test; `-m nocrawl` and `-m "nocrawl and browser"` |
| Gate | 0 bait, sitemap and subresource hits; skipped Camoufox rows shown as skipped |
| Rollback | Revert |
| Approvals | The plan |

## P3. Security summary (offline part test only; pip-audit online)

**Status (2026-12-07): implemented and committed under the user's continuous authorisation of
P3–P6 and P8.** Report: `docs/reports/SECURITY_SUMMARY.md`; pip-audit (A10, one online run): clean.

| | |
|---|---|
| Objective | The §11.5 report |
| References | §11.5, §8 "Security", §7.3.1 |
| Scope | SSRF, upload, API security, log redaction and §N isolation results; bandit; pip-audit (A10); accepted risks from LIMITATIONS |
| Dependencies | P0 (A10); the §N tests from P1 if they are included |
| Tasks | Run with JUnit output; bandit; pip-audit if A10 is approved; map each §7.3.1 class to its passing test. A class without a test is reported as a gap, not fixed silently. |
| Gate | §8: bandit and pip-audit clean, or exceptions documented. Without A10, pip-audit is "not run" and that §8 condition is "unmet". |
| Risks | A vulnerable dependency found is a production change, proposed separately (A12) |
| Rollback | Revert |
| Approvals | A10 |

## P4. Cloudflare and provider validation (fixture; test only)

**Status (2026-12-07): implemented and committed under the user's continuous authorisation of
P3–P6 and P8.** Report: `docs/reports/CLOUDFLARE_VALIDATION.md`; 8/8 hard checks pass; 14
misclassifications listed as findings, none fixed; live section NOT EXECUTED.

| | |
|---|---|
| Objective | The §11.2 confusion matrix |
| References | §11.2, §7.4, §7.3.6 |
| Scope | Synthetic labelled corpus; harness over the classifier and over the full ladder; matrix; zero-escalation check |
| Dependencies | P0 (A6 corpus of about 85 samples; A9 T5: accuracy reported only); P1 only for the full-ladder part |
| Files | `benchmarks/corpus/diagnostics/*` with a manifest; harness; `docs/reports/CLOUDFLARE_VALIDATION.md` |
| Gate | Matrix from a run; zero escalations after a challenge, refusal or rate limit; zero provider `CONFIRMED`; accuracy reported only, misclassifications listed as findings (A9 T5); live section "Not executed" unless P7b ran |
| Risks | A misclassification found here is a finding. Fixing it is a production change (A12), with a regression test first (§10). |
| Rollback | Revert |
| Approvals | A6, A9 |

## P5. Adapter benchmark (fixture; test and tooling only)

**Status (2026-12-07): implemented and committed under the continuous authorisation.** Report:
`docs/reports/ADAPTER_BENCHMARK.md`. Playwright: not justified on this evidence (value not
measured on fixtures); Camoufox: launch error `spawn UNKNOWN`. R-10 stays `NOT_YET` (the ledger
change needs approval). Finding: issue 42 (curl_cffi gzip `oversize`), proposed, not fixed.

| | |
|---|---|
| Objective | The §11.1 report, and the evidence R-10 calls for (benchmark plan B1, "R-10 and §11.1") |
| References | §11.1; §7.3.5 (the value scenarios); AUDIT R-10 |
| Scope | All four adapters over the fixture dataset, including the value scenarios; whole-tree memory and CPU (§M); cold start; footprint; the plain statement on browser cost and value |
| Dependencies | P1 |
| Files | `benchmarks/adapters.py`; `docs/reports/ADAPTER_BENCHMARK.md`. Possibly `tests/unit/test_capability_matrix.py`, but only as B1 describes: R-10 leaves `NOT_YET` only through a test that guards a real property of the benchmark (the verdict is derived from measured cost and value). It never leaves through a bare reference. Otherwise its `NOT_YET` reason is updated to cite the report. Either is a test-file change needing approval. |
| Gate | Report from a real run with raw numbers; latency as median and p95, with p99 labelled exploratory and low-confidence and its sample count shown; the tree peak RSS only where `TotalProcesses == 1`, so browser rows read NOT MEASURED (§M.3); the statement cites the measured figures; the Camoufox row has the exact launch error (A5 not given) |
| Risks | Browser figures vary with disk cache and antivirus; conditions recorded |
| Rollback | Revert |
| Approvals | The plan; A5 if wanted; the R-10 ledger change |

## P6. Performance report (fixture; test and tooling only)

**Status (2026-12-07): implemented and committed under the continuous authorisation.** Report:
`docs/reports/PERFORMANCE.md`. T1 NOT MET (307.7 s in one of three queued Mix A runs); T2 NOT MET
(the synchronous path peaks at 686,940,160 to 762,621,952 bytes; the queued path is under
target); T6 pass. Per T3 the gate is not passed on T1 and T2 until the user decides. Not fixed
here (A12): issue 43 proposes the production work.

| | |
|---|---|
| Objective | §11.4 against the §8 targets |
| References | §11.4; §8 "Performance" |
| Scope | 1,000 distinct-host origins under §N; the queued path through `create_app(container=…)`; the synchronous path through `AnalyseRun` in-process; memory per §M; concurrency and politeness checks; export timing |
| Dependencies | P1 |
| Files | `benchmarks/performance.py`; `docs/reports/PERFORMANCE.md` |
| Gate | Per A9: T1, the queued path with Mix A under 5 minutes in each of 3 runs; T2, the tree peak RSS under 500,000,000 bytes in each run, only when `TotalProcesses == 1` (benchmark plan §M.6), otherwise **NOT MEASURED** with no substitute metric; T6, the concurrency invariants hard pass or fail. T3: a miss or NOT MEASURED leaves the gate unpassed on that criterion until the user decides. |
| Risks | **A missed target is not fixed here.** The fix (for example concurrency on the synchronous path, or streaming exports) is production work, proposed separately (A12). Politeness is never relaxed to reach a number. |
| Rollback | Revert |
| Approvals | A6, A9 |

## P7. Live validation: three separately approved steps

None of P7 is authorised by approving the rest of this plan.

| Step | What it is | Approval | Without approval |
|---|---|---|---|
| **P7a: implement the opt-in live infrastructure** | `tests/live/test_live_smoke.py`, which reads its site list from a file that does not exist by default; with no list it skips, giving the reason. A static test checks that `.github/workflows/ci.yml` never selects the `live` marker, and that the default `pytest` run deselects it (`tests/conftest.py`). Running P7a's own tests makes **no live request**. | **A1a**: code only, no requests | Not built; reports say "no live infrastructure" |
| **P7b: execute live tests** | One run against an approved site list: HTTP, curl_cffi and Playwright only, **never Camoufox**. Root `/robots.txt` only; stop on challenge, refusal and rate limit; default politeness. The request log is recorded. Optional archive run for issue 29 (A2). | **A1b, for each run**, naming the list, the adapters and the date | Not executed |
| **P7c: produce live observations** | Live sections of the §11.1 and §11.2 reports, from P7b's output only, labelled live and dated (§10), separated from fixture results | **A1c**: what is published | Each report's live section reads "**Not executed**: no live validation was approved" |

- **Marker rule (unchanged):** `live` stays deselected by default and is never run in CI.
- **Fixture results are never described as live.**
- Rollback: delete the live results; revert the files.

## P8. Stage 10 gate

**Status (2026-12-07): review written and committed; the gate is BLOCKED, not passed.**
`docs/reports/STAGE_10_GATE_REVIEW.md`: the five §11 reports exist and pass their checks; T1 and
T2 NOT MET (user decision, T3); the full suite has one failing ledger test (issue 44, approval
O10); P7a–P7c NOT EXECUTED. **Update 2026-12-08:** issue 44 resolved in `b296b77` (approved);
the full suite passes (3,526 passed, 0 failed, 3 skipped; coverage 94.39%, `domain/robots`
98%), so criterion 7 is MET. The gate stays **BLOCKED, not passed**, on T1 and T2 alone.

| | |
|---|---|
| Objective | The §9 row 10 gate and the §14 conditions that concern Stage 10 |
| Scope | The five §11 reports present; the full validation re-run (benchmark plan B6); PROGRESS and LIMITATIONS updated (§2.8 leaves only with the command that proves it) |
| Dependencies | P2–P6; P7 as approved (otherwise recorded as not executed) |
| Gate | Every item in the readiness report §9, each traceable to its specification line |
| Approvals | The user reviews the gate report before Stage 11 |

---

## Not in this plan

These are left out because the specification does not put them in Stage 10 (see the matrix, §4).
Each needs its own decision.
- Issue 6 (separate ADR and approvals).
- The `trace` command.
- Docker and wheel builds.
- CI on a remote.
- Postgres in CI.
- `vulture`.
- API projection gaps.
- Bot catalogue verification.
- Content-Signal `use`.
- Queued-run options.
- A multi-process limiter.
- `SETUP.md`, `COMMANDS.md` and the final ZIP (Stage 11).
