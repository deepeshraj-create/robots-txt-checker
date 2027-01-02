# PROGRESS

**Read this file first when starting or resuming work on this project.** It is the
source of truth for where the rebuild stands.

- **Project:** Robots.txt Intelligence Platform + Cloudflare Master Agent (rebuild)
- **Path placeholders:** `<workspace>` is the development host's project folder; `<backup-root>` and
  `<archive-root>` are the backup and archive folders outside it. These were redacted for release on 2026-12-11.
- **New source tree:** `<workspace>\robots-intelligence-platform`
- **Legacy tree (read-only reference, never edit):** `<workspace>\cloudflare-master-agent`
  and `<workspace>\robots_checker_web`
- **Current stage:** **Stage 9 ACCEPTED by the user on 2026-12-07**, with the limitations and
  outstanding issues in the "Stage 9 closing review" section. Issue 6 stays open. **Stage 10:
  P0 register approved; P1 accepted and committed as `6952380`. P2–P6 and P8 authorised
  2026-12-07, one phase at a time; P7a–P7c NOT authorised. P2 committed as `77c56c1`. On
  2026-12-07 the user authorised P3, P4, P5, P6 and P8 as one continuous execution, one commit per
  phase. P3 committed as `a306a1e`; P4 committed as `b9ba1c6`; P5 committed as `6e39b46`; P6 committed as `ed369b1`; P8 gate review committed (see
  "Stage 10 P8"): at P8 **the Stage 10 gate was BLOCKED, not passed** (T1 and T2 NOT MET). Issue 44
  resolved 2026-12-08 in `b296b77`; the full suite passes. Fix 1 (bulk projection insert)
  committed 2026-12-08 as `c70bee2`: T1 MET. Fix 2 (a run streams each origin and keeps a
  summary, ADR 0027) committed 2026-12-08 as `e4c57b9`: T2 MET in the re-run benchmark.
  **Stage 10 closure (2026-12-08):** Gates 6–8 accepted by the user with their limitations
  recorded; P7a–P7c accepted as "Not executed"; performance and security addenda written; every
  Stage 10 criterion is met on HEAD (see "Stage 10 closure"). **Stage 10 acceptance itself awaits
  the user's decision.** **Stage 11 started 2026-12-08 on the user's instruction:** the
  release-readiness audit is done, and issue 41 (sdist packaging) is resolved in `776026e`. No
  other Stage 11 task has started; see "Stage 11 — Issue 41". *(Earlier: Stage 11 not started.)*
  *(Earlier: Stage 10 not started and not authorised.)* *(Earlier text, kept:)* Stage 9 in progress under the user's
  full Stage 9 authorisation
  (2026-12-07: 9b–9e autonomously, five decisions recorded in ADR 0022; Stage 10 not authorised).
  **Stage 9b committed** as `e2ddcf3`; **Stage 9c** committed as `7b6b322`; **Stage 9d** committed as `a0457e9`; **Stage 9e** committed as `992ad5b`; **Gate 9: READY FOR STAGE 10 with accepted limitations** — see their sections. Stage 10 not started. **After Gate 9:** HTMX 2.0.11 is vendored (ADR 0025). After the user's review and approval it was committed on 2026-12-07 as `200de55`; the issue 40 test-only fix was committed separately as `3dc835a`. The Stage 9 closing review (2026-12-07) is recorded in its own section below; the user accepted Stage 9 the same day. Earlier: Stage 9a **committed** as `97e2e21` (2026-12-06), awaiting the user's review. **Before it,** Stage 8 **complete** — 8a–8d committed, **Gate 8 passed** (2026-12-05),
  awaiting review: per-rule analysis (shadowed, redundant, unreachable, conflicts), the 20-bot
  catalogue (all entries unverified) with per-bot policies under each bot's own profile, RFC 9309
  and Google example fixtures, reference-matcher and protego-differential properties, two RFC 9309
  encoding fixes (parser 1.1.0), extension directives, and an indexed rule analysis (5000 rules:
  24.35 s → 0.049 s). **The project is parked** after Stage 8 at the user's request.
- **Previous stage:** Stage 7 **complete** — 7a–7e committed, **Gate 7 passed** (2026-12-05),
  awaiting review: variants, discovery from evidence already held, Certificate Transparency plus
  the Common Crawl index, robots.txt history from the Wayback Machine and Common Crawl, per-bot
  diffs plus the policy timeline, and history wired into runs, the JSON report, the CLI and the
  API. Gate 6 is still awaiting review too.
- **Next step:** the user reviews Gates 6, 7 and 8. Stage 9 (application: API routes for the
  analysis, the analysis child tables, jobs, dashboard) starts **only** when the user asks.
  Passive DNS stays deferred (no key, no provider). *(Superseded 2026-12-06: the user authorised
  Stage 9a only, and it is committed as `97e2e21`. Next step now: the user reviews Stage 9a and
  Gates 6–8, and approves or declines Stage 9b.)*
- **Review in progress, paused 2026-12-05 (no code changed):** the user asked for a review of
  Gates 6, 7 and 8, a Camoufox launch investigation (exact error, root cause, version
  compatibility, system libraries, Linux CI feasibility for the 21 skipped browser tests) and an
  assessment of open issues 28–33, then to park again. **Done so far:** confirmed the Camoufox
  tests live in `tests/integration/test_camoufox_adapter.py` (a launch failure is turned into
  `pytest.skip` with `health.detail`, the launch error), the opt-in markers are in
  `tests/conftest.py`, and `pyproject.toml` pins `requires-python ==3.12.*`, `playwright>=1.47`,
  `camoufox[geoip]>=0.4`. **Interrupted, no result recorded:** `uv run pytest -m browser -q -rs`
  (to capture each skip reason) was stopped by the user mid-run; no pytest or Camoufox process was
  left running (checked). **Remaining:** re-run that command and record the exact launch error;
  check installed camoufox/playwright versions and the fetched browser build; diagnose; check
  `.github/workflows` for a Linux camoufox job; review the three gates and issues 28–33; write the
  review report. Skipped tests stay unexecuted, not passed. Stage 9 is not authorised.
- **Review completed 2026-12-06; issue 35 fixed in `11139ca`; final pre-Stage 9 verification
  done on `11139ca`** ([review](REVIEW_GATES_6_7_8.md) §7–§11; docs uncommitted, awaiting the
  user). Commands and results: `uv run pytest --cov --cov-fail-under=85 -q -rs` → 3047 passed,
  2 skipped, 94.36%; `coverage report --include="*/domain/robots/*" --fail-under=95` → 98%;
  `-m nocrawl` → 547 passed, 2 skipped; `-m browser` → 56 passed, 21 skipped (Camoufox
  `spawn UNKNOWN`); `-m camoufox` → 29 skipped (same); diagnostic real-path plugin (scratch,
  not a gate result) `-m camoufox` → 29 passed; mypy, ruff, format, contracts, OpenAPI clean;
  `alembic upgrade head` on a scratch DB → `a1887e87c5b6`. Camoufox root cause: MSIX
  `%LOCALAPPDATA%` redirection (environment, not code). Recommendation: **ready for Stage 9 with
  accepted limitations**, pending the user's review of Gates 6–8. Stage 9 is still not authorised.
- **Stage 9a committed 2026-12-06 as `97e2e21`** (21 files: code, tests, migration, ADR 0021;
  these three docs uncommitted), awaiting the user's review. Authorised for 9a only; **Stage 9b
  has not started** (plan only: [STAGE_9B_PLAN.md](STAGE_9B_PLAN.md)); Gates 6–8 still awaiting
  the user's review. Analysis projection tables (migration
  `65f9f365e9b2`, reversible), the job worker, the queued run, the circuit breaker fed on the
  queued path, `global_concurrency`/`browser_concurrency` used. Issue 28 investigated: mechanism
  found, no culprit in the current suite, regression guard added; kept open. See the Stage 9a
  section and [ADR 0021](adr/0021-analysis-projections-and-the-queued-run.md).

---

## Stage status

| Stage | Work | Status |
|---|---|---|
| 1 | Verified backup | ✅ complete — Gate 1 passed and reviewed |
| 2 | Audit the existing system | ✅ complete — Gate 2 passed |
| 3 | Architecture, ADRs, ports as code | ✅ complete — Gate 3 passed, awaiting review |
| 4 | Foundation (uv, config, DB, CI, fixture server, no-crawl harness) | ✅ complete — Gate 4 passed |
| 5a | Thin slice | ✅ complete — Gate 5a passed |
| 5b | Adapters | ✅ complete — Gate 5b passed |
| 6 | Master Agent | 6a–6e committed; Gate 6 passed; **accepted by the user 2026-12-08 with documented limitations**: provider IP-range lists NOT implemented (issue 6 OPEN); fixtures only (`docs/REVIEW_GATES_6_7_8.md` §13) |
| 7 | Discovery + history | 7a–7e committed; Gate 7 passed; **accepted by the user 2026-12-08 with documented limitations**: no live archive run (issue 29 DEFERRED); cassettes recorded once |
| 8 | Analysis engine | 8a–8d committed; Gate 8 passed; **accepted by the user 2026-12-08 with documented limitations**: Content-Signal `use` not parsed (issue 34 OPEN); bot catalogue unverified (issue 31 OPEN) |
| 9 | Application (API, jobs, dashboard, reports) | ✅ **accepted 2026-12-07** with documented limitations — 9a `97e2e21`; 9b `e2ddcf3` (authenticated API); 9c `7b6b322` (exports); 9d `a0457e9` (dashboard); 9e `992ad5b`; Gate 9 ready with accepted limitations; after Gate 9: issue 40 test fix `3dc835a`, HTMX 2.0.11 `200de55`; closing review done 2026-12-07 and accepted by the user |
| 10 | Validation (benchmarks, security, performance) | P0–P6 and P8 committed; Fix 1 `c70bee2`, Fix 2 `e4c57b9`; P7a–P7c "Not executed" (accepted); every gate criterion met on HEAD; **awaiting the user's formal acceptance** (see "Stage 10 closure") |
| 11 | Release | In progress: issues 41, 42, 46, 47 resolved (42/46/47 uncommitted); S11-2–S11-6 and S11-9 done; S11-7 (clean clone) and S11-8 (ZIP) blocked on commit approval and issue 48; see "Stage 11 — final end-to-end completion" and `docs/FINAL_VALIDATION_REPORT.md` |

---

## Handover state — 2026-12-05, mid Stage 6c (resolved)

The session that wrote the pure half of Stage 6c was stopped for handover before it could finish
or commit. `HANDOFF.md` and `docs/CONTINUATION_PROMPT.md` record that moment and are kept as
history. A new session resumed from them on 2026-12-05: it found `git status` exactly as
`HANDOFF.md` §2 lists it (HEAD `7194701`, the same twelve paths), finished the checklist in
`HANDOFF.md` §6, and committed the stage. See "Stage 6c" below.

---

## Completed tasks

### Stage 0 — planning (2026-12-04)

| Task | Verified by |
|---|---|
| Surveyed the legacy project read-only; established it is Node.js, not Python | `find`/`du` over the project root: 2 Express apps, 209 backup-eligible files, 160 MB total of which 93 MB `node_modules` |
| Confirmed toolchain | `node --version` → v22.19.0 · `python --version` → 3.13.7 · `uv --version` → 0.10.6 · `git --version` → 2.47.0.windows.2 |
| Confirmed the legacy tree is not a git repository | `git status` → `fatal: not a git repository` |
| Three blocking decisions resolved with the user | ADR 0001, ADR 0002, and the git decision below |

### Stage 1 — verified backup (2026-12-04)

| Task | Verified by |
|---|---|
| Wrote `scripts/backup_project.py` (stdlib only, `--source`/`--dest`/`--dry-run`/`--zip-name`/`--no-readonly`) | `python -c "import ast; ast.parse(...)"` → `syntax ok`; `--dry-run` → 209 files / 35.0 MiB included, 3 dirs + 2 files excluded |
| Produced the backup | `python robots-intelligence-platform/scripts/backup_project.py --source "<workspace>" --dest "<workspace>\backups"` → exit code **0** |
| ZIP integrity | `ZipFile.testzip()` → no CRC errors; 211 members, 0 duplicates |
| Checksum comparison | per-member SHA-256 of the ZIP vs `PRE_REBUILD_CHECKSUMS.sha256` → **0 mismatches**, 0 missing, 0 unexpected |
| Copy fidelity | 209 of 209 copied files **byte-identical** to the source; 0 redactions; 2 generated files (`*.env.example.sanitized`); 0 unexplained differences |
| Original project untouched | size + SHA-256 of every included source file compared before and after the run → no drift. `dist/cloudflare-master-agent-v3-with-crawler-BACKUP.zip` confirmed byte-identical in source and copy (sha `e49cbae9500d7397…`, 217 members, `testzip` PASS) |
| No secrets in the backup | both live `.env` files excluded; `grep` for `/.env$` in the copy and in the ZIP → empty; sanitised templates written with key names only |
| Independent verification (separate script, does not import `backup_project`) | `python -I <scratchpad>/verify_backup.py` → all checks pass; `Get-FileHash … -Algorithm SHA256` → `81CC9A6D…` matches the script's reported digest |
| Immutability | 211/211 files in the copied tree read-only; ZIP, checksum file and manifest all show PowerShell mode `-ar---` |

### Stage 2 — audit (2026-12-04)

| Task | Verified by |
|---|---|
| Fingerprinted the legacy tree before touching it | `fingerprint.py` → 211 files, size + SHA-256 each |
| Captured the behavioural baseline | `node --test --test-timeout=240000 "test/*.test.js"` in both apps → **cloudflare-master-agent 417/417 pass** (59 suites, 134.5 s, exit 0); **robots_checker_web 82/82 pass** (3 suites, 3.7 s, exit 0). 0 fail, 0 skipped. Log: `legacy_tests.log` |
| Confirmed the test run changed nothing | re-fingerprint → 0 files changed, 0 removed, 2 `__pycache__/*.pyc` **added** by my own command; removed those two directories; final re-fingerprint → **211 files, 0 differing paths, 0 changed content** |
| Module map of both apps | `docs/AUDIT.md` §3–§4 — 56 modules in `cloudflare-master-agent/src` (6,579 lines), 24 in `robots_checker_web/lib` (2,521 lines), each with purpose, exports, imports and covering test file |
| Test-coverage map | `modmap.py` + import extraction → every one of the 35 `*.test.js` files mapped to the modules it exercises, with test counts |
| Cloudflare Master Agent capability inventory | `docs/AUDIT.md` §5 — **46 entries, CF-01 … CF-46**, each with legacy file/function and the assertion its Stage 6 regression test must make |
| Business logic, semantics, input formats | `docs/AUDIT.md` §6–§7 |
| Known bugs / risks → regression tests | `docs/AUDIT.md` §8 — **R-01 … R-13** |
| Crawler-only components listed | `docs/AUDIT.md` §9 — 7 components + the curl_cffi impersonation probe, each marked do-not-port |
| Reuse candidates table | `docs/REUSED_COMPONENTS.md` — every legacy module decided REIMPLEMENT / REFERENCE / DROP |
| Fixture and dataset inventory | `docs/AUDIT.md` §11 — confirmed the raw robots.txt of 8 real origins is reconstructable from `analysis.lines` (445/1256/751/122/116/51/123/6 lines) with the legacy engine's full expected output alongside |

**Gate 1 artifacts**

- `<workspace>\backups\Cloudflare_Master_Agent_Pre_Rebuild_20261204_222217.zip`
  — 6,276,039 bytes, SHA-256 `81cc9a6d0a16ddc6dcb627e40e943ca45d6f72a79b1b9363593cae9da2b4c91b`
- `…\backups\pre_rebuild_20261204_222217\` — the copied tree, 211 files
- `…\backups\PRE_REBUILD_MANIFEST.md`
- `…\backups\PRE_REBUILD_CHECKSUMS.sha256`

### Stage 3 — architecture, contracts and ports as code (2026-12-04)

| Task | Verified by |
|---|---|
| `pyproject.toml`: metadata, dependency floors, optional adapter extras, dev group, ruff, mypy strict, pytest markers, coverage, and 4 import-linter contracts | `uv sync --all-extras` → Python 3.12.4, 375 packages, `uv.lock` committed |
| Source and test layout from the brief §6.1 | `find src -name "*.py"` → 38 modules across `domain/` `application/ports/` `infrastructure/` `interfaces/`; `tests/{unit,integration,e2e,regression,nocrawl}/` |
| `docs/ARCHITECTURE.md` — C4 context + container Mermaid diagrams, end-to-end sequence diagram, adapter-ladder state machine (refusal states have no outgoing edge), ER diagram, dependency-rule table, full status taxonomy, ports listing, `AdapterExecution` evidence contract, persistence model, jobs, politeness, observability, testing topology, and the deliberate differences from the legacy system | file written; reviewed against brief §6–§9 |
| ADR 0003 — User-Agent and adapter profile policy (honest identifying UA, one fixed `curl_cffi` profile, no rotation, no escalation past a refusal, and an explicit statement that this system will look *less* successful than the legacy one on protected origins) | `docs/adr/0003-user-agent-and-adapter-profile-policy.md`; enforced by `config.py` and by 5 tests |
| ADR 0004 — DB-backed asyncio job queue (lease + heartbeat, `FOR UPDATE SKIP LOCKED` on Postgres, `BEGIN IMMEDIATE` on SQLite, idempotency key `(run_id, origin_id, resource_id)`) | `docs/adr/0004-db-backed-asyncio-job-queue.md` |
| ADR 0005 — API authentication (loopback by default; a ≥32-character API key *and* `allow_remote_bind` required to bind elsewhere; `/healthz` and `/readyz` always open) | `docs/adr/0005-api-authentication.md`; enforced by `ServerSettings` and by 3 tests |
| ADR 0006 — Jinja2 + HTMX dashboard, vendored pinned assets, strict CSP, no `\|safe` | `docs/adr/0006-dashboard-jinja2-htmx.md` |
| Domain models, pure: `status.py` (8 status axes as `StrEnum` + ~37 `WarningCode`s), `errors.py` (stable `code` on every error), `urls/`, `origins/`, `robots/`, `bots/`, `diagnostics/` | `uv run lint-imports` → "Domain is pure" **KEPT** (no `httpx`/`fastapi`/`sqlalchemy`/`asyncio`/`socket`/`ssl`/`pathlib`/`urllib`/`subprocess` reachable from `domain`) |
| Application ports as `typing.Protocol`: `RetrievalAdapter` + `RetrievalPolicy` + `AdapterExecution`, 5 repository protocols + `UnitOfWork`, `JobQueue`, `HostDiscoverySource`/`HistorySource`/`ProviderRangeSource`, `Clock`/`IdGenerator`/`RateLimiter`/`ReportWriter` | `uv run lint-imports` → "Application depends on ports, never on a concrete adapter" **KEPT** |
| `config.py` as the only environment reader, with startup refusal on a dishonest UA and on an unauthenticated remote bind | `uv run pytest tests/unit/test_api_contract.py -q` → 18 passed, including 5 UA-honesty and 3 bind-safety cases |
| `interfaces/api/schemas.py` — the whole `/api/v1` wire contract, `SCHEMA_VERSION = "1.0.0"`, every model `frozen=True, extra="forbid"`, RFC 9457 `Problem` | contract test asserts `additionalProperties: false` on all 40 schemas |
| `interfaces/api/app.py` — 23 declared routes, each with its real request/response models, a `DomainError` → problem+json handler with a stable code→HTTP map, and 501 from every unbuilt handler | `TestClient` → `GET /api/v1/runs` = **501**, `GET /healthz` = **200** |
| `scripts/export_openapi.py` + committed `docs/api/openapi.json` | `uv run python scripts/export_openapi.py` → 109,716 bytes, 23 paths, 40 schemas; `--check` → "up to date" |
| Project `CLAUDE.md` — commands (with PowerShell forms), architecture rules, scope and no-circumvention rules, definition of done | file written |
| Retro-fitted `scripts/backup_project.py` to the project's own standards: `pathlib` throughout, a `Fidelity` `TypedDict` replacing `dict[str, object]`, closure loop-variable binding, named constants for the entropy thresholds | `uv run mypy --strict` clean; `uv run ruff check` clean; `--dry-run` re-run → **209 files / 35.0 MiB, identical plan to the verified Stage 1 run**, nothing written |
| Added `src/robots_intel/py.typed` | `uv run mypy --strict scripts` resolves the installed package instead of skipping it |

**Gate 3 commands, run in this session**

| Command | Result |
|---|---|
| `uv run mypy --strict src scripts tests` | **Success: no issues found in 46 source files** |
| `uv run ruff check .` | **All checks passed!** |
| `uv run ruff format --check .` | **58 files already formatted** |
| `uv run lint-imports` | **Contracts: 4 kept, 0 broken** |
| `uv run pytest -q` | **18 passed** |
| `uv run python scripts/export_openapi.py --check` | **docs\api\openapi.json is up to date** |

**Not yet true, and deliberately so**

- Coverage is **49%** (`uv run pytest --cov`), below the 85% gate. Stage 3 ships declarations —
  models, enums, `Protocol`s — which have no behaviour to execute. The gate applies from Stage 5a.
- No adapter, repository, migration, job worker, CLI or dashboard exists yet. Every route answers
  **501**, by design.
- ~~`/readyz` and `/metrics` are declared and answer 501.~~ **Resolved in Stage 4:** both are
  implemented, as is `/healthz`. Every other route still answers **501** by design.
- The default User-Agent still carries the `example.invalid` placeholder contact. `startup_warnings()`
  reports it and it must be replaced before any live run.
- Nothing has touched the network. No live retrieval has been attempted in any stage so far.

---

### Stage 4 — foundation (2026-12-04)

Commits: `7e58712` persistence · `6911dde` guards and harness · `64cf6fe` metrics and
composition root · `c7ade4b` CI and tooling · `2301098` ADR 0007.

| Task | Verified by |
|---|---|
| Lossless strict JSON codec for evidence documents (`persistence/codec.py`) | `pytest tests/unit/test_codec.py` → **25 passed**. Refuses naive datetimes, unknown fields, missing required fields, ambiguous unions, booleans-as-numbers; Hypothesis properties over arbitrary bytes/text/enums; byte-exact `RawBody` including invalid UTF-8 |
| 11 SQLAlchemy tables, `TzDateTime` type decorator, engine with SQLite WAL pragmas, session factory | `pytest tests/integration/test_repositories.py` → **45 passed**. Pragmas asserted: `foreign_keys=ON`, `journal_mode=WAL`, `synchronous=NORMAL`, `busy_timeout=10000` |
| Alembic scaffolding and the initial migration | `pytest tests/integration/test_migrations.py` → **5 passed**, including `compare_metadata` drift detection and downgrade-to-base. `alembic upgrade head` on an empty tree → `Running upgrade -> 6aeab3e51def, initial schema` |
| Five repositories + `SqlUnitOfWork`, port-typed throughout | included in the 45 above; rollback-unless-committed asserted |
| DB-backed job queue: compare-and-set claim, lease + heartbeat, attempts counted on claim, jittered capped backoff | `pytest tests/integration/test_job_queue.py` → **32 passed**, including 24 real workers over 12 jobs on a **file** database (the `:memory:` StaticPool shares one connection and cannot show a race) |
| SSRF guard: resolve once, pin, re-check every hop | `pytest tests/unit/test_ssrf_guard.py` → **104 passed**. `inet_aton` shorthand (`2130706433`, `0x7f.0.0.1`, `0177.0.0.1`, `127.1`), IPv4-mapped and 6to4 unwrapping, cloud metadata refused even with `allow_private_addresses` |
| `RobotsOnlyPolicy` — the single `RetrievalPolicy` | `pytest tests/nocrawl/test_retrieval_policy.py` → **87 passed**. 11 in-scope URLs, 36 out-of-scope including `/robots.txt.bak`, `/a/..%2frobots.txt`, non-http schemes and credentials; archives only when history is on and only for URLs where **every** `url=` names a robots.txt |
| Local fixture server with bait | 13 bait paths answering **200 on purpose** (homepage, products, login, sitemap, favicon, assets) plus 18 failure-mode routes. `RequestLog.bait_hits()` is what `tests/nocrawl/` asserts on |
| Static no-crawl harness | `pytest -m nocrawl` → **177 passed**. Parses every source file: no crawling import, no crawl/scrape/sitemap-shaped name, no URL literal that is not a robots.txt or an approved archive, no browser navigation call outside `infrastructure/retrieval` |
| **Negative-verified the harness** | Planted `infrastructure/_scope_probe.py` with `import bs4`, `SITEMAP = "https://example.test/sitemap.xml"` and `def crawl_pages()` → **3 tests failed** as intended; removing the file returned the suite to green. The harness bites |
| structlog redaction and log context | `pytest tests/unit/test_logging_redaction.py` → **9 passed**. Cookie *values* removed from mappings, header pairs, nested sequences and free text; cookie *names* survive (they identify a provider); bearer credentials redacted; bodies replaced by size |
| Prometheus metrics on a private registry | `pytest tests/unit/test_metrics.py` → **10 passed**, including the rule that no metric carries an unbounded label (no host, URL, origin id) |
| Composition root (`interfaces/composition.py`) | the only caller of `Settings()` outside `config.py`; fresh unit of work per request, fresh `RetrievalPolicy` per attempt because the policy carries that attempt's approvals and refusals as evidence |
| `/healthz`, `/readyz`, `/metrics` implemented | `pytest tests/integration/test_operational_routes.py` → **16 passed**. `/healthz` touches nothing; `/readyz` is 503 unless database + schema-at-head + queue readable; `/metrics` is 404 when disabled rather than an empty 200 |
| `.env.example` kept honest | `pytest tests/unit/test_env_template.py` → **47 passed**: no key that is not a settings field, no settings field undocumented, no credential-named field carrying a value |
| CI workflow, `tasks.ps1`, `docs/WINDOWS.md` | `./tasks.ps1 check` → all green. `uv run bandit -c pyproject.toml -r src` → **0 issues**. `pip-audit` over the exported lockfile → **no known vulnerabilities** |
| ADR 0007 written (the persistence code had been citing it by name) | [ADR 0007](adr/0007-evidence-storage-and-projections.md). Writing its Verification section showed it overclaimed; the two missing tests (scalar projection, `truncated` round trip) were written rather than the claim softened |

#### Gate 4 — verified on a clean checkout

`git clone` of this repository into an empty directory, then `uv sync --all-extras --frozen`:

| Gate requirement | Command | Result |
|---|---|---|
| Clean install from the committed lockfile | `uv sync --all-extras --frozen` | ok |
| Lint | `uv run ruff check .` | `All checks passed!` |
| Formatting | `uv run ruff format --check .` | `92 files already formatted` |
| Types | `uv run mypy --strict src scripts tests migrations` | `no issues found in 77 source files` |
| Layering | `uv run lint-imports` | `Contracts: 4 kept, 0 broken` |
| Committed OpenAPI current | `uv run python scripts/export_openapi.py --check` | `docs/api/openapi.json is up to date` |
| **No-crawl harness passes** | `uv run pytest -m nocrawl -q` → **242 passed**, 916 deselected | **177 passed**, 311 deselected |
| Full suite | `uv run pytest -q --cov` | **488 passed**, coverage **86%** |
| Migrations on an empty database | `ROBOTS_INTEL__DATABASE__URL=sqlite+aiosqlite:///./var/ci.db uv run alembic upgrade head` | `Running upgrade -> 6aeab3e51def` (with no `var/` present: `engine.py` creates the parent) |
| **`/healthz` and `/readyz` answer** | `uv run python scripts/smoke_check.py --database-url sqlite+aiosqlite:///./var/ci.db --require-ready` | exit **0** — `/healthz` **200**, `/readyz` **200 ready=true**, `/metrics` **200** (3900 bytes), through the real lifespan |

**Not claimed:** the GitHub Actions workflow has never run. There is no remote. The clean-checkout
run above is the closest available evidence and is what the table reports. `pytest`'s
`live`/`browser`/`camoufox` markers were deselected, as they are by default and in CI — nothing in
Stages 0 to 4 touched the network.

> **Correction, Stage 5a.** That last sentence was true when written and is no longer true of the
> project as a whole. One request to a real origin has since been made — a single
> `https://1.1.1.1/robots.txt` while establishing which `httpx` response extension carries the peer
> address. It is in scope (a root robots.txt) but it was not part of a test, so it is recorded in
> the Stage 5a section below rather than left to be inferred from a sentence that reads as a
> standing guarantee.

### Stage 5a — the thin slice, end to end (2026-12-05)

One origin, all the way through: URL → normalise → origin → HTTP adapter → validate → parse →
match → persist → JSON report → CLI. Every row below names the command that verified it.

| # | Task | Verified by |
|---|---|---|
| 5a.1 | **URL normalisation in the domain**, hand-written because the domain may not import `urllib`: scheme inference, IDN → punycode with the Unicode form kept for display, userinfo and fragment dropped and recorded, default port collapsed, trailing dot removed, percent-encoding normalised. One regime for analysis and matching (closes AUDIT R-05). | `uv run pytest tests/unit/test_url_normalization.py -q` → **126 passed** |
| 5a.2 | **Origin derivation.** `origin_from_url` drops everything below the authority; `authoritative_resource` rebuilds the robots URL *from the origin*, so no input path, query or credential can survive into a request. | same file, and `tests/nocrawl/test_network_level_scope.py::test_an_input_naming_a_bait_page_still_only_fetches_robots_txt` |
| 5a.3 | **Byte decoding.** BOM → strict UTF-8 → declared charset → `charset-normalizer` → latin-1 last resort, with the encoding, confidence, EOL style and any declaration mismatch reported. | `uv run pytest tests/unit/test_robots_parser.py -q` |
| 5a.4 | **Directive vocabulary.** 15 directive specs with classification and standing, 27 known misspellings, and edit-distance suggestions including adjacent transposition. | same |
| 5a.5 | **Lossless RFC 9309 parser.** Every line becomes a `RobotsDirective`, its terminator included, so `to_text(parse_robots(raw)) == raw` byte for byte — asserted as a Hypothesis property over generated documents with mixed line endings. | `uv run pytest tests/unit/test_robots_parser.py -q` → **147 passed**, including `test_any_document_round_trips` |
| 5a.6 | **Group selection and matching.** RFC 9309 §2.2.1 union, §2.2.2 longest-match with Allow winning ties, per-profile fallback tables (Google/Bing/Yandex/1994), and a **linear-time, non-backtracking** glob matcher (closes AUDIT R-01) with an adversarial-pattern time-bound test. | `uv run pytest tests/unit/test_robots_matcher.py -q` → **120 passed** |
| 5a.7 | **Content validation before parsing.** An HTML soft 404 is `HTML_SOFT_404` and `parseable` is false, because a styled "page not found" served as 200 parses to a file with no rules — indistinguishable from a permissive robots.txt. | `uv run pytest tests/unit/test_content_validation.py -q` → **50 passed** |
| 5a.8 | **HTTP adapter (httpx).** DNS-pinned (URL host rewritten to the approved IP, real `Host` header, `sni_hostname` extension), SSRF-checked at every hop, redirects driven by hand so the policy sees each one, body capped and streamed, cookie values redacted, no cookie jar. | `uv run pytest tests/integration/test_http_adapter.py -q` → **33 passed** |
| 5a.9 | **Input planning.** Nothing raises: every row becomes a resource, a rejection with a stable code, or a recorded duplicate. Blank and `#` lines are skipped without a rejection. | `uv run pytest tests/unit/test_input_planning.py -q` → **42 passed** |
| 5a.10 | **Use cases.** `AnalyseOrigin` with `interpret_execution` as a free function, so stored evidence can be reinterpreted — new parser version, new probe path, different profile — without an adapter, a clock or a refetch. `AnalyseRun` opens the run, stores one origin per transaction, and closes it with a state that is `COMPLETED` only when every origin's rules were actually read. | `uv run pytest tests/integration/test_analyse_run.py -q` → **20 passed** |
| 5a.11 | **JSON report.** Every status axis separate, every bot verdict carried next to its policy status, `analysis: null` when no rules were read, and the limits note on every origin. Field names pinned against `interfaces/api/schemas.py` by a test, since the layering rule forbids importing them. | `uv run pytest tests/unit/test_json_report.py -q` → **47 passed** |
| 5a.12 | **CLI.** `robots-intel analyse` and `version`, argparse (no new dependency), report to a file or to stdout, and an exit code that is the honest answer: 0 only when every origin's rules were read. | `uv run pytest tests/e2e -q` → **20 passed** |
| 5a.13 | **Network-level no-crawl harness.** The real container, the real adapter, a real socket, against a server serving 13 pieces of bait that all answer 200. The assertion is the server's own request log. Covers all 17 root failure modes, cross-origin redirects, a multi-origin run, and bait paths used as *probe* paths. | `uv run pytest -m nocrawl -q` |
| 5a.14 | **Coverage gate enforced**, in `pyproject.toml`, `tasks.ps1` and `.github/workflows/ci.yml`: 85% overall and a separate stricter 95% gate on `domain/robots`. | gate table below; proven to bite by `uv run coverage report --include="*/domain/robots/*" --fail-under=99` → exit **2** |

#### Defects this stage found in code already committed

Each was found by a test written against documented behaviour, not by reading the code, and each is
a bug a reader would not have guessed was there.

1. **The SSRF guard refused the fixture server's ephemeral port**, so the slice could not be tested
   end to end against it at all. Fixed by `UNPRIVILEGED_PORT_FLOOR = 1024`, widened **only** while
   `allow_private_addresses` is set; privileged ports are still restricted to the four
   (ADR 0008 §6).
2. **A declared `iso-8859-1` overrode genuine UTF-8**, producing mojibake with *no* mismatch
   reported — a single-byte charset decodes any byte sequence, so it can never raise. The decode
   order now tries strict UTF-8 first (ADR 0008 §4).
3. **`httpx` kept and would have replayed the challenge cookie.** `AsyncClient(cookies=None)` does
   not disable cookies: httpx builds an empty jar and goes on extracting `Set-Cookie` and sending
   it back. The adapter held `__cf_bm` from the challenge fixture and offered it on the next
   request, which is cookie replay to pass a challenge. Fixed with a `CookieJar` subclass whose
   `extract_cookies` and `add_cookie_header` do nothing — a subclass of `httpx.Cookies` would not
   have worked, because `Cookies.__init__` copies any `Cookies` it is given into a fresh plain jar.
4. **Structured logs went to stdout**, so `analyse --output -` emitted a startup warning in front
   of the JSON document and could not be piped into `jq`. Logs now go to stderr.
5. **A successful fetch after a redirect reported `SUCCESS`, not `REDIRECTED_SUCCESS`**, losing the
   fact that the rules came from a different origin than the one asked about.
6. **`Disallow: /*?sort=` matched nothing**: the pattern's `?` was percent-encoded while the target
   kept a literal `?` at the path/query join — the same two-regimes defect as AUDIT R-05, in new
   code. Fixed by `normalize_rule_pattern` in the one normalisation module (ADR 0008 §1).
7. **An email address and a bare dotless label were both accepted as origins.** A pasted
   spreadsheet column therefore analysed its contacts' mail domains and its own `Domain` heading
   row. Both are now rejected, each with its own code, so a report can say "14 rows look like email
   addresses" instead of showing 14 generic failures.
8. **`https://.` was accepted** as an origin. The DNS root is not an origin, and the guard would
   have handed `https://./robots.txt` to an adapter.
9. **A browser User-Agent string in a `User-agent:` line was not flagged**, because only the part
   before the `/` was checked.
10. **The fixture server's failure modes were unreachable end to end.** They live at paths this
    system may never request, so every end-to-end failure test was really testing the scope guard.
    Fixed by `root_mode` / `root_redirect_to`, which switch the *root* `/robots.txt` to any failure
    route, with `ROOT_MODES` derived from the route table so a new route cannot be forgotten.

#### Live network access this stage

**One request to a real origin was made:** `https://1.1.1.1/robots.txt`, from an interactive probe
while establishing which `httpx` response extension carries the peer address (needed for the
DNS-pinning verification in 5a.8). It is in scope — a root robots.txt — but it was not part of a
test, no `live`-marked test exists yet, and nothing in this repository is derived from it. Recorded
because the alternative is a reader inferring from the Stage 4 note that the network has never been
touched.

#### Gate 5a report

All commands run on 2026-12-05 in this working tree, from the repository root.

| Gate requirement | Command | Result |
|---|---|---|
| Lint | `uv run ruff check .` | `All checks passed!` |
| Formatting | `uv run ruff format --check .` | `119 files already formatted` |
| Types | `uv run mypy --strict src tests scripts migrations` | `no issues found in 102 source files` |
| Layering | `uv run lint-imports` | `Contracts: 4 kept, 0 broken` |
| Committed OpenAPI current | `uv run python scripts/export_openapi.py --check` | `docs/api/openapi.json is up to date` |
| **No-crawl harness passes** | `uv run pytest -m nocrawl -q` | **242 passed**, 916 deselected |
| Full suite | `uv run pytest -q --cov --cov-report=term-missing --cov-fail-under=85` | **1158 passed** in 224.6 s |
| **Coverage gate, overall ≥ 85%** | same command | `Required test coverage of 85% reached. Total coverage: 90.54%` |
| **Coverage gate, `domain/robots` ≥ 95%** | `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | **97.70%**, exit 0 |
| The stricter gate actually bites | `uv run coverage report --include="*/domain/robots/*" --fail-under=99` | exit **2**, `Coverage failure: total of 98 is less than fail-under=99` |
| Migrations on an empty database | `ROBOTS_INTEL__DATABASE__URL=sqlite+aiosqlite:///./var/gate5a.db uv run alembic upgrade head` | `Running upgrade -> 6aeab3e51def, initial schema` |
| `/healthz`, `/readyz`, `/metrics` answer | `uv run python scripts/smoke_check.py --database-url sqlite+aiosqlite:///./var/gate5a.db --require-ready` | exit **0** — 200, 200 `ready=true`, 200 (3900 bytes) |

Suite breakdown: 745 unit, 151 integration, 20 e2e, 242 no-crawl.

#### Gate 5a: one origin analysed end to end, with the request log

The gate asks for one origin analysed end to end against the local fixture server, with the request
log showing exactly one request. Run through the real CLI, with a *product URL* as the input and
three probe paths, against a server also serving 13 bait pages that all answer 200:

```
$ robots-intel analyse http://127.0.0.1:61150/products/42?page=3     --agent "*" --agent Googlebot --path / --path /admin --path /admin/public     --output var/gate5a_report.json

run run_01M91W7VN8DKT08YJ4C1968WGD: 1 origin(s)
  http://127.0.0.1:61150: success -> rules_apply [*=partially_blocked, Googlebot=partially_blocked]
      info sitemap_cross_host (line 4): The sitemap is on example.test, not 127.0.0.1. That is
      allowed, and it means the other host must authorise the URLs it lists.
1 of 1 origin(s) had their rules read; state completed

exit code:   0
request log: ('/robots.txt',)
bait hits:   ()
```

Nine things in that one run, each of which would be a defect if it were otherwise:

1. **One request, and it was `/robots.txt`.** The log is the fixture server's own, not a mock.
2. **No bait was touched**, though all 13 bait paths answer 200 and the input named one of them.
3. **The product path was dropped and said out loud** — the report's `notes` carry
   `"the input named /products/42?page=3; only /robots.txt is requested"`.
4. **The probe paths were matched, not requested.** `/admin` is blocked, `/admin/public` allowed —
   the longest match wins and `Allow` wins the tie (RFC 9309 §2.2.2).
5. **Four status axes, separate.** `retrieval_status: success`, `policy_status: rules_apply`,
   `content_validity: valid_robots`, and a per-bot `verdict`.
6. **Each verdict travels with its policy status**, so `partially_blocked` cannot be read without
   knowing a file was actually read.
7. **The sitemap was reported and not fetched** — `"fetched": false` in the record, and
   `/sitemap.xml` absent from the request log.
8. **`group_source: wildcard`** for both agents: the file names neither, so the `*` group applied,
   and `named_in_file` is false rather than quietly true.
9. **The limits note is on the origin**, saying that robots.txt is the site owner's published
   policy and not any bot-protection service's detection decision.

Report written: `var/gate5a_report.json`, 8,875 bytes.

**Not claimed.** No live origin has been analysed (`docs/LIMITATIONS.md` §2.1). GitHub Actions has
still never run; there is no remote (open issue 12). `live`, `browser` and `camoufox` tests were
deselected, as they are by default and in CI. The one real request this stage made is recorded
above under "Live network access this stage".

#### What this stage deliberately did not do

- **No concurrency.** One origin at a time. Correctness first; the job queue and the adapter ladder
  go on top of a path that is already right.
- **No second adapter.** `curl_cffi`, Playwright and Camoufox are Stage 5b.
- **No parse-time group merging.** The parse stays lossless; the §2.2.1 union happens in
  `select_group` (ADR 0008 §3).
- **No API projection of the new evidence.** The TLS summary, the body digest and the content
  validation are in the report file and not yet in `schemas.py`; the divergence is pinned by a test
  and recorded in `docs/LIMITATIONS.md` §2.7.

### Stage 5b — the adapter ladder (2026-12-05)

Three rungs above httpx, and the orchestration that chooses between them. The escalation rule is
the stage's real subject: an escalation ladder is structurally a retry loop that tries harder when
a server says no, and the only thing separating that from circumvention is *which* "no" it
escalates past. [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) records all eight
decisions.

| # | Task | Verified by |
|---|---|---|
| 5b.1 | **curl_cffi adapter.** One session per hop, because `curl_options` is session-level and a DNS pin names one host. `CURLOPT_RESOLVE` pins the hop, `CurlInfo.PRIMARY_IP` verifies the peer afterwards, `discard_cookies=True`, and the honest User-Agent sits on top of the fixed `chrome124` impersonation profile — no rotation (ADR 0003). | `uv run pytest tests/integration/test_curl_adapter.py -q` → **36 passed** |
| 5b.2 | **Browser adapter, shared by both browser rungs** behind a `BrowserEngine` port, so the scope logic has exactly one implementation. `context.route("**/*")` is installed *before* any page exists; everything that is not the target robots.txt is `abort()`ed and recorded in `aborted_requests`. | `uv run pytest tests/integration/test_browser_adapter.py -m browser -q` → **32 passed** |
| 5b.3 | **The hop loop lives inside the route handler**, not in `route.continue_()`. Measured, not assumed: with `continue_()` Chromium followed a 302 from `/robots.txt` to `/` *without calling the handler*, and the fixture server's bait homepage was served. The adapter's own result looked like an ordinary redirect; only the server's request log caught it. | `tests/nocrawl/test_per_adapter_scope.py::test_a_browser_never_follows_a_redirect_out_of_scope` |
| 5b.4 | **Camoufox engine** with a fixed fingerprint — `random` seeded with `FIXED_FINGERPRINT_SEED = 20261204` around Camoufox's own `generate_fingerprint`, measured identical across three runs, because the library's default is per-launch rotation (`identity_salt()` → `secrets.randbits(64)`). Implemented, wired, and **never launched on this host**; see open issue 19. | `uv run pytest tests/integration/test_camoufox_adapter.py -q` → **9 passed, 7 deselected**; `-m camoufox` → **7 skipped**, each printing the launch error |
| 5b.5 | **The escalation rule, in the domain.** `may_escalate` over two disjoint frozen sets: escalate on `TIMEOUT`, `CONNECTION_FAILURE`, `TLS_FAILURE`; stop on `CHALLENGE_DETECTED`, `ACCESS_DENIED`, `RATE_LIMITED`. A pure predicate, testable without a network, with no setting that turns it off. | `uv run pytest tests/unit/test_escalation.py -q` → **25 passed** |
| 5b.6 | **`AdapterLadder` as a use case**, returning a `LadderOutcome` with every attempt, every skipped rung and its reason, and the stop reason. It logs nothing: the application layer may not import `infrastructure.observability.logging` — `lint-imports` broke two contracts when the first draft did — and the outcome carries more than a log line could. | `uv run lint-imports` → **4 kept, 0 broken**; `uv run pytest tests/unit/test_escalation.py tests/e2e -q` |
| 5b.7 | **Wired through the whole slice.** `OriginAnalysis` carries `attempts`, `skipped_adapters`, `stop_reason` and `escalated`; `AnalyseRun` persists one `AttemptRecord` per attempt; the report gains a `ladder` block; `Container` builds the rungs from `settings.retrieval.enable_*` and closes every one. | `uv run pytest tests/e2e -q` → **26 passed**; `uv run pytest tests/unit/test_json_report.py -q` → **47 passed** |
| 5b.8 | **CLI: `--adapter` (repeatable) and `robots-intel adapters`.** The latter reports all four rungs, not only the enabled ones, and launches a browser rung — because this host is the reason that distinction exists: Camoufox passes every availability check and does not start. | `uv run robots-intel adapters` → output in the gate table below |
| 5b.9 | **The scope harness runs per adapter.** `tests/nocrawl/test_per_adapter_scope.py` drives each adapter directly over every root mode and asserts the fixture server's own request log. The rungs come from a table, so a fifth added without an entry fails `test_every_adapter_in_the_ladder_is_covered`; a second test asserts the table and the composition root build the same rungs in the same order. For the browsers it also asserts `aborted_requests` is **non-empty** on a markup body — an empty one would mean the page's sub-resources were let through. | `uv run pytest tests/nocrawl/test_per_adapter_scope.py -m "browser or camoufox or nocrawl" -q` → **60 passed, 20 skipped** |
| 5b.10 | **The opt-in markers now mean something.** `CLAUDE.md` and `tasks.ps1` had claimed since Stage 3 that a plain `pytest` leaves `live`, `browser` and `camoufox` out; nothing implemented it, so on a host without a browser the default run would have failed rather than skipped, and the CI test job would have tried to launch a Chromium it never installed. `pytest_collection_modifyitems` deselects them unless the `-m` expression names them. | `uv run pytest -q` → **79 deselected** |
| 5b.11 | **Two CI jobs for the browser rungs.** `Scope harness (Chromium)` installs Chromium and runs `-m "nocrawl and browser"` then `-m browser`. `Scope harness (Camoufox)` fetches Camoufox with `continue-on-error`, prints `robots-intel adapters`, and runs with `-rs` so a skip always states its reason. Neither has ever executed on GitHub (open issue 12 and 21). | `.github/workflows/ci.yml`; the YAML parses and names 6 jobs |
| 5b.12 | **Each rung's deadline is enforced here, not trusted to the client.** `curl_cffi`'s `timeout=` does not bound a streaming request in 0.17.0 — measured against a server sleeping 1.5 s with `timeout=0.5`: `stream=False` raised curl error 28 after 0.52 s, `stream=True` returned 200 after 1.504 s. Each hop is now wrapped in `asyncio.timeout`. A Gate 5b demonstration exposed it; see below. | `uv run pytest tests/integration/test_curl_adapter.py -q` → **38 passed**, including `test_the_configured_timeout_actually_bounds_a_slow_origin` |
| 5b.13 | **A browser that will not start is an unusable adapter, not a failed fetch.** The ladder reported `camoufox:connection_failure` for a request that was never made. `BrowserRetrievalAdapter` now raises `AdapterUnavailableError` and the ladder records a skipped rung with the reason, remembered for the rest of the run. | `uv run pytest tests/unit/test_escalation.py -q` → **28 passed**; `tests/integration/test_camoufox_adapter.py::test_a_browser_that_will_not_start_is_an_unusable_adapter` (runs without a browser, via a stub engine) |

#### Measured, and not what the documentation implied

Three of this stage's decisions were forced by measurements that contradicted the obvious reading
of the libraries' own documentation. Recorded here because each would otherwise be re-made.

1. **`route.continue_()` follows redirects internally without calling the route handler.** The bait
   homepage was served. This is the finding that shaped the whole browser rung (ADR 0009 §4).
2. **`route.fetch(...).headers_array` is a property on `APIResponse`** and a coroutine on
   `Response`; same for `Request.timing`. Awaiting them raises `TypeError: 'list' object is not
   callable`.
3. **`aiter_content(chunk_size=…)` warns that `chunk_size` is ignored** in curl_cffi 0.17.0, and
   `filterwarnings = ["error"]` turned that into a test failure. The argument was removed rather
   than the warning suppressed.

Two more, smaller: `_Leash` cannot use `__slots__`, because Playwright's `wrap_handler` sets an
attribute on the bound handler's instance; and `RemoteAddr`/`SecurityDetails` are importable only
from `playwright._impl._api_structures`.

#### What this stage deliberately did not do

- **No concurrency still.** One origin at a time; the job queue is Stage 9's.
- **No render.** The browser rungs fetch and classify bytes; they do not execute a page's
  JavaScript and re-read it. That is why `INVALID_CONTENT` is not escalated
  (`docs/LIMITATIONS.md` §3.4).
- **No API projection of the `ladder` block** (open issue 18).
- **No live origin.** Everything above is against the local fixture server. `docs/LIMITATIONS.md`
  §2.1 is unchanged.

#### The demonstration, and the two defects it found

The gate's commands were green before this was run, which is the point of running it. Two origins
through the real CLI with all four rungs enabled, against the fixture server:

- **a challenge** → `escalated: false`, `stop_reason: "the origin refused, and a refusal is not
  escalated past"`, one attempt, one request to `/robots.txt`, no bait touched, exit code 1. The
  rule holds where it matters.
- **a slow origin** (`timeout_seconds=0.5`, the server sleeps 1.5 s) → the whole ladder:
  `http:timeout -> curl_cffi:timeout -> playwright:timeout`, `camoufox was not tried: Error:
  BrowserType.launch: spawn UNKNOWN`, `stop_reason: "every usable adapter was tried"`, three
  requests to `/robots.txt` and no bait, policy status `full_disallow` (RFC 9309 §2.3.1.4, the
  conservative direction) with the note that the rules were not read.

Neither of those was the first output. The first run printed `http:timeout -> curl_cffi:success`,
and the second `camoufox:connection_failure`. Both were wrong, and both are now fixed and
regression-tested (5b.12 and 5b.13):

1. **curl_cffi ignored the timeout.** It reads as a textbook escalation — the slow origin defeated
   httpx and the second rung got through. It was the second rung not having a deadline. Probed
   directly rather than assumed: `stream=False` raised curl error 28 after 0.52 s with
   `timeout=0.5`; `stream=True` returned 200 after 1.504 s.
2. **A launch failure was reported as a transport failure.** `connection_failure` for Camoufox,
   whose browser never started and which therefore sent nothing — contradicted by the fixture
   server's request log, which held three entries for three real attempts and none for Camoufox.

Worth recording as a method and not only as two fixes: the suite was green, the coverage gates
passed, and the no-crawl harness was clean. Both defects were about a *claim the output makes*,
and only driving the thing and reading what it said found them.

#### Gate 5b

| Check | Command | Result |
|---|---|---|
| Lint | `uv run ruff check .` | All checks passed |
| Formatting | `uv run ruff format --check .` | 130 files already formatted |
| Types | `uv run mypy --strict src tests scripts migrations` | no issues in **113 source files** |
| Slow suite | `uv run pytest -m slow -q` | **3 passed** |
| Layering | `uv run lint-imports` | 113 files, 367 dependencies, **4 contracts kept, 0 broken** |
| Default suite | `uv run pytest -q` | **1346 passed, 1 skipped, 79 deselected** in 97.23 s |
| Scope harness | `uv run pytest -m nocrawl -q` | **348 passed, 1 skipped, 40 deselected** in 50.24 s |
| Scope harness, Chromium | `uv run pytest -m "nocrawl and browser" -q` | **20 passed, 20 skipped** (the Camoufox parametrisations) in 38.88 s |
| Scope harness, Camoufox | `uv run pytest -m "nocrawl and camoufox" -q -rs` | **20 skipped**, every one printing `BrowserType.launch: spawn UNKNOWN` |
| Browser suite | `uv run pytest -m browser -q` | **52 passed, 20 skipped** in 59.35 s |
| Camoufox suite | `uv run pytest -m camoufox -q` | **27 skipped**, reason printed |
| Coverage, overall | `uv run pytest -q --cov --cov-fail-under=85` | **88.84%** — passed |
| Coverage, parser | `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | **98%** — passed |

The gate the stage was set: *every adapter passes the network-level no-crawl harness, with the
browser's `aborted_requests` showing what the page would otherwise have fetched; a Camoufox job
may skip only with a printed reason.* Met for httpx, curl_cffi and Chromium against a real socket.
For Camoufox the harness exists, is wired, and skips with the launch error printed — which is the
stage's own stated allowance, and is recorded as unproven rather than counted as passed.

`robots-intel adapters` on this host, verbatim:

```
http: usable (0.29.0)
curl_cffi: usable (0.17.0)
  off in this configuration: pass --adapter curl_cffi to enable it
playwright: usable (1.62.0)
  off in this configuration: pass --adapter playwright to enable it
  browser: C:\Users\...\ms-playwright\chromium-1234\chrome-win64\chrome.exe
  launch: launches - playwright-chromium-headless 151.0.7922.34 launched
camoufox: usable (158.0.1-beta.41)
  off in this configuration: pass --adapter camoufox to enable it
  browser: C:\Users\...\camoufox\...\158.0.1-beta.41-2644bd14\camoufox.exe
  launch: WILL NOT LAUNCH - Error: BrowserType.launch: spawn UNKNOWN
```

Note what the two browser lines do *not* claim: Playwright's says a browser started and gives its
build; Camoufox's says it did not, and why.

---

---

### Stage 10 P8 — gate review (2026-12-07)

Part of the continuous execution authorised on 2026-12-07. Started on `ed369b1`. No production
code, test, migration or dependency changed: documents only.

**What was done:**
- The full validation re-run (benchmark plan B6), one command per gate with its exit code:
  `docs/reports/evidence/p8_gates.txt` (raw logs in `var/bench/p8-gates/`).
- The five §11 reports checked against their raw evidence: the no-crawl request log (every
  non-`/robots.txt` request is the listed harness self-check), the 85 Cloudflare rows, the 705
  adapter rows (successes 140 / 120 / 70 as reported), the 12 performance runs and 4 exports
  (files read back), pip-audit (133 packages, 0 vulnerabilities).
- `docs/reports/STAGE_10_GATE_REVIEW.md`: every readiness-report §9 criterion with its evidence.

**Results:** ruff, format (326 files), mypy --strict (272 files), lint-imports (4 kept), OpenAPI
check, Alembic upgrade to head, `domain/robots` coverage 98%, nocrawl 623 passed / 2 skipped,
nocrawl+browser 23 passed / 21 skipped, nocrawl+camoufox 21 skipped (launch error), benchmarks
211 passed / 1 skipped, security summary 7/7, bandit `src` 0 — all pass.
`pytest --cov --cov-fail-under=85`: **1 failed**, 3,525 passed, 3 skipped, coverage 94.42%. The
failure is issue 44. It came in with the P5 commit `6e39b46`, whose gates ran
`tests/benchmarks` only and not the full suite; that was a gap in the P5 verification.

**Gate verdict: BLOCKED, not passed.** T1 NOT MET; T2 NOT MET (read over both paths; MET if the
user limits it to the queued path, like T1); criterion 7 NOT MET (issue 44). P7a–P7c NOT
EXECUTED. Issues 6 and 41 OPEN.

**Addendum (2026-12-08): issue 44 resolved.** On the user's approval, R-10 was removed from
`NOT_YET` in `tests/unit/test_capability_matrix.py`, committed as `b296b77` (one file, test only).
Evidence: a mutation check (a `verdict` that assumes a browser is better, or judges one that
never ran, fails the P5 tests); the referenced-id set unchanged (46 CF and 13 R ids);
`uv run pytest --cov --cov-fail-under=85`: 3,526 passed, 0 failed, 3 skipped, coverage 94.39%;
`domain/robots` 98%. **Criterion 7 is MET.** The gate stays **BLOCKED, not passed**: T1 NOT MET,
T2 NOT MET under the applied reading of A9 (both paths), both waiting on the user (T3).
P7a–P7c NOT EXECUTED; Gates 6–8 formally unresolved; issues 6 and 41 OPEN; issues 42 and 43
unchanged.

---

### Stage 11 — final end-to-end completion (2026-12-11, uncommitted)

The task was autonomous and nothing was committed or staged. The full evidence is in
`docs/FINAL_VALIDATION_REPORT.md`.

- **Issue 42 resolved.** `evidence.is_content_encoded` and `evidence.undecodable` were added. The
  http and curl_cffi `_read_capped` now cap the decoded body, and `Content-Length` truncation
  applies only when the response is not content-encoded. A decode error is `invalid_content`
  instead of `connection_failure` (curl error 61 is caught from `session.request` and from the
  stream). Both adapters are now version 1.1.0. New tests: `tests/integration/test_compressed_bodies.py`.
- **Issue 46: socket-level tests added** to `tests/integration/test_serve_socket.py`. The test
  asserts no LAN address accepts, and that `HOST=0.0.0.0` without `allow_remote_bind` exits and
  binds nothing.
- **Issue 47 resolved** by redaction. **Issue 48:** the proposal is in
  `docs/RELEASE_DOCUMENT_INVENTORY.md`; the owner decides.
- **Screenshot isolation verified.** The new helper `tests/e2e/screenshots.py` has 15 unit tests,
  and two hash-guarded browser runs left every pre-existing PNG unchanged.
- **Upload workflow.** New tests: `tests/integration/test_dashboard_upload_workflow.py`, 27 tests.
  They found one defect, now fixed: a multipart body without its closing boundary was reviewed
  as if complete, and its temporary file leaked (a `ResourceWarning`). `routes.py`
  `_cut_off_multipart` now refuses it with 400 "Upload incomplete".
- **Stage 11.**
  - S11-5 is done: `docs/screenshots/`, 12 real E2E captures with their SHA-256.
  - S11-6 is done: LIMITATIONS §2.46 added, and §2.34, §2.29 and §2.45 corrected.
  - `docs/SETUP.md` (brief §13 item 6) and the README were written.
  - S11-9: the ledger is `docs/FINAL_VALIDATION_REPORT.md` §2.
  - S11-7 and S11-8 are **blocked** on commit approval and issue 48.

**Verified by:**

| Command | Result |
|---|---|
| `uv run pytest --cov --cov-fail-under=85` | 3893 passed, 3 skipped; 94.56% |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | 97.95% |
| `uv run pytest -m nocrawl` | 647 passed, 2 skipped |
| `uv run pytest -m "nocrawl and browser"` | 23 passed, 21 skipped (Camoufox path not set); 0 pre-existing PNGs changed |
| `uv run pytest -m camoufox -rs` (real build by its real path) | 30 passed, 0 skipped; 0 PNGs changed |
| `uv run pytest tests/integration/test_sdist_contents.py tests/benchmarks -m "slow or not slow"` | 229 passed, 1 skipped |
| ruff, ruff format, `mypy --strict src tests scripts migrations benchmarks`, lint-imports, OpenAPI `--check`, bandit, `uv lock --check --offline`, alembic on a scratch DB | all clean; 303 files typed; 4 contracts kept; head `b7e3c1d9a2f4` |
| Live dashboard (restarted with `start_dashboard.ps1`, 127.0.0.1:8000 only) | 6 pages answered 200, and the LAN address refused. The upload run completed. The fixture received only `/robots.txt`. |

---

### Stage 11 — browser-rung capabilities, Camoufox first (ADR 0034, 2026-12-11, uncommitted)

The task asked for nine capabilities. Already present, verified and unchanged:

- Playwright integration;
- JavaScript on the target document only;
- response inspection;
- per-attempt context cleanup.

Added, test-first (`tests/integration/test_browser_capabilities.py`, 19 tests):

- **No download, no delete.** The camoufox package's `camoufox_path()` downloads a build when
  none is found, and can `rmtree` its cache. Availability and launch now use the read-only
  `get_active_path()` and always pass `executable_path`.
- **Launch reliability.** The `spawn UNKNOWN` hint names the MSIX real path it found
  (`msix_real_path`). A failed launch is reported again for
  `browser_launch_retry_seconds` (300) instead of relaunching for every origin.
- **Lifecycle.** A failed launch stops its Playwright driver at once.
- **Configuration.** `browser_headless` and `browser_launch_timeout_seconds` apply to both
  engines. `timeout` is the one option added to the Camoufox allow-list.
- **Diagnostics, opt-in.** `browser_diagnostics_dir` receives a viewport PNG and a JSON summary
  per answered attempt. These are created exclusively, bounded to 5 s per step, never change a
  status, and request nothing. Measured at about 6 KB per attempt (5.5 KB PNG + 0.5 KB JSON).

**Verification (2026-12-11):**

- capability tests: 13 passed (stubs) and 5 passed with real Chromium (`-m browser`);
- **real Camoufox** from an ordinary PowerShell with `CAMOUFOX_EXECUTABLE` set: `-m camoufox`
  on the new file plus `test_camoufox_adapter.py` gave **9 passed, 0 skipped** (153 s). That
  includes diagnostics, the honest UA on the wire and a `/robots.txt`-only request log;
- inside the desktop app the same test skips, and the reason carries the hint naming the real
  path;
- browser/adapter/config regression subset: 435 passed before the two expected updates (the
  `.env.example` template and CF-29's location/bound option set), then 119 passed on those
  files;
- static: ruff, format (364 files), `mypy --strict` (293 files), lint-imports 4 kept, OpenAPI
  unchanged, bandit exit 0;
- **full suite: 3824 passed, 3 skipped, 98 deselected, 24 subtests, 94.51%, exit 0** (1208 s);
  parser gate exit 0;
- `-m nocrawl`: 647 passed, 2 skipped. `-m "nocrawl and browser"`: 23 passed, 21 skipped (the
  Camoufox cases skip inside the app).

**Integration review (2026-12-11).** The review dashboard was restarted on the ADR 0034 code: one
listener, 127.0.0.1:8000. `start_dashboard.ps1` (review folder, backup `.bak-2026-12-11`) now also
sets `BROWSER_DIAGNOSTICS_DIR`.

- **Camoufox in the desktop app:** with `CAMOUFOX_EXECUTABLE` set to the real path,
  `robots-intel adapters` from the app's own process reports "launches". Without it, the
  launch fails with `spawn UNKNOWN` and the hint names that path.
- **Browser modes:** Chromium and Camoufox, headless and visible, each gave success +
  `challenge_detected`, `/robots.txt` only, honest UA, and diagnostics written
  (`browser_modes_check.py`). Visible Chromium needs `PLAYWRIGHT_BROWSERS_PATH` set to the real
  store inside the app, or it fails with `spawn UNKNOWN`.
- **Live dashboard rerun (`live_cfcompat.py`):** all seven cases as before. The four-rung
  timings were 2.0 s / 5 ms / 21.3 s / 39.0 s.
- **Preservation:** archives, `var/bench`, both browser stores and all 240 earlier screenshots
  are unchanged. The DB hashes are unchanged. HEAD is `3ebb710`, with 0 staged.

**Final completion pass (2026-12-11, uncommitted).** After a machine restart, the starting
state was intact:

- HEAD `3ebb710`, with 112 entries and 0 staged;
- the three protected hashes matched;
- archives (407 files), `var/bench` (464 files) and both browser stores (2246 and 1216 files)
  matched the earlier baseline;
- no server or job was left running.

The review found no regression in ADRs 0031–0034. Gaps that were closed:

- **Public API leaked absolute paths.** `GET /api/v1/adapters` passed launch errors through
  unchanged. Now `redact_local_paths` in `interfaces/api/presenters.py` removes the paths; the
  dashboard keeps them.
- **The System page did not show the browser settings or the diagnostics retention.** It now
  has the *Browser configuration* panel.
- **Identity and verification were unstated on the System page.** It now has the *Bot
  identity* row.
- **The launch script hard-coded one build path.** `start_dashboard.ps1` now locates the
  existing builds itself and refuses a duplicate server. The backup is `.bak-2026-12-11b`.

Other results:

- **Tests:** `tests/integration/test_browser_operations.py` (8 tests).
- **No-crawl guard:** the URL-in-source scan caught a literal URL scheme in a new docstring.
  The docstring was reworded; the test was not changed.
- **Contact URL:** none approved exists, so the placeholder stays (LIMITATIONS §2.45).
- **Verification and final results** (recorded in `docs/FINAL_PROJECT_COMPLETION_REPORT.md`):
  - `pytest --cov` gave 3832 passed, 3 skipped, 94.52%; parser 97.95%;
  - `-m nocrawl` gave 647 passed, 2 skipped;
  - `-m "nocrawl and browser"` gave 23 passed, 21 skipped;
  - `-m camoufox` gave 30 passed, 0 skipped;
  - ruff, format, mypy, contracts, OpenAPI and bandit are clean.
- **Screenshot incident:** the browser-marker run regenerated `var/screenshots` 01–07
  (LIMITATIONS §2.45).

**Final Preservation and Release Readiness — 2026-12-11.** Nothing in `src/` changed.

- **Backup:** `<backup-root>\robots-intelligence-platform_2026-12-11T063702Z`,
  3089 files with a SHA-256 manifest. The re-hash gave 0 mismatched, 0 extra, 0 missing.
- **E2E screenshots:** each session now writes its own directory and refuses to overwrite.
- **New documents:**
  - `docs/reports/RELEASE_READINESS_2026-12-11.md` (verdict: not ready for production; six
    blockers; 11-step commit plan);
  - `docs/reports/SCREENSHOT_PRESERVATION_2026-12-11.md`;
  - `docs/VERIFIED_BOTS_REQUIREMENTS.md`;
  - `docs/REAL_SITE_TESTING_PROCEDURE.md`.
- **Verifying commands** (read-only):
  - `ruff check .` all passed; `ruff format --check .` 371 formatted;
  - `mypy --strict src tests scripts benchmarks` no issues (294);
  - `lint-imports` 4 kept; `export_openapi.py --check` up to date;
  - `pytest --collect-only -m browser tests/e2e/test_dashboard_browser.py` 2 collected.
- **Not run:** any test suite, including browser E2E, as the task forbade.
- **Details:** `docs/FINAL_PROJECT_COMPLETION_REPORT.md`, last section.

### Stage 11 — Cloudflare compatibility: our own defects only (ADR 0033, 2026-12-11, uncommitted)

Master task "Cloudflare Compatibility Improvements Using Existing Research". The existing research
(`docs/reports/CLOUDFLARE_VALIDATION.md`, `ADAPTER_BENCHMARK.md`, ADRs 0003–0032) was mapped onto
the code first; most requirements already existed. Four gaps fixed, each test-first:

| Existing finding | Existing code | Gap | Fix |
|---|---|---|---|
| Defect catalogue `CHALLENGE_TREATED_AS_MISSING_ROBOTS` / `CHALLENGE_PARSED_AS_CONTENT` (`domain/diagnostics/defects.py`); CLOUDFLARE_VALIDATION shows challenge samples ending `invalid_content`/`access_denied`/`server_error` | `evidence.classify_outcome` checked a challenge only on 403/429/503 | 404 + `cf-mitigated: challenge` → `not_found` (full allow); 200 + header → `invalid_content` | header confirms at any status, via one shared `confirms_challenge`; body markers still only on 403/429/503 (`tests/unit/test_outcome_classification.py`) |
| CLAUDE.md "no proxy"; ADR 0030 egress | httpx/libcurl default `trust_env` | `HTTP(S)_PROXY`/`ALL_PROXY` rerouted http + curl_cffi (reproduced) | `trust_env=False` on all httpx clients; `CURLOPT_NOPROXY="*"` + `trust_env=False` on curl_cffi (`tests/integration/test_no_ambient_proxy.py`) |
| ADR 0003 honest UA, centralised and validated | `retrieval_failed` logged adapter only | identity and `cf-ray`/`cf-mitigated` not logged | builder carries the UA; `retrieval_failed` + new `retrieval_answered` log lines |
| ADR 0014 Master Agent explains | root cause per origin | no per-outcome "restriction vs technical / fallback / retry / owner" | `domain/diagnostics/outcome.py` (12 classes + not_found + policy_refused), retrieval-tab overview, per-attempt "why invoked" + start time (`tests/unit/test_outcome_guidance.py`, two new tests in `test_dashboard_htmx.py`) |

Verified Bots investigated from Cloudflare's own docs; it needs Web Bot Auth or IP validation
(owned domain / static egress / signing key) and owner registration: not implemented, needs
approval (ADR 0033). UA, escalation rule, ladder order, browser leash, rate limiting and
Retry-After were reviewed and left unchanged.

**Verification (2026-12-11):**

- focused: outcome classification and challenge 77 passed; retrieval/diagnostics subset 819
  passed; http + curl + proxy 73 passed; outcome guidance 44 passed; dashboard + htmx 28 passed;
- static: ruff, format (362 files), `mypy --strict` (292 files), lint-imports 4 kept, OpenAPI up
  to date, bandit exit 0;
- **full suite:** `uv run pytest --cov --cov-fail-under=85` gave **3807 passed, 3 skipped, 92
  deselected, 24 subtests, 94.68%, exit 0** (1244 s); parser gate exit 0;
  `pytest -m nocrawl` gave 647 passed, 2 skipped.

**Live (loopback, review dashboard with all four rungs on):**

- ok → http success;
- 403 challenge, **200 + `cf-mitigated`** and **404 + `cf-mitigated`** → each
  `challenge_detected`, outcome `cloudflare_challenge` "(not a success)", one request, no
  fallback;
- 404 → not_found;
- 500 → server_error;
- closed port → four `connection_failure` attempts, each shown with its fallback reason.

Only `/robots.txt` was requested. The script, results and screenshots are in
`robots-dashboard-review-2026-12-10/`: `live_cfcompat.py`, `live_cfcompat_result.json` and
`screenshots-cloudflare-compat-2026-12-11/`.

### Stage 11 — automatic retrieval, no manual method selection (ADR 0032, 2026-12-10, uncommitted)

Autonomous continuation on the user's 2026-12-10 "automatic four-adapter orchestration"
instruction. Nothing is committed or staged; HEAD is still `3ebb710`.

**What changed.** Retrieval-method selection left the dashboard. The New Analysis page's four
checkboxes and "Order" field are replaced by a read-only **Automatic retrieval** panel that shows
the sequence (`http → curl_cffi → playwright → camoufox`) and explains the fallback policy. The
route no longer reads `adapters`/`adapter_order`; `_run_request` sets `adapters=None`, so
`StartRun` uses `configured_adapters()` — the one authoritative ladder. A stale or tampered form
that still submits those fields is ignored, not honoured (tested). The review and run pages show
the automatic sequence, not a manually chosen list; the per-origin Retrieval tab already shows the
real attempts, skipped methods and reasons, and per-attempt timing.

**The one deviation, documented (ADR 0032).** The prompt's PART 4A asked that a detected
Cloudflare **challenge** escalate through the browsers to fetch the file anyway. That was **not
implemented**: it is challenge circumvention / WAF bypass, forbidden by the prompt's own PART 9,
by `CLAUDE.md`, and by `tests/unit/test_escalation.py` (CF-31). A challenge stops the origin and
is reported; only a no-answer status (`TIMEOUT`, `CONNECTION_FAILURE`, `TLS_FAILURE`) escalates.
Confirmed with the owner.

**Kept as legacy.** The application `RunRequest.adapters` and the API `adapters` field remain as a
programmatic/legacy override (ADR 0029), not surfaced in the UI; historical runs with a recorded
selection stay readable. No migration was needed — `origins.skipped_adapters` and the recorded
`run.adapters` already exist.

**Dashboard narrow-screen fix.** The Retrieval tab's diagnostics and attempts tables are now
wrapped in `.table-wrap` so they scroll inside their box at ≤ 860 px instead of widening the page.

| Command | Result |
|---|---|
| `uv run pytest tests/integration/test_dashboard.py tests/integration/test_dashboard_htmx.py` | 26 passed |
| `uv run pytest tests/integration/test_queued_run.py tests/integration/test_api_runs.py tests/unit/test_run_control.py tests/unit/test_api_contract.py tests/unit/test_escalation.py` | 109 passed |
| `uv run pytest -m nocrawl` | 643 passed, 2 skipped |
| ruff check / format --check / mypy --strict / lint-imports / OpenAPI --check / bandit | clean / 358 formatted / 293 files / 4 kept / up to date / exit 0 |

**Live automatic validation** (review dashboard on 127.0.0.1:8000, all four rungs enabled,
loopback fixtures; `robots-dashboard-review-2026-12-10/live_automatic.py`, result JSON beside it):

| Case (automatic, no selection) | Attempts | Fixture paths |
|---|---|---|
| ok robots.txt | `http:success` (stops) | `/robots.txt` |
| Cloudflare challenge | `http:challenge_detected` (**stops, not bypassed**) | `/robots.txt` |
| 404 not found | `http:not_found` (stops) | `/robots.txt` |
| 500 server error | `http:server_error` (stops) | `/robots.txt` |
| connection refused (closed port) | `http → curl_cffi → playwright → camoufox`, all `connection_failure` | n/a (no server) |

The closed-port case launched real Playwright (21 s) and Camoufox (35 s); every attempt's Final
URL is the `/robots.txt`, and the stored request carries our honest User-Agent
(`RobotsIntelligenceBot/1.0 (+https://example.invalid/...)`) — no identity spoofing. Screenshots
at 1440 and 390 px in `robots-dashboard-review-2026-12-10/screenshots-automatic-2026-12-10/`.

The full-suite result is in the next subsection.

---

### Stage 11 — issue 46, per-run methods, queued discovery/history, egress check (2026-12-10, uncommitted)

Autonomous continuation on the user's 2026-12-10 instruction. Nothing is committed or staged.
HEAD is still `3ebb710`.

**Issue 46 (approved Option A).** The work is in four places:
- `RequestContextMiddleware` refuses a non-loopback TCP peer with 403 `remote_access_refused`
  before reading the body, unless `server.allow_remote_bind` and `server.api_key` are both set;
- `X-Forwarded-For` and `Forwarded` are never read;
- `robots-intel serve` binds only the validated `server.host:port`, with
  `proxy_headers=False` and `server_header=False`;
- `tasks.ps1` `run`/`serve` and `make run` use it.

The review found that uvicorn's own proxy-header middleware (on by default) rewrites the client
from `X-Forwarded-For` for peers in `FORWARDED_ALLOW_IPS`. With `*`, a remote peer claiming
`127.0.0.1` got 200. `tests/integration/test_serve_socket.py` reproduced it on a real loopback
socket (403 before the fix: the spoofed header rewrote the client) and passes after it.

| Command | Result |
|---|---|
| `uv run pytest tests/unit/test_cli_serve.py tests/integration/test_serve_socket.py tests/integration/test_remote_access_guard.py` | 49 passed |

**Dashboard at 390 px.** One phone-only CSS rule: a bare `table.data` outside `.table-wrap`
scrolls inside its own box at ≤ 860 px. `overflow_probe.py` (outside the repo, Playwright on a
scratch database): all 14 pages measured 390 px wide with no overflowing element (before: the
Overview, Reports, System and the Bots tab overflowed). Desktop layout unchanged.

**Per-run retrieval methods (ADR 0029).**
- `RunRequest.adapters` is optional and recorded with the run. `Container.ladder_for` builds
  one ladder per selection, sharing one adapter per rung.
- `origins.skipped_adapters` is new: migration `b7e3c1d9a2f4`, reversible.
- The API shows `RunOut.adapters` and `OriginOut.skipped_adapters`.
- The dashboard has an "Order" field. The review shows the chosen order, the run page names the
  methods, and the Retrieval tab lists skipped methods with their reasons.
- `may_escalate` is unchanged. A challenge stops at the first chosen method (tested).

**Queued discovery, variants and history (ADR 0029, issue 38).** The four switches are
accepted on the dashboard and the API and recorded with the run. The discovery fixture gives
exactly two `/robots.txt` requests and no bait. History uses the labelled fake archives.

**Egress-region check (ADR 0030; Turbo VPN).**
- Turbo VPN 3.8.0.0 is installed, with no documented CLI. Nothing was launched.
- `domain/egress.py` holds the verdict table. `infrastructure/network/interfaces.py` reads
  Windows `Get-NetAdapter`. It excludes Teredo/ISATAP, found by running the command on this
  host.
- `CheckEgress` gates runs: a run is refused with 409 `egress_not_verified`, a job waits and
  sends nothing, and the run records the verdict without the address.
- `robots-intel egress` and the System page show the check. The guide is
  `docs/REGIONAL_TESTING.md`.
- Off by default. The ADR records one decision left to the product owner.

**Dashboard review defects fixed.**
- "Change the input" returns every reviewed row (rejected ones included) and every option to
  the form.
- An inline `data:` icon ends the favicon 404.
- The txt export no longer prints "indicated; indicated".

**Camoufox, root cause and fix (ADR 0031).** This replaces the earlier "still does not launch"
note.
- **Cause.** The build was fetched from inside the MSIX-packaged desktop app, so it lives in
  that app's package store. Inside the app the launch fails with `spawn UNKNOWN`. From an
  ordinary PowerShell, the default location holds no build at all (`CamoufoxNotInstalled`).
- **The binary is fine.** Named by its real path, it launched (158.0.1-beta.41), fetched the
  loopback `/robots.txt` as the only request, and closed.
- **The fix.** `retrieval.camoufox_executable` is passed as `executable_path`. It is
  validated: an absolute path to `camoufox.exe` or `camoufox`. The allow-list gains that one
  option, and a test asserts that the path is the only difference from the default launch.
- **Playwright** needs `PLAYWRIGHT_BROWSERS_PATH` set the same way. The review start script
  sets both.

**Defects found by the live dashboard runs, fixed tests-first.**
- `https://<IP>` crashed the job. The probe passed `server_hostname=None` to a verifying TLS
  context, and `ssl` raised `ValueError: check_hostname requires server_hostname`. The job
  died three times and no origin was stored. Now the address is passed, and the origin is
  stored as `tls_failure`.
- A run whose every chosen method was skipped retried three times and stored nothing, with
  the reasons lost (for example, Camoufox alone for a real host with no allow-list). Now the
  job fails once, its record names each method and reason, and the run page lists it under
  "Origins with no stored result" (`JobQueue.failed_for_run`). No retrieval status is invented
  for it.
- Stopping the server with Ctrl-C after a browser run ended in "Application shutdown failed".
  The Playwright driver had already exited. `close_browser` now reports each failed step as a
  warning, and the driver is still stopped. Verified live: "Application shutdown complete".
- The System health State column now keeps "Master Agent (diagnosis)" and "not required" on
  one line: `white-space: nowrap` on that table's first two columns only.

**Live local-fixture validation** (dashboard on 127.0.0.1:8000, scratch `review.db`).
Scripts and JSON results are in `robots-dashboard-review-2026-12-10/`.

| Case (dashboard run, queued) | Result |
|---|---|
| http / curl_cffi / playwright / camoufox, each alone | each: fixture `success`, challenge `challenge_detected` and stopped |
| http→curl_cffi, curl_cffi→playwright, playwright→camoufox | first method answered; nothing escalated past an answer |
| all four, order camoufox→playwright→curl_cffi→http | run page, review and API show that order; camoufox answered |
| closed port 59999, all four chosen | `connection_failure` on each method in order: fallback works |
| closed port 59999, curl_cffi→http | both tried, in that order |
| port 9 | `blocked_by_policy` before any request (port policy) |
| `https://shop.example`, camoufox only | job failed once; reason listed on the run page; nothing sent |
| discovery on, fixture `Host: localhost` | one additional origin, `source=discovery`, one hop |
| probe paths `/`, `/private/x` (fixture: `*` disallows `/private/`) | csv export `bot_policies.csv`: ClaudeBot `partially_blocked` (`/` allowed, `/private/x` blocked), GPTBot `fully_blocked`, Googlebot `allowed`; the challenge origin `unknown`. Per-path results appear in exports only, not on the Bots tab or `/origins/{id}/bots` |
| exports json, csv, xlsx, txt | all downloaded; txt says "a provider is never confirmed" |
| upload csv/yaml with duplicates, empty and invalid rows; `.exe` | duplicates collapsed, rows rejected, `.exe` refused with 415 |
| fixture logs (8081 and the demo fixtures) | only `GET /robots.txt` |
| responsive: 14 pages × 1440/1280/768/390 | 56 views, all 200, no page overflow, no clipped control |

| Command | Result |
|---|---|
| `pytest -m camoufox tests/integration/test_camoufox_adapter.py tests/nocrawl/test_per_adapter_scope.py` (ordinary PowerShell, `CAMOUFOX_EXECUTABLE` set) | **29 passed**, 0 skipped, 346 s |
| `uv run robots-intel egress` | `not_checked`; TAP-Windows Adapter V9 down; exit 0 |
| same with `ROBOTS_INTEL__EGRESS__REQUIRE_TUNNEL=true` | `disconnected`; exit 1 |
| `uv run robots-intel adapters --selftest` (ordinary PowerShell, before the fix) | Playwright and Camoufox UNUSABLE: no browser at the real `%LOCALAPPDATA%` |

| Command | Result |
|---|---|
| `uv run pytest tests/unit/test_run_control.py tests/integration/test_queued_run.py tests/integration/test_dashboard.py tests/integration/test_api_runs.py tests/unit/test_api_contract.py tests/integration/test_migrations.py` | all passed (89 in the last combined run) |
| `uv run pytest tests/unit/test_egress.py tests/unit/test_cli_egress.py` | 16 + 3 passed |
| `uv run pytest -m nocrawl` | **643 passed**, 2 skipped; `var/screenshots` unchanged |
| `uv run robots-intel adapters` | http, curl_cffi usable; Playwright launches (Chromium 151); Camoufox WILL NOT LAUNCH (`spawn UNKNOWN`) |
| `uv run robots-intel egress` (this host) | `not_checked`; `TAP-Windows Adapter V9: down` |
| ruff check, ruff format --check, mypy --strict, lint-imports, OpenAPI --check, bandit | clean / clean / no issues / 4 kept / up to date / exit 0 |

**Full suite**, run once at the end, after every change above:

| Command | Result |
|---|---|
| `uv run pytest --cov --cov-fail-under=85` | **3731 passed**, 3 skipped, 92 deselected, 24 subtests; coverage **94.66%**; 631 s; exit 0 |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | exit 0 |
| ruff check / ruff format --check / `mypy --strict src tests scripts benchmarks migrations` / lint-imports / OpenAPI `--check` / bandit | clean / 357 formatted / 293 files, no issues / 4 kept / up to date / exit 0 |

Earlier the same day: 3648 passed after issue 46, and 3704 passed before the fixes above.

**Full suite after the automatic-retrieval change (ADR 0032):**
`uv run pytest --cov --cov-fail-under=85` → **3731 passed**, 3 skipped, 92 deselected, 24 subtests;
coverage **94.65%**; 922 s; exit 0. Parser gate (`domain/robots` ≥ 95%) exit 0. ruff / format /
`mypy --strict src tests scripts benchmarks migrations` / lint-imports / OpenAPI `--check` /
bandit all clean. Protected hashes unchanged (`d405fbc2`, `351ebded`, `2b9ebe27`); HEAD `3ebb710`;
nothing staged.

---

### Stage 11 — recovery baseline, S11-2 check and S11-4 API guide (2026-12-10, uncommitted)

A new session recovered the project state and continued Stage 11 on the user's instruction. HEAD
is unchanged (`3ebb710`); nothing is committed. The dashboard redesign below is still uncommitted
and untouched.

**Baseline on the working tree** (HEAD plus the uncommitted dashboard changes):

| Command | Result |
|---|---|
| `uv run pytest --cov --cov-fail-under=85` | **3,593 passed, 0 failed, 3 skipped**, 92 deselected, 24 subtests passed; **94.43%**; 1,065 s |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | **98%** |
| Coverage of the dashboard redesign (first measurement) | `persistence/statistics.py` 95%, `dashboard/views.py` 100%, `dashboard/routes.py` 87%, `interfaces/composition.py` 94% |
| `uv run ruff check .` / `ruff format --check .` | clean / 337 files formatted |
| `uv run mypy --strict src tests scripts benchmarks migrations` | no issues, 281 files |
| `uv run lint-imports` | 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date |
| `uv run bandit -q -c pyproject.toml -r src` | exit 0 |
| `alembic upgrade head`, `downgrade base`, `upgrade head`, `check` (scratch SQLite) | 3 revisions to `65f9f365e9b2`; reversible; no new upgrade operations |
| Protected files | `var/robots_intel.db` `d405fbc2…`, `var/dashboard_test.db` `351ebded…`, `docs/ISSUE_6_PROVIDER_RANGE_DESIGN.md` `2b9ebe27…`, checkpoint `9a11dbdb…`: unchanged |

**S11-2 (`.env.example` completeness): already met, no change.** `tests/unit/test_env_template.py`
checks both directions (every key is a settings field; every field is documented) and passed in
the run above. An independent comparison found 65 fields and 65 documented keys, none missing or
stale.

**S11-4 (§13.5 API human guide): written, uncommitted.**
- `docs/api/GUIDE.md` (new): what the API does and never does, starting the server,
  authentication, conventions (request IDs, problem+json codes, paging, status fields), a typical
  session, operations, and a table of every route.
- `tests/unit/test_api_guide.py` (new, 5 tests): every operation in `openapi.json` is in the
  guide's route table and the table names none that does not exist; every example server is
  `127.0.0.1:8000`; no literal bearer value. **Mutation check:** dropping a route row, adding a
  fake route, adding a literal key and adding a non-loopback server each made exactly one test
  fail; the guide was restored byte for byte.
- **Examples verified twice, nothing fetched** (scratch database, random key,
  `server.run_worker=false`): 25 calls in process through `httpx.ASGITransport` (every route group
  and error path: 401 missing/invalid, 415, 422 refused option, 422 `bot_required`, 400 cursor,
  409 cancel twice, 404 with request ID, request-ID echo); then every `bash` block of the guide as
  written with `curl`, the PowerShell run creation and an export download against `uvicorn` on
  `127.0.0.1:8765`. All returned the documented statuses. The server was stopped afterwards.
- Writing the guide found **open issue 46** (the loopback-only rule is not applied to the real
  bind address). Proposal: `docs/ISSUE_46_REMOTE_BIND_PROPOSAL.md`. **Not implemented**, awaiting
  the user's review.

**S11-3 (§12 commands): `docs/COMMANDS.md` written, uncommitted.** Every task with its plain
command and what was run on 2026-12-10: `tasks.ps1 help`, `uv sync --frozen --offline`,
`pytest -m nocrawl` (627 passed, 2 skipped), `pytest -m "nocrawl and browser"` (23 passed,
21 skipped: Camoufox "spawn UNKNOWN"), `robots-intel version` and `adapters`, `smoke_check.py`
on a scratch database (healthz 200, readyz 503 "no alembic_version row" as expected before a
migration, metrics 200), `uv build --offline` into the scratchpad (wheel and sdist built).
Not run: `e2e` (it would overwrite the 2026-12-09 screenshots in `var/screenshots/`), `bench`,
`audit`'s pip-audit (network), `clean`. Linux/macOS and the `Makefile` stay UNVERIFIED. The
document warns that `./tasks.ps1 clean` deletes every `var/*.db*`, the working database
included, without asking; `docs/WINDOWS.md` says only "local database files". `SETUP.md` was
not written: `docs/WINDOWS.md` already is the setup guide.

**Recovered and recorded:**
- **F1–F15** (the user asked about them) are the 2026-12-04 validation findings on the **legacy
  Node app** (cloudflare-master-agent v3/v4), in session transcripts `6bcbb8a5…` and `095a2991…`.
  That session recorded all 15 as fixed (F4–F6 last, with regression tests; agent 359/359, crawler
  91/91, e2e 11/11, scenarios 54/54). They concern the read-only legacy tree, not this codebase.
  This session did not re-verify them.
- The 2026-12-08 Stage 11 release audit had its own **F1–F3**: F1 and F3 were never written into
  the project docs and are now open issues 47 and 48; F2 was already recorded.

**Storage state found (outside the repository):** `<archive-root>\` was corrected
(see its `ARCHIVE_MANIFEST.md`, "State correction"): the holding area and the C: scratchpad copy of
`fix2\runs` no longer exist, so their archives are the only copies; all 11 archives re-hashed equal;
`var\bench\fix2` is still not archived. The fixture scripts (`runbook`, `robots-fixture`) now live
only in `<archive-root>\scratchpad_<session>\`.

---

### Dashboard redesign: dark layout and cross-run pages (2026-12-08, uncommitted, awaiting review)

Built at the user's request and to a structure the user approved. The design takes its layout
from the user's reference screenshots. It is **not a roadmap stage**: Stage 10 acceptance and
Stage 11 are unchanged. **Nothing is committed.** The work is in the working tree only, waiting
for the user's approval.

**What was implemented:**
- **A dark layout:**
  - a sidebar grouped as Analyse, Insights and System;
  - status lights for database, worker and runs in flight (an HTMX fragment polled every 15 s);
  - a slide-over drawer slot.
- **Overview:**
  - a headline sentence built from real counts;
  - eight figure cards;
  - "Needs you": unreadable origins grouped by retrieval status, each with a plain-language
    cause and up to five hosts;
  - a 14-day activity chart (inline SVG), health and adapters;
  - retrieval, policy and provider breakdowns that link to filtered Results;
  - the latest runs and the recent activity.
- **Runs:** the history list. Each run page has a header, a progress panel, four figure cards
  for that run, "Open in Results", Exports, and a note on how the "failed" tally is counted.
- **Results:**
  - every origin across runs, newest first;
  - search, plus filters for retrieval status, policy, provider, bot and bot verdict;
  - an "N of M shown" count and a pager;
  - an unknown filter value gives 422 with the reason, never a silent drop.
- **The slide-over panel** (HTMX, `/dashboard/origins/{id}/panel`). It shows:
  - a plain-language verdict;
  - the retrieval facts;
  - the response headers, with cookie values redacted;
  - the diagnosis, with the provider only *indicated*;
  - the Disallow and Allow rules as code chips;
  - every bot, the warnings, the raw robots.txt and the provenance.
  - Without JavaScript the link opens the full origin page.
- **Origin page:** a new summary header. All 15 tabs are unchanged in content. The Retrieval tab
  also shows each attempt's response headers and error detail.
- **Bot policies:** a verdict bar for each catalogued bot. Each count links to the matching
  Results.
- **Retrieval diagnostics:** figure cards, breakdowns, adapter timings, recent failures.
- **Reports:** every export with Download, and Create export for each run.
- **Settings:** read-only. The database URL has its password masked. Keys and tokens are shown
  only as set or not set.
- **Restyled:** New analysis (with a "What happens" aside), Review, Exports, System health,
  Error and Login.

**New routes:**
- pages: `/dashboard/results`, `/dashboard/bots`, `/dashboard/diagnostics`,
  `/dashboard/reports`, `/dashboard/settings`;
- HTMX fragments: `/dashboard/status`, `/dashboard/origins/{id}/panel`, `/dashboard/panel/close`;
- `/dashboard/runs` now renders its own page; it was the overview before.

All are `include_in_schema=False`, and the OpenAPI document is unchanged.

**Files:**
- **Backend, new:** `infrastructure/persistence/statistics.py`, `SqlStatistics`. It is
  read-only: queries only, no writes, no requests ([ADR 0028](adr/0028-dashboard-read-model-and-cross-run-pages.md),
  proposed).
- **Backend, modified:**
  - `interfaces/composition.py`: `Container.statistics()`;
  - `interfaces/dashboard/routes.py`: the routes above, and the Overview and run-page context;
  - `interfaces/dashboard/views.py`: `ResponseDetail`, `OriginPage.responses` and
    `last_attempt`, `RETRIEVAL_CAUSES`.
- **Templates, new:** `results`, `runs`, `bots`, `diagnostics`, `reports`, `settings`,
  `_panel`, `_origin_summary`, `_status`.
- **Templates, modified:** `base`, `overview`, `run`, `_progress`, `origin`, `tabs/retrieval`,
  `new`, `review`, `exports`, `system`, `error`, `login`.
- **Static:** `static/app.css`, rewritten as a dark theme. There are no inline styles or
  scripts: the CSP is unchanged.
- **Tests, new:** `tests/integration/test_dashboard_insights.py`, 8 tests.
- **Docs:** ADR 0028 (new), this entry, open issue 45, `docs/LIMITATIONS.md` §2.37.
- **Unchanged:**
  - the analysis engine, the use cases, the API, the database schema and the migrations;
  - every existing test file. The redesign keeps a `<header>` around the sidebar navigation, so
    the existing browser test's selector still matches.
  - `docs/ISSUE_6_PROVIDER_RANGE_DESIGN.md` and `var/robots_intel.db`.

**Fixed during the build and the audit (2026-12-08), inside the dashboard only:**
- "Needs you" now runs bounded queries (a `row_number()` window) instead of loading every failed
  origin.
- A dead `SqlStatistics.run_ids()` was removed.
- Each "Needs you" status now carries a plain-language cause.
- The run page now explains the "failed" tally.
- The Results "bots blocked" column is now correct for `full_disallow` (5xx) and `unknown`
  origins. It used to read "none blocked".

**Verified by:**

| Check | Result |
|---|---|
| `uv run pytest` (full) | **3593 passed, 0 failed, 3 skipped**, 92 deselected |
| Dashboard tests: `test_dashboard.py`, `test_dashboard_pages.py`, `test_dashboard_htmx.py`, `test_dashboard_insights.py` | 77 passed |
| `uv run pytest -m browser tests/e2e/test_dashboard_browser.py` (Chromium, with HTMX and without JavaScript) | 2 passed |
| `uv run pytest -m nocrawl` | 627 passed, 2 skipped |
| `uv run pytest -m "nocrawl and browser"` | 23 passed, 21 skipped (Camoufox: `spawn UNKNOWN`, issue 19) |
| `ruff check`, `ruff format --check` | clean, 336 files |
| `mypy --strict src tests scripts benchmarks migrations` | no issues, 281 files |
| `lint-imports` | 4 contracts kept |
| `scripts/export_openapi.py --check` | up to date |
| `alembic heads` / `current` / `check` on `var/dashboard_test.db` | `65f9f365e9b2` (head); no new upgrade operations |
| `bandit -c pyproject.toml -r src` | 0 issues |
| Live run through the dashboard forms: four local fixtures (a robots.txt on 8081, then challenge, 404 and 500 from `tests/fixtures/server.py`) | success, challenge_detected, not_found, server_error. **Each fixture logged only `GET /robots.txt`** |
| Every sidebar page, run, exports, status fragment, filters and `/readyz` on the running server | 200; bad filters 422; bad cursors 400; no 5xx |
| All 15 tabs and their fragments, panel and close | 200; the close fragment carries the CSP |
| All four exports of the new run (JSON, CSV ZIP, XLSX, TXT) | created (303) and downloaded (200) |
| Playwright screenshots of every page (1440 × 900, plus Overview at 820 × 1000) | 19 files in `var/screenshots/dashboard/` (git-ignored); 24 responses, 0 × 5xx, 0 console errors |

Coverage was not re-measured for this change: `pytest --cov` was not run.

**Running configuration used for the checks:**
- `uvicorn robots_intel.interfaces.api.app:create_app --factory` on `127.0.0.1:8000`;
- `ROBOTS_INTEL__DATABASE__URL=sqlite+aiosqlite:///./var/dashboard_test.db`, the isolated test
  database;
- `ROBOTS_INTEL__RETRIEVAL__ALLOW_PRIVATE_ADDRESSES=true` for the loopback fixtures only;
- no API key, so authentication is off;
- the fixtures were `python -m http.server` on 127.0.0.1:8081 serving one robots.txt, and three
  `FixtureServer`s on ephemeral loopback ports;
- `var/robots_intel.db` was not opened.

**Limitations:** see `docs/LIMITATIONS.md` §2.37.
- Bot policies counts only parsed origins.
- A 404 counts as "failed" in a run's tally (intentional; open issue 45).
- Bots cannot be chosen per analysis.
- The summary queries are not benchmarked.
- Checks were made in Chromium only.
- No live website was contacted.

---

### Stage 11 — Issue 41: the sdist excludes the import-linter cache (2026-12-08)

Stage 11 began on the user's instruction. Stage 10's formal acceptance is still the user's
decision. Issue 41 was the first Stage 11 task. Each step was approved separately: the fix, then
tightening the test's skip rule, then the commit.

**Root cause.** Grimp (import-linter's engine) writes `.import_linter_cache/` with its own nested
`.gitignore` (`*`). Git honours that file, so the directory never appears in `git status`.
Hatchling 1.33.0 reads only the root `.gitignore` (`builders/config.py`, `vcs_exclusion_files`),
and the root file does not list the directory, so the sdist carried four cache files. The wheel
was not affected: it packages only `src/robots_intel`.

**Fix, committed `776026e`:**
- `pyproject.toml`: `[tool.hatch.build.targets.sdist] exclude = ["/.import_linter_cache"]`. The
  wheel configuration is unchanged.
- `tests/integration/test_sdist_contents.py` (new, 17 tests):
  - **Six `slow` tests** build the sdist and wheel with `uv build --offline` into a temporary
    directory. They assert:
    - no development caches, `var/`, `.env` or `.coverage` in the sdist;
    - the whole package, its data, the migrations and the build inputs present;
    - the wheel holds exactly the package and its metadata.
  - **Eleven tests of `classify_build_failure`**:
    - the build test skips only when `uv` is absent, or when uv's own error names a package
      missing from its cache while resolving `build-system.requires` offline;
    - any other failed build fails;
    - generic "offline" or "network" wording alone is not a skip.

**Verified by:**

| Check | Result |
|---|---|
| `uv run pytest tests/integration/test_sdist_contents.py -v` | 17 passed |
| Mutation check: original `pyproject.toml` restored temporarily | The test failed, listing the 4 leaked cache files; the fix restored and checked byte for byte. Run on the test's first version; the later change touched only the skip rule |
| sdist built into a scratch directory, before and after | `.import_linter_cache/` removed (4 files); nothing else removed; package, `bots.yaml`, templates, HTMX, `migrations/` (3 revisions), `alembic.ini` and `.env.example` present |
| Wheel, before and after | 175 entries, 0 differing by SHA-256: byte-identical |
| The built wheel installed into a scratch environment with the locked dependencies | Imports from site-packages; package data present; `robots-intel version` exit 0; `/healthz`, `/dashboard` and `/api/v1/runs` answered 200 on 127.0.0.1 |
| `uv run pytest --cov --cov-fail-under=85` | **3,572 passed, 0 failed, 3 skipped**; 94.49% |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | 98% |
| `uv run pytest -m nocrawl` | 623 passed, 2 skipped |
| `uv run pytest -m "nocrawl and browser"` | 23 passed, 21 skipped (Camoufox, issue 19) |
| `uv run pytest tests/benchmarks -m "slow or not slow"` | 211 passed, 1 skipped |
| ruff check, ruff format, `mypy --strict`, lint-imports, OpenAPI `--check`, alembic `upgrade head` (scratch DB), bandit `src` | All clean: 333 files formatted; 275 files typed; 4 contracts kept |

**What stays open:**
- **Untracked files still go into a local sdist.** A local build reads the working tree, so any
  file that is untracked and not ignored goes into it. The untracked Issue 6 draft did, in this
  session's scratch builds. Release artefacts must therefore be built from a clean clone.
- **The wheel was installed beside the locked dependencies, not into an empty environment.** An
  offline install from bare pins could not obtain `cffi==2.1.1` from the cache. A truly empty
  install needs network approval.
- **A wheel-only install has no `migrations/`.** `/readyz` reports `migrations_at_head: false`.
  This is a separate release finding, not issue 41.

---

### Stage 10 closure — documentation, evidence and final checks (2026-12-08)

Approved by the user on 2026-12-08. The approval covers documentation and evidence only. No
production code, migration, dependency, test or historical benchmark evidence changed. Run on HEAD
`e4c57b9`.

**User decisions recorded:**

| Id | Decision |
|---|---|
| U1–U3 | Gates 6, 7 and 8 accepted, with every outstanding limitation and issue documented (`docs/REVIEW_GATES_6_7_8.md` §13). Issues 6, 31 and 34 stay OPEN; issue 29 stays DEFERRED |
| U4 | P7a, P7b and P7c accepted as "Not executed". No live test was run |
| U5 | A separate Fix 2 performance addendum. The 2.5-hour clean re-run was **not** made: no Stage 10 criterion requires a clean working tree (addendum §1) |
| U6 | The security summary updated with the latest bandit and pip-audit results, as a dated addendum. The P3 body is kept |
| U7 | `Makefile` stays UNVERIFIED under A11 (c). The evidence is the parity test plus a verified `tasks.ps1`. No new environment dependency |
| U8 | Issue 43 and the stale "uncommitted" references to Fix 2 corrected |

**Files written:**

| File | Change |
|---|---|
| `docs/reports/PERFORMANCE_ADDENDUM_FIX2.md` | New: the current §11.4 verdict (T1 MET, T2 MET, T6 pass), with provenance |
| `docs/reports/evidence/performance_summary_fix2.json` | Byte-identical copy of the git-ignored `var/bench/fix2/fix2_summary.json` (SHA-256 `341c9b1e…444646`) |
| `docs/reports/SECURITY_SUMMARY.md` | Dated addendum appended: bandit 16 of 16 documented (B311 `performance.py:92` new since P3; two locations moved); pip-audit 133 audited, 0 vulnerable |
| `docs/reports/evidence/bandit_benchmarks_20261208.json` | New: raw bandit output |
| `docs/reports/evidence/pip_audit_20261208.json` | New: raw pip-audit output |
| `docs/reports/evidence/pip_audit_20261208.meta.json` | New: its metadata |
| `docs/reports/STAGE_10_GATE_REVIEW.md` | Addendum 2 appended; the P8 body is unchanged |
| `docs/REVIEW_GATES_6_7_8.md` | §13 appended: the gate acceptance |
| `docs/reports/FIX2_SYNC_MEMORY.md` | The "uncommitted" provenance line corrected |
| `docs/adr/0027-…md` | Status set to committed |
| `docs/LIMITATIONS.md` | §2.35 and §2.36 updated |
| `docs/PROGRESS.md` | This section; the status line and table; the Fix 2 section; issues 6, 29, 31, 34, 41, 42 and 43 |

**Final checks on HEAD.** Raw logs are in a scratch directory outside the tree.

| Command | Result |
|---|---|
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 332 files already formatted |
| `uv run mypy --strict src tests scripts benchmarks` | Success, 274 source files |
| `uv run lint-imports` | 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date |
| `ROBOTS_INTEL__DATABASE__URL=<scratch sqlite> uv run alembic upgrade head` | 3 migrations to `65f9f365e9b2` |
| `uv run bandit -q -c pyproject.toml -r src` | exit 0, no issues |
| `uv run pytest --cov --cov-fail-under=85` | **3,555 passed, 0 failed, 3 skipped**; coverage 94.49% |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | 98% |
| `uv run pytest -m nocrawl` | 623 passed, 2 skipped |
| `uv run pytest -m "nocrawl and browser"` | 23 passed, 21 skipped (Camoufox, issue 19) |
| `uv run pytest tests/benchmarks -m "slow or not slow"` | 211 passed, 1 skipped |

**Not re-run:** `python -m benchmarks security`, because it writes a new `var/bench` directory.
Its P8 run passed 7/7, and bandit and pip-audit were re-run directly (see the addendum).

**Evidence integrity:**
- the untracked `docs/ISSUE_6_PROVIDER_RANGE_DESIGN.md` is unchanged and not staged;
- the P6 evidence is byte-identical to `ed369b1`;
- the 665 files under `var/bench/` have unchanged SHA-256 values.

**Status:** every Stage 10 criterion is met on HEAD. **Stage 10 acceptance is the user's
decision.** Stage 11 has not started.

---

### Stage 10 Fix 1 and Fix 2 — T1 and T2 (2026-12-08)

Both were investigated first (fixture only, scratch scripts outside the tree), then approved one at
a time.

**Fix 1, committed `c70bee2`.** `SqlAnalysisRepository.put_origin_projection` writes the four
projection tables with one bulk `insert()` each instead of one ORM object per row. Same rows,
same transaction. That write was 59% of a run's time.
- **Verified by:** `uv run pytest --cov --cov-fail-under=85`: 3,531 passed, 3 skipped, 94.40%;
  `domain/robots` 98%; nocrawl 623 passed; ruff, format, mypy --strict and lint-imports clean.
- **Benchmark:** `python -m benchmarks performance --evidence-dir var/bench/fix1`. Queued Mix A
  took 162.4, 159.6 and 161.2 s: **T1 MET**. T2 was still NOT MET (synchronous
  678,879,232–753,422,336 bytes).

**Fix 2, committed `e4c57b9` (ADR 0027).** `AnalyseRun` hands each origin to a consumer
once it is committed and keeps an `OriginSummary`, not the analysis. `retain_analyses=True` is the
opt-in. The CLI buffers its summary and spools its report (`ReportStream`), byte-identical to
before. `benchmarks/run_platform.py` runs as the CLI does.
- **Verified by:** `uv run pytest --cov --cov-fail-under=85`: 3,554 passed, 3 skipped, 94%;
  `domain/robots` 98%; `pytest -m nocrawl` 623 passed, 2 skipped; queued-run tests 12 passed;
  ruff, format, mypy --strict and lint-imports (4 contracts) clean.
- **Benchmark:** `python -m benchmarks performance --evidence-dir var/bench/fix2 --summary
  var/bench/fix2/fix2_summary.json`:
  - **T1 MET:** 163.7, 163.7, 165.2 s.
  - **T2 MET:** all 12 runs under 500,000,000 bytes; synchronous 155,484,160–158,871,552; highest
    191,995,904, queued.
  - **T6 pass.**
- **CLI `--output`, 1,000 Mix A** (scratch measurement): 5,510,934,528 bytes before, 184,795,136
  after.
- **Evidence:** `docs/reports/FIX2_SYNC_MEMORY.md`.

The gate review (`docs/reports/STAGE_10_GATE_REVIEW.md`) and the P6 evidence are historical and
**not** modified. Whether the gate can now pass is the user's decision: P7a–P7c are still NOT
EXECUTED, Gates 6–8 are formally unresolved, and issues 6 and 41 are OPEN. *(Superseded by "Stage
10 closure" above: the gates were accepted and P7 was accepted as "Not executed" on
2026-12-08.)*

---

### Stage 10 P6 — performance benchmark (2026-12-07)

Part of the continuous execution authorised on 2026-12-07. Started on `6e39b46`. No production
code, migration or dependency changed. Issues 6 and 41 stay OPEN; issue 43 found and proposed.

**What was built:**
- `benchmarks/performance.py` and `python -m benchmarks performance`: the A6 datasets (seed
  20261207; Mix A 600/300/100 by size band, Mix B 850 valid, 50 missing, 50 forbidden, 30
  server_error, 20 slow) on 1,000 distinct loopback hosts; 3 runs per path and mix; T1, T2, T6;
  4 exports. Each run's figures are written as it ends (`<run>.result.json`), and `--rerender`
  re-derives the verdicts and the report from a run's saved `summary.json`.
- `benchmarks/run_server.py` (uvicorn, `create_app(container=BenchmarkContainer)`, job worker on)
  and `benchmarks/run_export.py` (the `ExportRun` use case) as measured child processes.
- `benchmarks/fleet.py`: each request's completion time (`FleetRequest.done`), for the peak
  in-flight count. `benchmarks/isolation.py`: `benchmark_settings(run_worker=...)`.
- `tests/benchmarks/test_performance_report.py` (16 tests): datasets, overlap, T1, T2 over every
  run, T6 each failing on its own, the jobs check, and `rerender`.
- `docs/reports/PERFORMANCE.md`; `docs/reports/evidence/performance_summary.json`.

**How the run went.** A first full run was stopped by the user's pause after 6 of 12 runs; its
figures were held in memory and lost (its request logs and databases remain in `var/bench`). The
harness was changed to write each run's figures as it ends, and the benchmark was re-run from the
start (`var/bench/20261207T144709Z-performance`, commit `6e39b46` plus the uncommitted P6 files).
That run's harness judged T2 on the queued Mix A runs only and printed MET; A9 says "in each
run", so T2 was corrected to cover every run and the verdicts re-derived from the saved figures
(`python -m benchmarks performance --rerender var/bench/20261207T144709Z-performance --report
docs/reports/PERFORMANCE.md`). No figure changed; the report says so.

**Results** (all 12 runs: 1,000 manifest hosts, 1,000 requests, one per host, every one
`/robots.txt`, none unfinished):

| Path, mix | Times (3 runs) | Origins/s | Tree peak RSS (1 process each) | Outcome |
|---|---|---|---|---|
| queued A | 307.7, 287.7, 291.5 s | 3.2–3.5 | 196,579,328 / 199,311,360 / 197,804,032 B | 1,000 success |
| queued B | 265.6, 265.8, 264.3 s | 3.8 | 209,276,928 / 199,131,136 / 200,507,392 B | 870 success, 50 access_denied, 50 not_found, 30 server_error |
| synchronous A | 235.3, 241.7, 235.2 s | 4.1–4.3 | 761,950,208 / 761,679,872 / 762,621,952 B | 1,000 success |
| synchronous B | 240.8, 239.2, 244.9 s | 4.1–4.2 | 686,940,160 / 687,869,952 / 688,021,504 B | as queued B |

- **T1 NOT MET**; **T2 NOT MET** (synchronous path); **T6 pass** (peak in flight 1 for Mix A and 3
  for Mix B, at most 1 per host, 1,000 jobs each with 1 attempt and claims equal to requests).
- Exports from `queued-A-1`, each its own one-process tree: JSON 566,180,623 B in 119.2 s (peak
  135,741,440 B); CSV zip 12,804,393 B in 119.2 s; XLSX 41,802,841 B in 219.1 s; TXT 345,653 B in
  76.2 s. Validated after the run by reading the files: JSON 1,000 origins; the CSV zip's
  `origins.csv` 1,001 lines (header + 1,000) and 5 more tables; XLSX 7 worksheets; TXT 7,922 lines.

Gates: `ruff check .`, `ruff format --check .`, `mypy --strict src tests scripts benchmarks`
(272 files), `lint-imports` (4 kept), `pytest tests/benchmarks -m "slow or not slow"` 211 passed,
1 skipped; bandit over the P6 files: one finding, B311 in `performance.py` (seeded dataset),
documented in `BANDIT_EXCEPTIONS`. `git diff HEAD -- src migrations uv.lock pyproject.toml` empty.

---

### Stage 10 P5 — adapter benchmark (2026-12-07)

Part of the continuous execution authorised on 2026-12-07. Started on `b9ba1c6`. No production
code, migration or dependency changed. Issues 6 and 41 stay OPEN; issue 42 found and proposed.

**What was built:**
- `benchmarks/adapters.py` and `python -m benchmarks adapters`: the 13 fixture servers of
  `tests/fixtures/server.py` in the harness process; per adapter, 5 cold-start processes and one
  measured process (1 discarded warm-up pass, then 20 passes for HTTP and curl_cffi, 10 for
  Playwright), each a Job Object tree; install footprint; the R-10 `verdict`.
- `benchmarks/run_adapter.py`: one production adapter (`Container.all_adapters` through
  `BenchmarkContainer`), fetches paced at one start per 1.1 s on the host and never before a
  `Retry-After`; a rung that cannot launch is recorded with its exact error.
- `tests/benchmarks/test_adapter_benchmark.py` (11 tests): the verdict never says justified
  without measured value, gives none for a browser that did not run, and cites the figures.
- `docs/reports/ADAPTER_BENCHMARK.md`; `docs/reports/evidence/adapter_fetches.jsonl` and
  `adapter_trees.json`.

**Results** (`uv run python -m benchmarks adapters --report docs/reports/ADAPTER_BENCHMARK.md`,
5/5 checks pass):

| Adapter | n | Success | Median / p95 | CPU per fetch | Tree peak RSS | Cold start median | Footprint |
|---|---|---|---|---|---|---|---|
| http | 260 | 140 | 14.6 / 1514.2 ms | 29.7 ms | 120,897,536 B (1 process) | 5.03 s | 2.1 MB |
| curl_cffi | 260 | 120 | 7.2 / 1506.5 ms | 17.8 ms | 105,566,208 B (1 process) | 3.45 s | 4.7 MB |
| playwright | 130 | 70 | 112.5 / 1600.1 ms | 208.2 ms | NOT MEASURED (149 processes) | 4.08 s | 844.6 MB |
| camoufox | 0 | — | did not launch: `Adapter 'camoufox' is unavailable: Error: BrowserType.launch: spawn UNKNOWN` | — | — | — | 171.2 MB packages; binaries NOT MEASURED |

- Verdict: **Playwright not justified on this evidence** (cost measured; value not measured on
  fixtures; same outcome as HTTP on every scenario). Camoufox: no verdict.
- Outcome differences from HTTP: one — curl_cffi on `gzipped`: `oversize` (HTTP `success`),
  issue 42.
- A first full run had a defect in the harness's own verdict (it compared status *counts*, so
  10 passes looked different from 20); fixed in the harness and re-run. The reported run is the
  second one.
- R-10 left in `NOT_YET` (O10: the ledger change needs approval).

Gates: `ruff check .`, `ruff format --check .`, `mypy --strict` (benchmarks and tests),
`pytest tests/benchmarks -m "slow or not slow"`, bandit over the P5 files: 0 new findings.

---

### Stage 10 P4 — Cloudflare and provider validation (2026-12-07)

Part of the continuous execution of P3–P6 and P8 authorised on 2026-12-07. Started on `a306a1e`.
Issues 6 and 41 stay OPEN. No production code, migration or dependency changed.

**What was built:**
- `benchmarks/cloudflare.py` (new) and `python -m benchmarks cloudflare`: the A6 corpus builder,
  the offline pass (the production `classify_challenge` and `detect_providers`, on the sample
  observed as `diagnose_retrieval` observes an attempt), the full-ladder pass (`AnalyseRun`
  through `BenchmarkContainer`, HTTP, curl_cffi and Playwright enabled, default politeness), the
  three confusion matrices and the report.
- `benchmarks/corpus/diagnostics/` (new): 85 samples (7 challenge classes × 5, 8 provider sets
  × 5, 10 negatives) and `MANIFEST.json`, written 2026-12-07T12:44:51Z before the first run.
  `load_corpus` refuses a sample or label that no longer matches the manifest.
- `benchmarks/fleet.py`: two benchmark-only modes. `canned` serves a fixed status, headers and
  body for `/robots.txt` (framing headers and multi-line values refused); `drop` reads and logs
  the request and closes without answering — the positive control, so "no escalation after a
  refusal" cannot pass merely because nothing escalates.
- `tests/benchmarks/test_cloudflare_report.py` (new, 26 tests): the A6 design, the manifest
  refusing edits, cookie redaction, every hard check able to fail, the report listing
  misclassifications, the canned and drop modes.
- `docs/reports/CLOUDFLARE_VALIDATION.md`; `docs/reports/evidence/cloudflare_results.jsonl`.

**Results** (`uv run python -m benchmarks cloudflare --report docs/reports/CLOUDFLARE_VALIDATION.md`):

| Check / figure | Result |
|---|---|
| Hard checks | **8/8 pass**: 85 samples; all analysed; **0 attempts after a stop status** (28 samples stopped); positive control escalated http → curl_cffi → playwright; **0 provider `CONFIRMED`** offline and on the ladder; the fleet saw only `/robots.txt` |
| Challenge class (reported only) | 77/85 |
| Challenge detected yes/no | 84/85 |
| Provider | 79/85 |
| Ladder agrees with offline | 85/85 |
| Misclassifications | 14, listed in the report as findings; none fixed (A12). See LIMITATIONS §2.33. |
| Live observations | NOT EXECUTED (P7b not approved) |

Gates: `ruff check .`, `ruff format --check .` (317 files), `mypy --strict src tests scripts
benchmarks` (265 files), `lint-imports` (4 kept), `pytest tests/benchmarks -m "slow or not slow"`
(184 passed, 1 skipped: the non-Windows memory report), bandit on the new benchmark code: 0
issues. `git diff --stat HEAD -- src migrations uv.lock pyproject.toml`: empty.

---

### Stage 10 P3 — security summary (2026-12-07)

Authorised by the user on 2026-12-07 as part of one continuous execution of P3, P4, P5, P6 and
P8, one commit per phase, including the one approved online `pip-audit` run (A10). Started on
`77c56c1`. Issues 6 and 41 stay OPEN.

**What was built:**
- `benchmarks/security.py` (new) and `python -m benchmarks security`: runs the security test files
  with JUnit XML (default selection, plus `-m browser` for the browser adapter), maps 19 classes
  (12 §7.3.1 SSRF classes, 6 §8 items, the §N benchmark isolation) to named tests, runs bandit over
  `src` (as CI) and `benchmarks`, and reads the committed pip-audit output. It never runs
  pip-audit, so regenerating the report makes no network request.
- `tests/benchmarks/test_security_report.py` (new): every listed test exists; a failure is FAILED,
  a missing test is a GAP, all-skipped is SKIPPED; bandit findings need a reviewed exception.
- `docs/reports/SECURITY_SUMMARY.md`; `docs/reports/evidence/pip_audit.json` and
  `pip_audit.meta.json`. Evidence lives in `docs/reports/evidence/` because `.gitignore` ignores
  every `data/` directory (the plan's `docs/reports/data/` path is corrected in the benchmark plan).
- `benchmarks/__main__.py`: two asserts replaced by explicit `TypeError` checks (bandit B101).

**Results:**

| Check | Result |
|---|---|
| pip-audit (A10, once, online, 2026-12-07 11:11 UTC): `uv export --frozen … --no-emit-project --no-hashes`, then `pip-audit --strict --no-deps --disable-pip -r … -f json` | **133 packages, 0 known vulnerabilities**, exit 0; nothing installed |
| `uv run python -m benchmarks security --report docs/reports/SECURITY_SUMMARY.md` | **7/7 checks pass**; 662 security test cases passed, 0 failed, 0 skipped; **19/19 classes VERIFIED, 0 gaps** |
| bandit `src` (CI's command) | 0 issues, 27,137 lines |
| bandit `benchmarks` | 15 low/medium findings, each a reviewed exception in the report |

---

### Stage 10 P2 — no-crawl validation report (2026-12-07; committed as `77c56c1`)

Authorised by the user on 2026-12-07 (P2, P3, P4, P5, P6, P8, one phase at a time, each stopping
for review; P7a–P7c not authorised). Started on `master` at `6952380`. **Nothing committed. P3 not
started. Issues 6 and 41 stay OPEN.**

**What was built:**
- `tests/fixtures/request_log.py` (new): an opt-in pytest plugin, loaded only by name
  (`-p tests.fixtures.request_log --request-log PATH`). One JSON line per test: node id, adapter,
  markers, outcome, first line of any skip reason, and every request each `FixtureServer`
  received.
- `tests/fixtures/server.py`: `RequestLog.history` (never cleared, so a test that clears its log
  cannot hide earlier requests) and `SERVER_STARTED_HOOKS` (empty unless the plugin is loaded).
  No assertion changed.
- `benchmarks/nocrawl.py` (new) and `python -m benchmarks nocrawl`: runs `-m nocrawl` and
  `-m "nocrawl and browser"` with the plugin, classifies every path (root `/robots.txt`,
  non-root robots, sitemap, sub-resource, bait), separates the harness's own `urllib` requests,
  and writes the report and raw log.
- `tests/benchmarks/test_nocrawl_report.py` (new): the gate fails on any out-of-scope platform
  request, a harness request outside the listed self-check, a failed test, or a log with no
  platform request; skips stay skipped; the plugin is exercised end to end.
- `docs/reports/NO_CRAWL_VALIDATION.md` and `NO_CRAWL_VALIDATION.requests.jsonl` (generated).
- Docs: `benchmarks/README.md`, `CLAUDE.md`, `docs/LIMITATIONS.md` §2.31, execution plan,
  requirement matrix S10-3.

**Results:**

| Check | Result |
|---|---|
| `uv run python -m benchmarks nocrawl --report docs/reports/NO_CRAWL_VALIDATION.md` | **Gate PASSED**, 11/11 checks; 669 tests (646 passed, 23 skipped, 0 failed); platform requests: 117, all `/robots.txt`; bait, sitemap, sub-resource, non-root robots: **0**; harness self-check: 13 bait requests, attributed |
| Job `-m nocrawl` | 623 passed, 2 skipped, exit 0 |
| Job `-m "nocrawl and browser"` | 23 passed, 21 skipped (Camoufox "spawn UNKNOWN"), exit 0 |
| `uv run pytest --cov --cov-fail-under=85 -q` | **3456 passed, 3 skipped**; coverage 94.42%; exit 0 |
| Parser gate (95%) | exit 0 |
| ruff, format, mypy (261 files), lint-imports (4 kept), bandit (benchmarks) | clean |
| `git diff HEAD -- src migrations uv.lock` | empty |

**Not shown by this report:** Camoufox (21 skipped rows, issue 19); any live site (P7 NOT
EXECUTED). The report records "working tree clean: False" because it was generated before the P2
tooling was committed.

---

### Stage 10 P1 — benchmark foundation (2026-12-07; accepted by the user, uncommitted)

Authorised: the user's approval of the revised P0 register (`docs/STAGE_10_READINESS_REPORT.md`
§13) and "P1 only". Started on `master` at `b850b782900c905a85e4989f9c50bdf7f39ddbd7`. **Accepted by
the user on 2026-12-07 with the documented limitations. Not yet committed (commit awaits
explicit approval). P2 not started and not authorised. Issue 6 stays OPEN.** Still UNVERIFIED:
running the `Makefile`; Linux memory measurement. NOT MEASURED: browser process-tree RSS. Packaging
issue: open issue 41 (sdist includes `.import_linter_cache/`).

**What was built** (details: [ADR 0026](adr/0026-benchmark-harness-isolation-and-memory.md)):
- `benchmarks/`: `fleet.py` (loopback fleet from `127.0.1.1`, manifest of exact pairs),
  `isolation.py` (`FixtureOnlyGuard`, `BenchmarkContainer`, settings and input checks),
  `memory.py` (Windows Job Object, tree peak RSS only when `TotalProcesses == 1`), `timing.py`,
  `results.py`, `run_platform.py`, `smoke.py`, `__main__.py`.
- `tests/benchmarks/`: isolation (71), memory, timing/results, smoke (`slow`), task parity (14).
- `Makefile` (new) and `tasks.ps1`: all ten §12 commands (A11 option (c)).
- Config/docs: `pyproject.toml` (mypy files, isort first-party), CI mypy step, `CLAUDE.md`,
  `benchmarks/README.md`, `docs/LIMITATIONS.md` §2.8, §2.29, new §2.30.

**Results (this host, Windows 11, Python 3.12.4):**

| Check | Result |
|---|---|
| `uv run pytest --cov --cov-fail-under=85 -q` | **3427 passed, 3 skipped**, 92 deselected; coverage **94.42%**; exit 0 (15 min 58 s) |
| Parser gate `coverage report --include=*/domain/robots/* --fail-under=95` | **98%**, exit 0 |
| `tests/benchmarks` | 98 passed, 1 skipped (non-Windows report) |
| `./tasks.ps1 test-nocrawl` | 623 passed, 2 skipped |
| `./tasks.ps1 e2e` | 39 passed (Chromium dashboard included) |
| `./tasks.ps1 bench` (10 origins) | all 8 checks PASS; tree peak RSS **MEASURED 123,809,792 bytes**, `TotalProcesses` 1 |
| ruff, format, mypy (262 files), lint-imports (4 kept), OpenAPI, bandit (src, benchmarks) | clean |
| `setup`, `lint`, `typecheck`, `migrate` (scratch DB), `package` (offline, scratch dir), `run` (`/healthz` 200 on 8765) | ok |
| `git diff HEAD -- src migrations uv.lock tests/{fixtures,unit,integration,nocrawl,e2e,regression,live} tests/conftest.py` | **empty** |

The smoke run proves the harness and its safeguards; **it is not a performance figure** and does
not judge §8. **Not verified:** running the `Makefile` (`make` not installed; static parity test
only); Linux memory measurement (designed, reports NOT MEASURED).

---

### Stage 9 closing review (2026-12-07, on HEAD `200de55`)

The user asked for this review after approving the two commits below. **No code was changed.**
Only these docs were edited: this file, `docs/LIMITATIONS.md`, ADR 0024, ADR 0025 and
`docs/SESSION_RESUME_CHECKPOINT.md`. **Stage 10 has not started.**

**Commits checked:**
- **`3dc835a`**, "test(worker): make concurrency test deterministic"
  - It changes one file, `tests/integration/test_job_worker.py` (+70/−25).
  - `git show --name-only 3dc835a | grep -c '^src/'` returns 0, so no production code changed.
- **`200de55`**, "feat(dashboard): vendor htmx 2.0.11"
  - It changes the 18 approved files: 734 insertions, 91 deletions.
  - The committed `htmx.min.js` has SHA-384 `2OatzQy1…YmVjg` and contains `version:"2.0.11"`.
    The licence file starts "Zero-Clause BSD".
  - M1 is present: `_tab_nav.html` with `hx-swap-oob`, and `_tab_fragment.html` with `<title>`.
  - M2 is present: `middleware.py` `_login_redirect`, a 204 with `HX-Redirect`.
- `git diff 992ad5b 200de55 --stat` over `src/robots_intel/{domain,application,infrastructure}` is
  empty: neither commit touched those layers.
- Neither commit contains PROGRESS, LIMITATIONS, ADR 0021, the review notes, the 9b plan or the
  checkpoint.

**Validation, commands run on `200de55`** (with this review's doc edits in the working tree):

| Command | Result |
|---|---|
| `uv run pytest --cov --cov-fail-under=85 -q -p no:cacheprovider` | **3315 passed, 0 failed, 2 skipped**, 92 deselected, 24 subtests; 824 s; **94.39%** |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | 98% |
| Module coverage | `job_worker.py` 99%, `queued_run.py` 92%, `export_run.py` 93%, `reporting/exports.py` 91%, `api/middleware.py` 94%, `dashboard/routes.py` 88% |
| `test_dashboard_htmx.py`, `test_dashboard_pages.py`, `test_dashboard.py` | 60 passed |
| `pytest tests/integration tests/unit -k "api or auth or middleware or job or queue or export or migration or alembic"` | 194 passed, 24 subtests (the schemathesis fuzz included) |
| `uv run pytest -m "browser and nocrawl" -v tests/e2e/test_dashboard_browser.py` | `[htmx]` PASSED, `[no-javascript]` PASSED |
| `uv run pytest -m nocrawl` | 623 passed, 2 skipped (both skips are static-scan exemptions) |
| `uv run pytest -m "nocrawl and browser" -rs` | 23 passed, 21 skipped (each one Camoufox `spawn UNKNOWN`, §2.3) |
| `tests/integration/test_migrations.py` | 6 passed |
| `alembic upgrade head` on an empty scratch DB | three migrations; `current` = `65f9f365e9b2 (head)` |
| ruff check / ruff format --check | clean / 286 files formatted |
| `uv run mypy --strict src tests scripts` | no issues in 243 source files |
| `uv run lint-imports` | 4 kept, 0 broken |
| `export_openapi.py --check` / `export_report_schema.py --check` | both up to date |
| `uv run bandit -q -c pyproject.toml -r src` | exit 0 |
| `pip-audit` | **not run** (online database; CI runs it, and CI has never run) |

**Stage 9 deliverables, reassessed against the brief:**

- **API (§7.8).** The OpenAPI file lists runs (create, get, list, cancel, resume), input upload
  and validate, origins, attempts, analysis, bots, warnings, raw download, history and diff,
  reanalyse, exports and download, adapters, `/healthz`, `/readyz` and `/metrics`. Auth is the
  API key (ADR 0005 and 0022), compared with `secrets.compare_digest`.
  - Gap: rules are served inside `/analysis`, not as their own route.
  - Gap: `AttemptOut` and `GroupOut` still omit what issues 15, 16 and 18 list.
- **Jobs and the worker.** The DB-backed queue has leases and an idempotency key (ADR 0004 and
  0021). Concurrency is bounded and now proved deterministically (issue 40). Queued runs refuse
  discovery, variants and history with a 422 (issue 38). Only one process is supported
  (issue 39).
- **Exports (§7.7).** JSON with a committed schema, CSV in a zip, XLSX and TXT, each recorded as
  an export record.
  - Built inside the request; not streamed for large runs (§2.26).
- **Dashboard (§7.9).** All the brief's pages and the 15 tabs exist. HTMX 2.0.11 handles polling,
  tabs, exports and health, and every page has a plain-HTML fallback. Both are proved in Chromium
  with JavaScript on and off.
  - Gap: the results table cannot be sorted (§2.27).
- **Security controls.**
  - CSP `script-src 'self'` with no `unsafe-*`, plus `nosniff`, `DENY` framing, a same-origin
    referrer policy and `no-store`.
  - The `ri_session` cookie is HttpOnly, `SameSite=Strict`, with path `/dashboard`.
  - CSRF uses a double-submit token plus an Origin check.
  - HTMX: SRI, `selfRequestsOnly`, no eval and no script tags.
  - Gaps: no login attempt limit; `Secure` is not set behind a TLS-terminating proxy (§2.27).
- **No-crawl.** 623 no-crawl tests pass. The E2E asserts the fixture server saw only
  `/robots.txt`.
- **Migrations.** Three migrations, reversible (the Gate 9 down/up run); head is `65f9f365e9b2`.
- **Docs and ADRs.**
  - ADR 0021–0024 stay "proposed, awaiting review": the user has not formally accepted them.
  - ADR 0025 is recorded as implemented and committed.
  - The Gate 9 decision text below ("HTMX is not vendored") is kept as it was recorded; it was
    superseded by `200de55`.

**Outstanding issues, classified** (numbers from "Open issues" below; nothing is closed without a
recorded command):

| Class | Issues |
|---|---|
| Resolved | 1, 4, 11, 14 (checked in this review), 23, 24, 25, 30 (API coverage), 33, 35, 36, 40 (`3dc835a`) |
| Open | 6 (provider IP-range lists: port only, found in this review), 12 and 21 (CI never ran; no remote), 15, 16, 18 (API projection gaps), 19 (Camoufox never launched in normal config), 31 (bot catalogue unverified), 34 (Content-Signal `use`, awaiting approval), 37 (diagnostic hang, not reproduced) |
| Mitigated | 13 (claimed in rounds; not seen again), 26 (breaker wired on the queued path only), 27 (concurrency settings live on the queued path only), 28 (aiosqlite thread exception: guard added, culprit unknown) |
| Deferred to Stage 10 | 29 (a live archive run), 32 (rule-analysis speed on real large files), R-10 (adapter benchmark); performance targets (§2.8) |
| Accepted limitation | 17 (fixture-server setup time), 20 (browser measurement gaps), 22 (Chromium only), 38 (queued path refuses discovery and history: 422), 39 (process-local rate limiter and breaker: one process only) |
| Historical record, no action | 2, 3, 5, 7, 8, 9, 10 |

**Recommendation:** Stage 9 meets its brief gate. The brief asks for API contract tests, a
Playwright E2E of the whole dashboard workflow, and validated exports, and all are shown above.
It is recommended for acceptance **with the limitations above**. Two findings of this review need
the user's decision:
- issue 6 is a Stage 6 gap, not a Stage 9 one;
- §2.29 lists brief items that belong to Stages 10 and 11.

**Decision: Stage 9 ACCEPTED (the user, 2026-12-07).** The user's words: "I accept Stage 9 with
the limitations and outstanding issues documented in the Stage 9 closure report." They also
decided:

- Every outstanding issue keeps the status in the table above. None is marked done by this
  acceptance.
- **Issue 6 (provider IP-range lists) stays OPEN.** It is a Stage 6 requirement that was missed,
  and it needs its own design decision and ADR before anything is implemented.
- The deferred Stage 10 requirements and dependencies stay documented (`docs/LIMITATIONS.md`
  §2.8, §2.29).
- Historical test results and review notes are kept as they were recorded.
- Commits `3dc835a` and `200de55` are not to be modified.
- **Stage 10 is not started**, and it needs the user's explicit approval.

### After Gate 9 — HTMX 2.0.11 vendored (2026-12-07; uncommitted when written, committed as `200de55`)

The user approved this as a small, isolated change, and asked for nothing to be committed before
their review. It is not Stage 10. Details are in [ADR 0025](adr/0025-vendored-htmx.md).

**The file and how it was checked:**

- The file is `htmx.org` **2.0.11** `dist/htmx.min.js`, 52,182 bytes.
- It came from the npm registry tarball `htmx.org-2.0.11.tgz`. The tarball matches the registry's
  published `sha512-Thx/Wtpe…tamA==`.
- The file's SHA-384 is `2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg`. That is the
  value htmx.org publishes, and it was checked with both `openssl` and `hashlib` before copying.
- The value in the first instruction, `H5Srcfyg…`, did not match, so nothing was vendored against it.
  The user then approved the published value.
- The licence is 0BSD, vendored as `static/htmx.LICENSE.txt`.

**What changed:**

- `routes.py`:
  - `HTMX_VERSION` and `HTMX_SHA384`; the script tag carries it as `integrity`;
  - `error_page` answers an HTMX request with `HX-Retarget/HX-Reselect: main`;
  - a progress poll for a closed run answers with `HX-Refresh: true`.
- `base.html` sets the stricter `htmx-config`: `historyCacheSize: 0`, `refreshOnHistoryMiss`, and
  `responseHandling` that shows 4xx and 5xx responses.
- `run.html` keeps the meta refresh inside `<noscript>`.
- `exports.html` (`#export-panel`) and `system.html` (`#health`) get `hx-post` and `hx-select`.
- The CSP and every other security header are unchanged.

| Command | Result |
|---|---|
| `uv run pytest tests/integration/test_dashboard_htmx.py tests/integration/test_dashboard_pages.py tests/integration/test_dashboard.py` | 57 passed. The new HTMX file checks: the file's hash and version; the licence; served locally and secured; SRI and config; polling and `HX-Refresh`; 15 tab fragments and their pushed URLs; HTMX POST with a missing or wrong token, another origin, or `null` → 403 and no export; the 422 inside the panel; the health check; the no-file fallback. |
| `uv run pytest -m "browser and nocrawl" tests/e2e/test_dashboard_browser.py` | 2 passed (the `htmx` and `no-javascript` runs), then 3 more runs of 2 passed each |
| `uv run pytest --cov --cov-fail-under=85 -q -p no:cacheprovider` | **3312 passed, 2 skipped, 92 deselected** in 586 s; **94.36%**; `dashboard/routes.py` 88% |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | 98% |
| `uv run pytest -m nocrawl` | 623 passed, 2 skipped |
| `uv run pytest -m "nocrawl and browser"` | 23 passed, 21 skipped (all 21: Camoufox `spawn UNKNOWN`) |
| `uv run mypy --strict src tests scripts` | no issues in 243 source files |
| `uv run ruff check .` / `ruff format --check .` | clean |
| `uv run lint-imports` | 4 kept, 0 broken |
| `scripts/export_openapi.py --check` / `scripts/export_report_schema.py --check` | up to date |
| `uv run bandit -q -c pyproject.toml -r src` | exit 0 |

The Chromium `htmx` run checks the following:

- the run finishes with no reload by the test;
- HTMX made the progress polls, all 15 tab swaps and the 4 export POSTs;
- Back returns to the previous tab;
- there are no CSP or integrity errors, no dialog, and no request off the origin;
- the fixture server received only `/robots.txt`.

The `no-javascript` run does the same workflow, and HTMX makes no request.

#### Review findings M1, M2, L2, L3 and L4 fixed (2026-12-07; uncommitted when written, committed in `200de55`)

**M1, stale tab bar and title.**
- *Cause:* the tab bar was outside `#tab-panel`, the only thing HTMX swapped, and the fragment had
  no `<title>`.
- *Fix:* the bar moved into `templates/_tab_nav.html` (`id="tab-nav"`). The tab fragment
  (`_tab_fragment.html`) now returns the panel, the bar with `hx-swap-oob="true"`, and a top-level
  `<title>`.

**M2, login page inside a fragment.**
- *Cause:* `RequestContextMiddleware` answered every request without a session with a 303. The XHR
  followed it, and HTMX swapped the login page into the fragment's slot.
- *Fix:* `_login_redirect` answers `HX-Request: true` with a 204 and
  `HX-Redirect: /dashboard/login`, with an empty body. Other requests still get the 303. The session
  check itself is unchanged.

**L2, L3, L4.**
- L2: the HTMX entry in `LIMITATIONS.md` §2.27 now lists the negative-SRI gap, the advisory and
  `pip-audit` gap, and every plain page load.
- L3: ADR 0024 §7 no longer says the meta refresh is dropped.
- L4: `test_an_active_run_reloads_without_htmx_…` is renamed `…_without_javascript_…`.

| Command | Result |
|---|---|
| `uv run pytest tests/integration/test_dashboard_htmx.py` | 11 passed. The tab check now covers, for all 15 tabs, one tab bar, `aria-current` and `current` on the selected tab only, the swapped title equal to the page title, and the no-JS page. The new `test_an_expired_session_sends_htmx_to_the_login_page` sends HTMX progress, tab and POST requests with no session and with a forged session; each gets a 204 + `HX-Redirect` with an empty body and creates no export. The same requests without HTMX still get the 303, and the login page stays open. |
| dashboard and auth integration tests (`-k "dashboard or middleware or auth"`) | 69 passed |
| `uv run pytest -m "browser and nocrawl" tests/e2e/test_dashboard_browser.py` | 2 passed (`htmx`, `no-javascript`). Each run checks the address bar, panel, single tab bar, `aria-current`, `.current` and title for all 15 tabs, then Back and Forward. It then clears `ri_session` and clicks a tab: the browser lands on the login page as a whole page, with no tab panel. It signs in again and continues. |
| Mutation check | Swapping `_tab.html` back in failed the `htmx` E2E on `aria-current`. Disabling the HTMX branch of `_login_redirect` failed it by timeout: the browser never reached the login page. Both files were restored byte for byte (`cmp`). |
| `uv run pytest --cov --cov-fail-under=85 -q -p no:cacheprovider` | **1 failed, 3314 passed, 2 skipped**; 94.39%. The failure is `test_job_worker.py::test_no_more_than_the_configured_number_of_jobs_run_at_once`, which saw a peak concurrency of 1, not 2. This change touches neither that test nor the job worker. Run alone 5 times, its file passed 12/12 each time. It is a timing flake under load (20 ms sleeps); not fixed here, because it is out of scope. |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | 98% |
| `uv run pytest -m nocrawl` | 623 passed, 2 skipped |
| `uv run pytest -m "nocrawl and browser"` | 23 passed, 21 skipped (all Camoufox `spawn UNKNOWN`) |
| mypy --strict, ruff, format, lint-imports, bandit, OpenAPI check | clean / 4 kept / exit 0 / up to date |

#### Pre-commit validation of the HTMX change (2026-12-07; uncommitted when written, committed in `200de55`)

| Command | Result |
|---|---|
| M1/M2 targeted tests (`test_tabs_swap…`, `test_an_expired_session…`, `test_without_the_file…`) | 3 passed |
| `test_dashboard_htmx.py` + `test_dashboard_pages.py` + `test_dashboard.py` | 60 passed |
| `uv run pytest -m "browser and nocrawl" tests/e2e/test_dashboard_browser.py -v` | `[htmx]` PASSED, `[no-javascript]` PASSED |
| `uv run pytest -m nocrawl` | 623 passed, 2 skipped |
| `uv run pytest -m "nocrawl and browser"` | 23 passed, 21 skipped (all Camoufox `spawn UNKNOWN`) |
| `uv run pytest --cov --cov-fail-under=85 -q -p no:cacheprovider` | **1 failed, 3314 passed, 2 skipped**; 94.39%. The failure is the timing-sensitive job-worker test (open issue 40), not related to HTMX. |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | 98% |
| ruff, format, mypy --strict (243 files), lint-imports (4 kept), OpenAPI and report-schema checks, bandit | clean / up to date / exit 0 |
| HTMX advisories (GitHub Advisory DB API, OSV API, the htmx security page, CHANGELOG, npm registry) | none for `htmx.org`; the control queries worked. See ADR 0025, "Security advisories". |

The results above are kept as they were recorded. *Later the same day:* issue 40 was fixed in
the test only, and the full suite then ran **3315 passed, 0 failed, 2 skipped** (94.36%). The
user approved both changes, and they were committed separately: `3dc835a` "test(worker): make
concurrency test deterministic" (one file) and `200de55` "feat(dashboard): vendor htmx 2.0.11"
(18 files: 734 insertions, 91 deletions). The Stage 9 docs, ADR 0021 and the review notes stayed
out of both commits.

### Stage 9e — end-to-end validation and Gate 9 (2026-12-07, committed `992ad5b`)

- `tests/e2e/test_dashboard_browser.py` (marked `browser`, `nocrawl`, `slow`) runs the real stack in
  Chromium, on loopback only:
  - a SQLite database migrated with Alembic;
  - the app under uvicorn with its lifespan worker;
  - the fixture server serving a hostile robots.txt (`<script>`, `onerror`, `javascript:` sitemap,
    an unknown directive, a typo).

  The flow: sign in (a wrong key is refused first), then paste, review, Start, wait for completion,
  filter, open all 15 tabs, export and download each of JSON, CSV-zip, XLSX and TXT, check system
  health, and sign out.

  Route interception aborts any request off the app's origin. The test asserts:
  - no request left the origin;
  - no dialog opened;
  - no CSP console error;
  - the fixture server saw only `/robots.txt`, and nothing before Start.

  Screenshots are written to `var/screenshots/` (git-ignored): real captures of this run.
- The test found a defect in 9d: under `Referrer-Policy: no-referrer`, Chromium's `Origin: null`
  was refused by the CSRF check. It was fixed before the 9d commit (ADR 0024 §4).
- Bandit (CI's `uv run bandit -q -c pyproject.toml -r src`) was failing. The five findings and
  their fixes:
  - four `assert isinstance` in the 9b `errors.py` handlers — replaced by `TypeError`;
  - one assert in the 6d `browser_selftest.py` — replaced by `RuntimeError`;
  - B104 on a placeholder `0.0.0.0` in the 6e `ip_intel.py` — marked `nosec B104`; it is only
    parsed, never bound.

  Bandit now exits 0.
- `pip-audit` was **not run**: it queries an online vulnerability database, and this session made
  no outbound requests beyond loopback.

#### Gate 9 — commands run (2026-12-07, this host, working tree before the 9e commit)

| Command | Result |
|---|---|
| `uv run pytest -q -p no:cacheprovider --cov --cov-fail-under=85` | **3303 passed, 2 skipped, 91 deselected**, 24 subtests, 552s; **94.35%** |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | **97.95%** |
| interfaces + reporting + export use case (`coverage report --include=...`) | 92.89% |
| `uv run pytest -m nocrawl` | 623 passed, 2 skipped |
| `uv run pytest -m "nocrawl and browser" -rs` | **22 passed** (Chromium, the dashboard E2E included), 21 skipped, every skip Camoufox `spawn UNKNOWN` (§2.3) |
| `tests/e2e/test_dashboard_browser.py` alone | 1 passed: no request off origin, no dialog, no CSP error, fixture saw only `/robots.txt`, 4 formats downloaded |
| `tests/integration/test_migrations.py` | 6 passed |
| `alembic upgrade head` → `downgrade base` → `upgrade head` (scratch DB) | three migrations down and up again; `current` = `65f9f365e9b2 (head)` |
| `uv run mypy --strict src tests scripts` | Success: no issues found in 242 source files |
| `uv run ruff check .` / `ruff format --check .` | clean / 283 files formatted |
| `uv run lint-imports` | 4 kept, 0 broken |
| `scripts/export_openapi.py --check` / `scripts/export_report_schema.py --check` | both up to date |
| `uv run bandit -q -c pyproject.toml -r src` | exit 0 (exit 1 before the fixes above) |
| `pip-audit` | **not run** (online database; see above) |

**Gate 9 decision: READY FOR STAGE 10, with accepted limitations.** The limitations are in
`docs/LIMITATIONS.md` §2.24–§2.28: HTMX is not vendored; the queued path refuses discovery,
variants and history (issue 38); one process only (issue 39); large-run performance is unmeasured;
`pip-audit` was not run. Stage 10 has not been started.

### Stage 9d — the dashboard (2026-12-07, committed `a0457e9`)

[ADR 0024](adr/0024-the-dashboard.md), building on [ADR 0006](adr/0006-dashboard-jinja2-htmx.md).

- `interfaces/dashboard/` — `routes.py` (`/dashboard/...`, not in OpenAPI), `views.py` (selects
  fields from the API's response models; no logic), `security.py` (CSRF and cookies),
  `templates/` (19 pages and fragments plus the 15 tab templates) and `static/app.css`.
- Pages:
  - Overview — runs, readiness, worker;
  - New analysis — paste or upload, parser profile, probe paths, the four queued-run-refused
    options with the reason, the adapter ladder;
  - Review — accepted, duplicates, rejected, refused options; Start is disabled while anything is
    refused;
  - Run — progress, cancel/resume, results filtered by policy status, indicated provider and one
    bot's verdict (the bot is required), rejected rows;
  - Per-origin — the 15 tabs, each also served as a fragment;
  - Exports — create, list, download;
  - System health — DB, schema, worker, Master Agent, ladder, the four adapters, an explicit
    browser health check.
- Shared with the API rather than copied:
  - `presenters.snapshot_out` and `history_diff_out` (moved out of `app.py`);
  - `api/downloads.py` `find_export_file`, used by both download routes.
- Security:
  - the middleware adds `DASHBOARD_HEADERS` (CSP, `nosniff`, `X-Frame-Options: DENY`,
    `no-store`, `Referrer-Policy: same-origin`) to every `/dashboard` response;
  - every POST requires the double-submit CSRF token and a matching `Origin` (`null` refused);
  - the login sets `ri_session` = HMAC of the key (`HttpOnly`, `SameSite=Strict`,
    path `/dashboard`).
- **Found by the Chromium test (9e):** under ADR 0006's `Referrer-Policy: no-referrer`, Chromium
  sends `Origin: null` on a form POST, so the dashboard's own login was refused as cross-site. The
  policy is now `same-origin`; the integration suite asserts `Origin: null` is refused (ADR 0024 §4).
- HTMX is **not vendored** (it needs a download, which needs permission). The pages work without
  it; the HTMX attributes are tested with a stand-in file (`docs/LIMITATIONS.md` §2.27).

#### Gate 9d — commands run (2026-12-07, this host, working tree)

| Command | Result |
|---|---|
| `uv run mypy --strict src tests scripts` | Success: no issues found in 242 source files |
| `uv run ruff check .` / `ruff format --check .` | clean |
| `uv run lint-imports` | 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date (dashboard routes are excluded from the schema) |
| `tests/integration/test_dashboard.py` + `test_dashboard_pages.py` | 48 passed (workflow input→review→start→run→15 tabs→export→download; hostile robots.txt inert in every tab; CSRF missing/wrong/cross-origin/`null` refused; unsupported options refused before and at Start; upload never starts a run; filters checked; login cookie strict and not the key; HTMX attributes with a stand-in file; history diff); `routes.py` 87% |
| `uv run pytest -q -p no:cacheprovider --cov --cov-fail-under=85` | **3303 passed, 2 skipped, 90 deselected** in 595s; **93.77%** (run before the referrer fix; the 148 dashboard/API/export/history tests were re-run after it: 148 passed) |

### Stage 9c — exports (2026-12-07, committed `7b6b322`)

[ADR 0023](adr/0023-exports.md).

- `application/use_cases/export_run.py` `ExportRun` streams origins from
  `StoredResults.iter_origins` (200 rows a page, one rebuilt origin at a time) into a
  `ReportWriter`, then records an `ExportRecord` (existing `exports` table, no migration).
- `infrastructure/reporting/exports.py` has four writers:
  - **JSON** — the CLI report, streamed, with the `run` block last;
  - **CSV** — a ZIP of origins, rules, bot_policies, warnings, findings, directives (and history
    when asked) plus a README;
  - **XLSX** — Summary, Origins, Bot Matrix, Rules, Warnings, Diagnostics, History; frozen `A2`
    and an autofilter on every sheet;
  - **TXT** — a human summary.

  Each writes to a temporary file and renames it only on success.
- Columns are defined once in `infrastructure/reporting/tables.py`.
- Untrusted text is defused: CSV cells a spreadsheet would run get a `'` prefix; XLSX text is
  always a string type, never a formula; XML-illegal characters become U+FFFD; over-long cells
  are cut and say so.
- `docs/api/report.schema.json` is generated from `report_schema.py` (enums from the domain) and
  committed. The `$id` is a URN, because the no-crawl harness caught a URL literal in the first
  draft. `scripts/export_report_schema.py --check` checks it.
- Routes:
  - `POST /runs/{id}/exports` now returns **201** (the export is complete when the request
    answers);
  - `GET /runs/{id}/exports`;
  - new `GET /runs/{id}/exports/{export_id}/download` (`FileResponse`, attachment, `nosniff`).
    The path must resolve inside `analysis.export_dir`, otherwise 410 `export_file_missing`.
- New setting: `analysis.export_dir`, default `var/exports` (already git-ignored).

#### Gate 9c — commands run (2026-12-07, this host, working tree)

| Command | Result |
|---|---|
| `uv run mypy --strict src tests scripts` | Success: no issues found in 235 source files |
| `uv run ruff check .` / `ruff format --check .` | clean |
| `uv run python scripts/export_openapi.py --check` / `export_report_schema.py --check` | both up to date |
| `tests/integration/test_exports.py` | 8 passed — JSON validated against the committed schema and compared with `/analysis`; the CLI report validated too; CSV tables and defused formulas from a hostile robots.txt; XLSX sheet order, frozen headers, autofilters, zero formula cells; TXT; diagnostics exclusion recorded; an unreadable origin exported as `unknown`; 404/422/410 problems; the fixture log unchanged by exporting |
| `tests/unit/test_export_cells.py` | 18 passed |
| first full run (`pytest --cov`) | 1 failed, 3237 passed: `test_tree_contains_no_crawler` flagged the schema's `$id`/`$schema` URLs; fixed by using a URN, not by widening the allow-list |
| `uv run pytest -q -p no:cacheprovider --cov --cov-fail-under=85` (after the fix) | **3239 passed, 2 skipped, 90 deselected** in 567s; total 90.24%. Stage 9d's first drafts (`interfaces/dashboard/*`, `interfaces/api/downloads.py`, not yet imported) were written into the tree during the run and count at 0% |
| `uv run coverage report --precision=2 --omit="*/interfaces/dashboard/*,*/interfaces/api/downloads.py"` | **94.58%** — the 9c tree alone |
| 9c modules (`exports.py`, `tables.py`, `report_schema.py`, `export_run.py`, `app.py`) | 93.70% together (exports 91%, tables 85%, app 98%, report_schema 100%) |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | 98% |
| `uv run pytest -q -p no:cacheprovider -m nocrawl` | 623 passed, 2 skipped |
| `uv run lint-imports` | 4 kept, 0 broken |

Not measured: export memory and time on a large run (Stage 10, `docs/LIMITATIONS.md` §2.8).

### Stage 9b — the authenticated API (2026-12-07, committed `e2ddcf3`)

Authorised by the user's "Full Stage 9 Implementation" message, with five decisions:
reject unsupported queued-run options; run the worker in the API lifespan; require `bot` with
`bot_verdict`; keep upload and run creation separate; issue 39 stays open. Recorded in
[ADR 0022](adr/0022-the-authenticated-api.md).

**What was built:**

- `interfaces/api/middleware.py` — one pure ASGI middleware:
  - request IDs (validated or generated, echoed, logged, in every problem);
  - API-key enforcement before routing (ADR 0005), with an HMAC dashboard session cookie;
  - the body cap;
  - a last-resort 500.
- `server.api_key` is a `SecretStr`.
- `interfaces/api/errors.py` — problem+json on every error path. A 422 names the failing fields
  and never echoes the value.
- Every Stage 3 route is implemented except the exports (Stage 9c), which answer a 501 naming
  9c. The routes are thin and delegate to new use cases below HTTP:
  - `run_control.py` — `ValidateInputs`, `StartRun`, `CancelRun`, `ResumeRun`,
    `unsupported_options`;
  - `stored_results.py` — the rebuilt read model, no request;
  - `reanalyse_origin.py`;
  - `adapter_status.py`.
- `interfaces/api/presenters.py` — pure mapping.
- `infrastructure/inputs/upload.py` — TXT, CSV, XLSX, YAML and JSON, with:
  - size, row, extension and MIME checks;
  - `.xlsm`/`vbaProject.bin` refused;
  - a zip-bomb guard;
  - no formula evaluation;
  - `yaml.safe_load` and a depth cap.
- Run counts (`completed_count`, `failed_count`) and the indicated provider are now stored.
  `requeue_run` makes resume possible.
- The job worker runs in the API lifespan when `server.run_worker` (default true), only against a
  migrated database, and is drained on shutdown.

**Coverage measurement fixed (issue 30):** `pyproject.toml` `[tool.coverage.run]` now has
`concurrency = ["greenlet", "thread"]`. Under SQLAlchemy's async greenlets, coverage had been
missing every line after an awaited database call. `test_api_runs.py` alone took `app.py` from
59% to 74%. No threshold changed; the numbers are now truthful.

#### Gate 9b — commands run (2026-12-07, this host, working tree)

| Command | Result |
|---|---|
| `uv run mypy --strict src tests scripts` | Success: no issues found in 228 source files |
| `uv run ruff check .` / `uv run ruff format --check .` | All checks passed / 266 files already formatted |
| `uv run lint-imports` | Contracts: 4 kept, 0 broken |
| `uv run pytest --cov --cov-fail-under=85` (greenlet concurrency) | 3196 passed, 2 skipped, 90 deselected, 23 subtests passed; 94.72% |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | 98% |
| 9b modules (`interfaces/api/*`, `infrastructure/inputs/*`, the four new use cases) | 95% combined |
| `uv run pytest -m nocrawl` | 591 passed, 2 skipped |
| `uv run python scripts/export_openapi.py --check` | up to date (regenerated: bearer scheme, `UploadIn`, optional `content_validity`) |
| `tests/integration/test_api_runs.py` | 13 passed: full lifecycle, filters, refused options, cancel/resume, 404/400/405/422 problems, uploads in five formats, unsafe uploads, row and body limits. The fixture server log is asserted at every step: only `/robots.txt`, only from the worker |
| `tests/integration/test_api_security.py` | 37 passed: 401 on 16 protected routes, 7 bad-header cases, health open, dashboard redirect, key never in a response/stdout/stderr, request-ID rules, 500 without traceback |
| `tests/integration/test_api_fuzz.py` (schemathesis 4.35, 15 examples per operation) | passed, 23 operations: no 5xx except the documented 501 (exports) and 503 (`/readyz` on an unmigrated DB); sockets off loopback and every adapter `fetch` patched to fail |
| `tests/unit/test_run_control.py` | 21 passed |

Not run for 9b: the `browser` and `camoufox` marked suites (no browser code changed), and
`alembic upgrade head` (no migration in 9b).

#### Contract changes, deliberate

- `AnalysisOut.content_validity` is now optional: "no body received" has no truthful validity.
- `GET /runs/{id}/origins` gains `bot`; its `policy_status`, `provider` and `bot_verdict`
  parameters are now enums.
- The upload body is the `UploadIn` form model (`extra="forbid"`).
- The bearer scheme is declared.
- New problem codes include:
  - `bot_required`, `invalid_cursor`, `run_not_found`, `origin_not_found`, `raw_document_not_found`;
  - `option_not_supported_on_queued_run`, `run_state_conflict`;
  - `unsupported_upload_type`, `unreadable_upload`;
  - `auth_missing`, `auth_malformed`, `auth_invalid`.
- `test_api_contract.py::test_unimplemented_routes_answer_501_not_500` now targets the exports
  route, the only one still unbuilt.
- `test_operational_routes.py`:
  - the API-only readiness test sets `run_worker=false`;
  - two worker tests were added;
  - the lifespan test now disposes the injected container it owns (the lifespan reads its
    schema).

### Stage 9a — projection tables, job worker and queued run (2026-12-06, code in `97e2e21`)

Authorised for 9a only. Decisions: [ADR 0021](adr/0021-analysis-projections-and-the-queued-run.md)
(proposed). No new dependency. Nothing here adds a request type: each queued origin goes through
the same `AnalyseOrigin` (SSRF guard, redirect validation, allow-lists, rate limiter, ladder).
Camoufox stays disabled for real hosts.

| # | Task | Verified by |
|---|---|---|
| 9a.1 | **Issue 28 investigated** before the worker. aiosqlite runs each connection on its own non-daemon thread `(_connection_worker_thread)`; it raises only when it completes a future whose event loop has closed, i.e. a connection outlived its test's loop. A connection left open also keeps the process alive at exit. Scratch leak detectors over the full suite found 0 open connections at teardown, 0 collected unclosed, 0 stops on a closed loop, 0 thread exceptions. Added the autouse guard `no_aiosqlite_connection_outlives_its_test` (`tests/conftest.py`): any new leak fails the leaking test by name. Positive control: a deliberately leaking scratch test was caught and hung the process at exit, the symptom expected; the probe was removed. | full suite with the guard → 3057 passed (before the worker); final run below. **Not resolved:** the original 2026-12-05 culprit was not found (see issue 28, issue 37) |
| 9a.2 | **Matcher reference property test defect** found while running the suite: Hypothesis found `'$?'`, a test-construction bug (path built before stripping `$`), not a matcher bug. Fixed the order and pinned `@example("$?")`. | `uv run pytest tests/unit/test_matcher_reference.py -q` passes |
| 9a.3 | **Analysis projection tables** `origin_groups`, `origin_rules`, `origin_bot_policies`, `origin_findings` (each with `analysis_profile`), written in the origin's transaction by `project_analysis`; replace, never patch; no projection for an unreadable file; `origins_with_bot_verdict`. Migration `65f9f365e9b2` revises `a1887e87c5b6`. | `tests/integration/test_analysis_projection.py` 5 passed (incl. only `/robots.txt` fetched); `test_migrations.py` incl. `test_the_analysis_projection_migration_steps_down_and_up_again`; scratch DB: `alembic upgrade head` → `65f9f365e9b2`, `downgrade -1` → `a1887e87c5b6`, `upgrade head`, `downgrade base` → empty |
| 9a.4 | **Job worker** (`job_worker.py`): lease + heartbeat, lost lease records nothing, retry with backoff to `max_attempts`, permanent fail, defer without spending an attempt (`SqlJobQueue.defer`), claim only handled types, idle reclaim, concurrency cap, graceful drain. | `tests/integration/test_job_worker.py` 12 passed; repeated 15/15 after replacing iteration-count polling with a wall-clock deadline (Windows sleep resolution made it flaky 3/10) |
| 9a.5 | **Queued run** (`queued_run.py`): `EnqueueRun` (PENDING run, one `RETRIEVE_ROBOTS` job per origin, `resource_id` = SHA-1 of the origin key because the column is `String(40)`), `AnalyseQueuedOrigin` (already stored → done, nothing sent; catalogue mismatch → fail; open breaker → defer, nothing sent; every stored result is done, a challenge is never retried), `FinishRunWhenDone`. Discovery of additional origins and history are **not** run on this path. | `tests/integration/test_queued_run.py` 12 passed: one `/robots.txt` per origin, no bait, three origins concurrently, challenge → `COMPLETED_WITH_FAILURES` with one request |
| 9a.6 | **Breaker fed** on the queued path (issue 26) and **concurrency settings used** (issue 27): worker sized by `global_concurrency`; one `browser_slots` semaphore shared by every browser rung, sized by `browser_concurrency`. | `test_an_open_circuit_breaker_defers_the_job_and_sends_nothing`, `test_a_transient_failure_counts_against_the_host_and_an_answer_resets_it`, `test_every_browser_rung_shares_one_cap_sized_by_browser_concurrency` (no browser launched, peak 2 of 6) |

#### Gate 9a — commands run in the working tree (2026-12-06, this host, before staging)

| Command | Result |
|---|---|
| `uv run ruff check .` / `uv run ruff format --check .` | clean / 251 files already formatted |
| `uv run mypy --strict src tests scripts` | no issues in 215 source files |
| `uv run lint-imports` | 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date (no API change in 9a) |
| `uv run pytest --cov --cov-fail-under=85 -q` | **3089 passed, 2 skipped**, 90 deselected, **94.51%** (baseline `11139ca`: 3047 passed, 94.36%) |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | 98% |
| new modules | `job_worker.py` 99%, `queued_run.py` 91%, `analysis_projection.py` 97% |
| `uv run pytest -m nocrawl -q` | 559 passed, 2 skipped |
| `uv run pytest -m "nocrawl and browser" -q` | 21 passed, 21 skipped (Camoufox `spawn UNKNOWN`, issue 19) |
| `uv run pytest -m "nocrawl and camoufox" -rs -q` | 21 skipped, same reason — not passed |
| `uv run pytest -m browser -q` | 56 passed, 21 skipped (same) |

#### Gate 9a — re-run on a clean export of the staged index, before the commit

`git checkout-index -a` into a scratch directory, `uv sync --all-extras --offline`, then:

| Command | Result |
|---|---|
| `ruff check .` / `ruff format --check .` | All checks passed / 251 files already formatted |
| `mypy --strict src tests scripts` | no issues in 215 source files |
| `lint-imports` | 4 kept, 0 broken |
| `scripts/export_openapi.py --check` | `docs/api/openapi.json` is up to date |
| `pytest --cov --cov-fail-under=85 -q` | **3089 passed, 2 skipped**, 90 deselected, 502.94 s; `coverage report --fail-under=85` TOTAL **94%** (exit 0; the two-decimal figure was not captured in this run) |
| `coverage report --include="*/domain/robots/*" --fail-under=95` | 98%, exit 0 |
| `pytest -m nocrawl -q` | 559 passed, 2 skipped |
| `pytest -m browser -q` | 56 passed, 21 skipped (Camoufox `spawn UNKNOWN`) |
| `pytest -m "nocrawl and camoufox" -q` | 21 skipped — not passed |

Not re-run on the export: `-m "nocrawl and browser"` alone (its tests are a subset of `-m browser`)
and the Alembic round trip (run in the working tree, whose code was byte-identical to the index:
`git diff --quiet -- src tests migrations docs/adr` held).

Committed with the user's approval as **`97e2e21`** (21 files). Verified after the commit:
`git show --name-status 97e2e21` lists exactly the 21 Stage 9a files; `git status --short` shows
only `docs/LIMITATIONS.md`, `docs/PROGRESS.md` modified and `docs/REVIEW_GATES_6_7_8.md`
untracked; nothing staged. `PROGRESS.md` and `LIMITATIONS.md` stay uncommitted: their 9a edits
share hunks with the earlier uncommitted review edits. **Stage 9b has not started.**

### Stage 8 — the analysis engine; Gate 8 (2026-12-05)

Decisions: [ADR 0020](adr/0020-the-analysis-engine-rules-bots-and-rfc-conformance.md). Pure domain
work: no new request of any kind. Fixtures are the RFC 9309 and Google published examples and the
robots.txt bodies already held in this repository; protego is the dev dependency already declared.

| # | Task | Verified by |
|---|---|---|
| 8a | **Per-rule analysis** (`domain/robots/rules.py`): meaning, pattern kind, applicable bots, conflicts, the rule that beats it; `shadowed_rule`, `redundant_rule`, `unreachable_rule`. Commit `03d3ad0`. | `uv run pytest tests/unit/test_rule_analysis.py -q` → **18 passed**, incl. `test_covers_is_sound` and `test_a_rule_reported_dead_never_decides` (every profile) |
| 8b | **Bot catalogue and per-bot policies**: `bots.yaml` (20 bots, all `verified: false`), strict loader, `assess_bot` under each bot's own profile with disagreeing profiles listed; `profile_disagreement`; report 1.1.0 (`bot_catalogue`, `catalogue_bots`, rule analysis); CLI catalogue line. Commit `97fbe61`. | `tests/unit/test_bot_catalogue.py` (29) and `tests/unit/test_analysis_report_stage8.py` (6) pass |
| 8c | **Official fixtures and properties**: RFC 9309 §5.1/§5.2/Fig. 4/Fig. 6, Google path-matching and precedence tables; a backtracking reference matcher; protego differential (7500 seeded decisions, 12 + 0 documented disagreements, none unexplained). Two encoding defects fixed, `PARSER_VERSION` 1.1.0. Extension directives read (`extensions.py`, `extension_value_invalid`). Commit `e405ad7`. | `test_official_examples.py` **48 passed**; `test_matcher_reference.py` 5; `test_protego_differential.py` 3; `test_robots_extensions.py` 23 |
| 8d | **Rule analysis made sub-quadratic**: the group's rules indexed by identical pattern and by stem; conflicts by (pattern, kind). Identical output to the scan. | `test_the_index_gives_exactly_what_the_full_scan_gave` (500 examples, every profile, against the old algorithm kept in the test); measured, this host, generated files: 5000 rules 24.35 s before → **0.049 s**, 20000 rules 0.23 s, repeated-line cases 0.1–0.5 s (`docs/LIMITATIONS.md` §2.21) |

The seven Stage 8 test files together: **132 passed**.

#### Gate 8 — commands run

| Command | Result |
|---|---|
| `uv run pytest -q --cov --cov-fail-under=85` | **3035 passed, 2 skipped, 88 deselected** in 738.11s; **Total coverage: 94.12%** |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | exit 0, **98%** (`rules.py` 99%, `extensions.py` 100%) |
| RFC/Google example fixtures | `tests/unit/test_official_examples.py` → 48 passed (inside the run above) |
| Property tests | reference matcher, covers soundness, dead-never-decides, index equals scan, extension reading, protego differential: all pass (inside the run above) |
| `uv run pytest -m nocrawl -q` | **547 passed, 2 skipped** |
| `uv run pytest -m browser -q` | **55 passed, 21 skipped** (Camoufox does not launch on this host, as at Gate 7) |
| `uv run ruff check .` / `uv run ruff format --check .` | clean / all files formatted |
| `uv run mypy --strict src tests scripts` | Success: no issues found in 208 source files |
| `uv run lint-imports` | Contracts: 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date (regenerated in 8c for the new `WarningCode`) |

What each result rests on: **verified** — everything in the table, on this host. **Fixtures
only** — RFC/Google examples (published text, transcribed), protego (a second implementation, not
ground truth), archive bodies (recorded cassettes). **Not live-tested** — no Stage 8 code makes a
request; no real-world robots.txt beyond those held here was analysed. **Blocked by the
environment** — Camoufox launch (LIMITATIONS §2.3). **Open** — issues 28–33 below.

### Stage 7e — history in runs, the report, the CLI and the API; Gate 7 (2026-12-05)

Decisions: [ADR 0019](adr/0019-history-in-runs-the-report-the-cli-and-the-api.md). No external
request: the archive adapters are proven by the 7c cassettes, everything wired here by
constructed archive answers (labelled fakes) and the loopback fixture.

| # | Task | Verified by |
|---|---|---|
| 7e.1 | **Runs.** `AnalyseRun` collects history for **input** origins only, after the live analysis, stores it and explains it with the run's agents, probe paths and profile; `RunResult.history` / `history_changes`. | `uv run pytest tests/integration/test_history_run.py -q` → **6 passed**: the fixture log is only `/robots.txt`, only the input origin is asked, three snapshots stored, the GPTBot timeline allowed → fully_blocked → allowed, the live verdict untouched; history off asks nothing |
| 7e.2 | **Never an IP or a single-label name.** `archive_refusal` in `domain/history/snapshots.py`; `CollectHistory` returns `not_requested` with the reason per archive before any source is called. | `test_ip_addresses_and_single_label_names_are_never_sent_to_an_archive` (7 cases); `test_the_real_collector_never_sends_a_loopback_origin_to_an_archive` with the container's unpatched archive sources |
| 7e.3 | **JSON report.** A per-origin `history` block (status, note, archives, snapshots, unreadable, diffs, timeline with `summary`), `null` when off; PAIRS entry with its reason. | `test_the_report_carries_the_history_block`, `tests/unit/test_json_report.py` |
| 7e.4 | **CLI.** `analyse --history`, `--archive wayback\|cc` (repeatable, implies history), `--max-snapshots N` (≥ 1); status, archive and timeline lines. | `uv run pytest tests/unit/test_cli_history.py -q` → **6 passed**; `tests/e2e/test_cli_analyse.py -k "history or archive"` → **4 passed** (loopback says "not asked: 127.0.0.1 is an IP address", fixture log `/robots.txt` only) |
| 7e.5 | **API.** `GET /origins/{id}/history` and `GET /origins/{id}/history/diff` (by SHA-256 of two of the origin's own versions, archived or live; `agent` repeatable); 404 for an unknown origin or version; storage only. `HistorySnapshotOut` / `HistoryDiffOut` extended; OpenAPI regenerated. | `test_the_api_lists_snapshots_and_diffs_two_versions`, `test_an_unknown_origin_or_version_is_a_404`; `uv run python scripts/export_openapi.py --check` → up to date |
| 7e.6 | **Startup warning lifted** for `history.enabled`; passive DNS still warned. | `test_an_unbuilt_discovery_switch_is_warned_about_not_silently_ignored` |
| 7e.7 | **CI never runs live.** No workflow names `live`; the default collection selects nothing from `tests/live`. | `grep pytest .github/workflows/*.yml` (only nocrawl/browser/camoufox/default); `uv run pytest --collect-only -q -m live` → 5 tests, all in `tests/live`, deselected by default |

#### Gate 7 — commands run

| Command | Result |
|---|---|
| `uv run pytest -q --cov --cov-fail-under=85` | **2883 passed, 2 skipped, 88 deselected** in 403.25s; **Total coverage: 93.33%** (run on the final tree, after the two direct `between` tests were added) |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | exit 0, **97%** |
| `uv run pytest -m nocrawl -q` | **531 passed, 2 skipped** (run before the two `between` tests were added; they carry no marker) |
| `uv run pytest -m browser -q` | **55 passed, 21 skipped** (Camoufox, which will not launch on this host; same note) |
| `uv run ruff check .` / `uv run ruff format --check .` | clean / 229 files already formatted |
| `uv run mypy --strict src tests scripts` | Success: no issues found in 196 source files |
| `uv run lint-imports` | Contracts: 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date, after regenerating (`HistorySnapshotOut`, `HistoryDiffOut` and the two routes changed) |
| `uv run pytest --collect-only -q -m live` | 5 tests, all in `tests/live`; the default run and every CI job deselect them; Gate 7's "recorded responses, never live in CI" holds |

Coverage of the 7e modules: `history_changes.py` 94%, `cli/main.py` 91%, `api/app.py` 80%. The
first full run had `history_changes.py` at 77% although the API tests that drive `between` passed
and asserted its output. Coverage did not record lines after the first `await` inside routes
called through `httpx.ASGITransport` (open issue 30), so direct use-case tests were added.

### Stage 7d — snapshot diffs per bot and the policy timeline (2026-12-05)

Decisions: [ADR 0018](adr/0018-snapshot-diffs-and-the-policy-timeline.md). No external request.

| # | Task | Verified by |
|---|---|---|
| 7d.1 | **Shared verdict rule.** `verdict_across` and `first_crawl_delay` moved from `analyse_origin` into `domain/robots/matcher.py`, so live analysis and history use one definition. | `uv run pytest tests/unit -q` → **1921 passed** straight after the move, before any 7d test was added |
| 7d.2 | **Diffs.** `domain/history/changes.py`: stated rules as a set of `(token, directive, normalised pattern)`; per-bot state through `select_group`/`match_path` (applying rules, group source, verdict, crawl delay, deciding rule per probe path); a bot is listed only when it changed; an unreadable side gives no rule changes and `unknown` verdicts. | `uv run pytest tests/unit/test_history_changes.py -q` → **17 passed**: reordering and encoding are not changes, a named group shadowing `*` is, a Hypothesis property that a version never differs from itself |
| 7d.3 | **Timeline.** Per-bot periods with `first_seen`, `last_seen`, count and `changed_after`; unreadable versions skipped; "gptbot fully_blocked since 2023-08 (changed between … and …)". | same file, incl. a Hypothesis property (periods cover every readable point, neighbours differ, windows chain) |
| 7d.4 | **Archived bytes.** Only a robots.txt is parsed (`classify_content`); the recorded Wayback 2013 example.com body and the Common Crawl www.iana.org record both parse. | `test_only_a_robots_txt_is_parsed`, `test_recorded_archive_bytes_are_readable` |
| 7d.5 | **Use case.** `ExplainHistory` reads stored snapshots plus the latest successful live attempt (labelled `live`, last), parses each version once per parser version and stores the parse, makes no request. | `uv run pytest tests/integration/test_history_changes.py -q` → **4 passed**, incl. the fixture server's log unchanged by explaining |

#### Gate 7d — commands run

| Command | Result |
|---|---|
| `uv run pytest -q --cov --cov-fail-under=85` | **2858 passed, 2 skipped, 88 deselected** in 736.27s; **Total coverage: 93.20%** |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | exit 0, **97%** (98% before: the moved crawl-delay rule's non-numeric branch, lines 296–297, is now counted in `domain/robots`) |
| `uv run pytest -m nocrawl -q` | **531 passed, 2 skipped** |
| `uv run pytest -m browser -q` | **55 passed, 21 skipped** (Camoufox, which will not launch on this host) |
| `uv run ruff check .` / `uv run ruff format --check .` | clean / 225 files already formatted |
| `uv run mypy --strict src tests scripts` | Success: no issues found in 194 source files |
| `uv run lint-imports` | Contracts: 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date (no API change) |

New modules' coverage: `domain/history/changes.py` 100%, `history_changes.py` 93%. The coverage
run took 12 min, against ~5 for 7c, with no new slow test identified; noted, not investigated.

### Stage 7c — robots.txt history from the Wayback Machine and Common Crawl (2026-12-05)

Decisions: [ADR 0017](adr/0017-robots-txt-history-from-the-archives.md). Cassettes recorded live
once, as for 7b. Before any code, three live probes measured the archives' shapes (Wayback CDX,
a Wayback `id_` replay, the Common Crawl index), which is what found the `www.` folding, the
replay redirect and the `robotstxt` WARC subset.

| # | Task | Verified by |
|---|---|---|
| 7c.1 | **Domain.** `domain/history/snapshots.py`: `SnapshotRef`/`StoredSnapshot`; a capture matches the origin on exact host and port (scheme may differ); 200 captures collapsed to changes by digest across archives; even sample keeping oldest and newest; `historical_status` never claims `no_snapshots` while an archive was down. | `uv run pytest tests/unit/test_history_snapshots.py -q` → **52 passed**, including a Hypothesis property over selection |
| 7c.2 | **Archive allow-list.** `check_archive_request`: `RobotsOnlyPolicy` with archives on, then exact Wayback CDX / `id_` replay / CC index shapes, the fixed collection list, and a CC `robotstxt` WARC only by a byte range of ≤ 1 MiB. The policy gains the `robotstxt` WARC path; a page WARC is refused. | same file (7 allowed, 17 refused shapes); `uv run pytest tests/nocrawl/test_history_scope.py -q` → **5 passed** (2 Hypothesis properties, origin never requested, out-of-scope redirect refused) |
| 7c.3 | **Client.** `EvidenceClient` generalised: check as a parameter, streamed byte cap, byte ranges (206), bytes, up to `max_redirects` redirects each re-checked. Discovery unchanged (no redirects, no ranges). | the 7b suite unchanged: `tests/integration/test_discovery_sources.py` → **36 passed** |
| 7c.4 | **Sources.** `WaybackHistorySource` (CDX, `id_` replay; a replay that lands on another URL's capture is named) and `CommonCrawlHistorySource` (newest N indexes, one WARC record by range, bounded gzip, record must be a 200 `response` for the indexed URL, 512 KiB cap). | `uv run pytest tests/integration/test_history_sources.py -q` → **10 passed**, replaying `tests/cassettes/history/*.json` |
| 7c.5 | **Cassettes, recorded live.** `tests/live/test_record_history_cassettes.py`: Wayback for `example.com` (2 of 3 kept captures replay as `www.example.com`'s 404, kept as recorded), Common Crawl for `example.com` (404 captures only) and `www.iana.org` (one real WARC record; newest index only — with two, no attempt of eight completed). No cookie in any header or archived record. | `uv run pytest -m live tests/live/test_record_history_cassettes.py` (run deliberately); `test_cassettes_hold_no_cookie_or_credential`, `test_archived_http_headers_carry_no_cookie` |
| 7c.6 | **Use case and storage.** `CollectHistory` asks the switched-on archives, fetches kept captures, stores bytes once as raw documents; `store_history` writes `history_snapshots` (new table, migration `a1887e87c5b6`) and `historical_status`; attempts untouched. Not wired into runs (7e); the startup warning stays. | `uv run pytest tests/integration/test_history_collect.py -q` → **5 passed**; `tests/integration/test_migrations.py` (no drift, downgrade) |

#### Gate 7c — commands run

| Command | Result |
|---|---|
| `uv run pytest -q --cov --cov-fail-under=85` | **2829 passed, 2 skipped, 88 deselected** in 317.99s; **Total coverage: 93.11%** |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | exit 0, **98%** |
| `uv run pytest -m nocrawl -q` | **523 passed, 2 skipped** |
| `uv run pytest -m browser -q` | **55 passed, 21 skipped** (Camoufox, which will not launch on this host) |
| `uv run ruff check .` / `uv run ruff format --check .` | clean / 221 files already formatted |
| `uv run mypy --strict src tests scripts` | Success: no issues found in 190 source files |
| `uv run lint-imports` | Contracts: 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date (no API change) |

New modules' coverage: `domain/history/snapshots.py` and `collect_history.py` 100%,
`history/requests.py` 94%, `history/warc.py` 93%, `history/sources.py` 80% (uncovered: malformed
index rows and answers, a failing collection list, a non-200 or non-matching WARC record from a
real archive), `discovery/client.py` 95%. Docs were edited after the coverage run (cassette note
text only in `tests/`), with no code change.

### Stage 7b — Certificate Transparency and the Common Crawl index (2026-12-05)

Decisions: [ADR 0016](adr/0016-certificate-transparency-and-the-common-crawl-index.md). The user
chose to record the cassettes from the live services once ("Record live once").

| # | Task | Verified by |
|---|---|---|
| 7b.1 | **Evidence client.** `infrastructure/discovery/client.py`: `EvidenceClient` with an exact allow-list (`check_evidence_request`), https only, no redirects, 4 MiB cap, TTL cache, the container's one rate limiter, `Retry-After` on 429. | `uv run pytest tests/integration/test_discovery_sources.py -q` → allow-list (4 allowed, 13 refused shapes), refusal before any request, cache, 429, redirect, oversize |
| 7b.2 | **Sources.** `CertificateTransparencySource` (crt.sh, confidence 0.7) and `CommonCrawlIndexSource` (newest collection, robots.txt-only filter, confidence 0.75); failures become `unavailable_reason`; an IP is never asked. | same file, replaying `tests/cassettes/discovery/*.json` → **36 passed** in total |
| 7b.3 | **Cassettes, recorded live.** `tests/live/test_record_discovery_cassettes.py` (`live` marker) recorded crt.sh and Common Crawl answers for `example.com` on 2026-12-05 (attempt 3 of 4 each); the real crt.sh 502 and Common Crawl 504 seen that day are kept as failure cassettes. Headers kept: `content-type`, `retry-after`; no cookie or bearer string present. | `uv run pytest -m live tests/live/test_record_discovery_cassettes.py` (run once, deliberately); the replay tests above |
| 7b.4 | **Use case.** `DiscoverHosts` asks switched-on sources about input origins only; `discovery_status` is `rate_limited` / `source_unavailable` when nothing was found and a source did not answer, never `no_evidence`. | `test_sources_are_asked_only_when_switched_on`, `test_a_failing_source_makes_nothing_found_say_unavailable`, `test_nothing_found_says_why` (4 cases) |
| 7b.5 | **Run, report, CLI.** Report `origins[].discovery.sources`; `robots-intel analyse --source ct|cc`; against the loopback fixture both real sources decline to ask about `127.0.0.1` and the run is unaffected. | `test_third_party_sources_are_not_asked_about_an_ip_origin`; `uv run pytest tests/e2e/test_cli_analyse.py -q -k source` |
| 7b.6 | **Honest switches.** The startup warning now covers only `discovery.passive_dns` and `history.enabled`. `.env.example` documents the CT/CC switches, that they send the domain to a third party, and the three new keys. | `test_an_unbuilt_discovery_or_history_switch_is_warned_about_not_silently_ignored`; `test_env_template.py` |

#### Gate 7b — commands run

| Command | Result |
|---|---|
| `uv run pytest -q --cov --cov-fail-under=85` | **2734 passed, 2 skipped, 85 deselected** in 338.21s; **Total coverage: 93.28%** |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | exit 0, **98%** |
| `uv run pytest -m nocrawl -q` | **498 passed, 2 skipped** |
| `uv run pytest -m browser -q` | **55 passed, 21 skipped** (Camoufox, which will not launch on this host) |
| `uv run ruff check .` / `uv run ruff format --check .` | clean / clean |
| `uv run mypy --strict src tests scripts` | Success: no issues found in 179 source files |
| `uv run lint-imports` | Contracts: 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date (no API change) |

New modules' coverage: `infrastructure/discovery/client.py` 96%, `sources.py` 86% (the uncovered
lines are malformed-answer branches: not JSON, not a list, a bad collection list), `discover_hosts.py`
96%. The no-crawl name scan now exempts the proper name `commoncrawl` (ADR 0016), with the reason
in the test. The aiosqlite flake (open issue 28) did not recur.

### Stage 7a — variants and discovery from evidence already held (2026-12-05)

Decisions: [ADR 0015](adr/0015-discovery-from-evidence-and-the-stage-7-plan.md), which also plans
7b–7e.

| # | Task | Verified by |
|---|---|---|
| 7a.1 | **Domain.** `domain/origins/discovery.py`: configured variants (scheme, www, default port; never combined); hosts from `Sitemap:`/`Host:` lines and redirect targets, each with its evidence line and a same-site confidence; non-standard candidates (`/shop/robots.txt`) from values, comments and redirects; a deterministic, capped, thresholded one-hop plan. No request is made or makeable. | `uv run pytest tests/unit/test_discovery_evidence.py -q` → **53 passed**, including the Hypothesis property that the discovered set equals the named set |
| 7a.2 | **Use case and run.** `discover_from_evidence`; `AnalyseRun` analyses inputs first, then planned additional origins once each, with no further discovery (one hop); skips origins already input, planned or delivered by a redirect; run state and CLI exit code judge inputs only. | `uv run pytest tests/integration/test_discovery_run.py -q` → **6 passed** |
| 7a.3 | **Persistence.** Discovered hosts, candidates (as `non_standard_candidate` resources) and `discovery_status` stored with the origin; additional origins carry `discovery` provenance and `discovered_from`. | same file, `test_discovery_is_persisted_with_the_origin` |
| 7a.4 | **Scope.** With the threshold at zero, only `/robots.txt` is requested; the sitemap and the candidate never; additional origins plan nothing. | `uv run pytest tests/nocrawl/test_discovery_scope.py -q` → **2 passed** |
| 7a.5 | **Report and CLI.** `origins[].discovery` and `origins[].discovered_from`; `robots-intel analyse --discover` and `--variant http|www|port`. | `uv run pytest tests/e2e/test_cli_analyse.py -q` → **30 passed** |
| 7a.6 | **Honest switches.** `discovery.certificate_transparency`, `passive_dns`, `common_crawl_index` and `history.enabled` are not implemented yet; turning one on now produces a startup warning instead of silence. | `test_an_unbuilt_discovery_or_history_switch_is_warned_about_not_silently_ignored` |

#### Gate 7a — commands run

| Command | Result |
|---|---|
| `uv run pytest -q --cov --cov-fail-under=85` | **2678 passed, 2 skipped, 83 deselected** in 343.32s; **Total coverage: 92.73%** (before the startup-warning test was added) |
| `uv run pytest -q` (final tree) | **2679 passed, 2 skipped, 83 deselected** in 147.62s |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | exit 0, **98%** |
| `uv run pytest -m nocrawl -q` | **490 passed, 2 skipped** |
| `uv run pytest -m browser -q` | **55 passed, 21 skipped** (Camoufox, which will not launch on this host) |
| `uv run ruff check .` / `uv run ruff format --check .` | clean / 201 files already formatted |
| `uv run mypy --strict src tests scripts` | Success: no issues found in 173 source files |
| `uv run lint-imports` | Contracts: 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date (no API change) |

New modules' coverage: `domain/origins/discovery.py` 98%, `discover_hosts.py` 92%, `analyse_run.py`
97%. No external service was contacted in 7a, so the Gate 7 cassette requirement starts with 7b.
The aiosqlite thread-exception flake (open issue 28) did not recur in either run.

### Stage 6e — root cause, recovery and the wired Master Agent (2026-12-05)

Decisions: [ADR 0014](adr/0014-root-cause-recovery-and-the-wired-master-agent.md).

| # | Task | Verified by |
|---|---|---|
| 6e.1 | **CF-33, CF-41, R-08 root cause.** `domain/diagnostics/rootcause.py`: weighted evidence by confidence and severity, contradiction rules (an answer arrived; a probe resolved; a confirmed challenge), Cloudflare 1009/1015 as causes, `UNKNOWN` with a reason on no, weak, tied or low-confidence evidence. A bare 403 is `UNKNOWN` with WAF as an alternative. Every cause and failing status has a human explanation and a machine code. | `uv run pytest tests/unit/test_root_cause.py -q` → **54 passed** |
| 6e.2 | **CF-35, CF-36, CF-37 recovery.** `recovery.py` plans from the cause, an authorisation and the rate-limit diagnosis; `safety.py` holds the one refused vocabulary; legacy `approved_api`/`approved_feed`/`authorized_browser` refused as unrecognised; `HumanTask` is data with no methods. Settings refuse a bad method list at startup. | `uv run pytest tests/unit/test_recovery_planning.py -q` → **195 passed** |
| 6e.3 | **CF-42, CF-38 defects and patches.** The legacy defect names, recognised from findings and by name; a template per defect targeting files that exist here; five validation checks. | `uv run pytest tests/unit/test_defects_and_patches.py -q` → **39 passed** |
| 6e.4 | **CF-44 IP intelligence.** `none`/`mock`/`http` providers (HTTPS template, no redirects, TTL cache, failures as answers); operator-configured `diagnostics.egress_ip`, never discovered; provider facts attributed, inferences `POSSIBLE`. | `uv run pytest tests/unit/test_ip_intelligence.py -q` → **38 passed** (the `http` provider through `httpx.MockTransport` only) |
| 6e.5 | **CF-32, CF-34 orchestrator.** `diagnose` runs every module in `MODULE_ORDER`, records `DIAGNOSTIC_VERSION` and each skip reason, and checks every module's output at the boundary (`FindingSchemaError` names the module). | `uv run pytest tests/unit/test_diagnosis_orchestrator.py -q` → **24 passed** |
| 6e.6 | **CF-45 wiring (open issue 24).** `DiagnoseRetrieval` runs after the ladder for every origin; the probe only after a no-answer status, the skip recorded otherwise; the diagnosis reaches `OriginAnalysis`, the JSON report (`origins[].diagnosis`) and `robots-intel analyse`. | `uv run pytest tests/integration/test_diagnose_retrieval.py -q` → **19 passed**, including a real probe against a closed loopback port and a fixture challenge whose server log shows only `/robots.txt` |
| 6e.7 | **CF-43 on-demand reports.** `ReportDiagnosis` recomputes from stored attempts, never re-runs the probe or the IP lookup, and returns `None` once the run is deleted. | same file, `test_cf_43_*` |
| 6e.8 | **R-02, R-11, R-12.** AST scan of `domain/robots` and `domain/diagnostics` for module-level mutable state plus a 20,001-pattern behavioural check; the store is `SqlUnitOfWork`; the default database is under the ignored `var/` and a run adds no file to `src/`, `tests/` or `docs/`. | `uv run pytest tests/unit/test_no_global_state.py -q` → **30 passed**; `test_r_11_*`, `test_r_12_*` |
| 6e.9 | **Ledger closed.** `NOT_YET` holds only R-10 (Stage 10 benchmark). | `uv run pytest tests/unit/test_capability_matrix.py -q` → **52 passed** |

#### Gate 6 — commands run

| Command | Result |
|---|---|
| `uv run pytest -q` (first run) | **1 failed, 2600 passed, 2 skipped** — `test_metrics_serves_the_prometheus_text_format` with `PytestUnhandledThreadExceptionWarning` from an aiosqlite `_connection_worker_thread`; passed alone (16 passed in that file). Open issue 28 |
| `uv run pytest -q` (second run) | **2601 passed, 2 skipped, 81 deselected** in 277.04s |
| `uv run pytest -q --cov --cov-fail-under=85` | **2601 passed, 2 skipped, 81 deselected** in 751.27s; **Total coverage: 92.61%** |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | exit 0, **98%** |
| `uv run pytest -m nocrawl -q` | **477 passed, 2 skipped** |
| `uv run pytest -m browser -q` | **54 passed, 20 skipped** (Camoufox, which will not launch on this host) |
| `uv run ruff check .` / `uv run ruff format --check .` | clean / 194 files already formatted |
| `uv run mypy --strict src tests scripts` | Success: no issues found in 168 source files |
| `uv run lint-imports` | Contracts: 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date (regenerated for the three new `RootCause` values) |

New modules' coverage in that run: `rootcause.py` 99%, `ip.py` 97%, `probe.py` 90%, `ip_intel.py`
94%; `orchestrator.py`, `recovery.py`, `defects.py`, `safety.py`, `diagnose_retrieval.py` and
`report_diagnosis.py` 100%.

#### Gate 6 report

- **Ledger:** 58 of 59 audited ids are named by a passing test. R-10 is not: it is a property of
  the Stage 10 adapter benchmark, which does not exist yet.
- **Proven against constructed and loopback inputs only.** No live origin has been diagnosed
  (`docs/LIMITATIONS.md` §2.1, §2.10); the root-cause weights are judgement, not measurement.
- **Deliberately not done:** the breaker (issue 26, Stage 9); the API's diagnosis endpoints
  (Stage 9 stubs); IP-address self-discovery (never, ADR 0014 §8).

### Stage 6d — browser and JavaScript diagnostics (2026-12-05)

Decisions: [ADR 0013](adr/0013-browser-and-javascript-diagnostics.md).

| # | Task | Verified by |
|---|---|---|
| 6d.1 | **CF-27 browser outcomes.** `domain/diagnostics/browser.py`: one `BrowserOutcome` vocabulary, `outcome_for_status`, `classify_browser_failure` (launch / crash / timeout / navigation, most specific rule first), and findings carrying adapter and browser versions. Outcomes about us are `OUR_OWN_BEHAVIOUR`; no remediation proposes another client. | `uv run pytest tests/unit/test_browser_outcomes.py -q` → **71 passed** |
| 6d.2 | **CF-27 a crash is no longer an origin failure.** A mid-attempt browser crash used to map to `CONNECTION_FAILURE` — escalatable, and blamed on the origin. It now raises `BrowserCrashedError`, a per-request skip. | `test_cf_27_the_ladder_does_not_escalate_on_our_own_crash_and_does_not_forget_the_rung` |
| 6d.3 | **CF-28 the operator allow-list.** `retrieval.browser_allowed_hosts`; checked before the guard, the limiter and the launch; per-request skip (`HostNotAllowedError`); a redirect may not leave the list; an unavailable rung still falls back. | `uv run pytest tests/integration/test_browser_policy.py -q` → **31 passed** |
| 6d.4 | **CF-29 the Camoufox gate.** Explicit list required (empty = loopback only); launch options checked against an allow-list, each legacy forbidden option refused by name, `humanize`/`geoip` must be off, fingerprint must be pinned. The engine's real options pass. | same file, `test_cf_29_*` |
| 6d.5 | **CF-24 JavaScript capability categories** from a probe visit, legacy precedence kept (configuration > execution > network). | `uv run pytest tests/unit/test_javascript_diagnosis.py -q` → **29 passed** |
| 6d.6 | **CF-25 JavaScript-only versus challenge.** `diagnose_javascript` asks `challenges.py` first; an application shell at `/robots.txt` is reported with `NOTHING_TO_RENDER`, never advice to render. | same file, `test_cf_25_*` |
| 6d.7 | **CF-23 the browser self-test**, loopback only, no URL parameter, two witnesses (aborted outside requests; served-path log). Real Chromium 151.0.7922.34: probe → `ok`, js-error → `javascript_execution_issue`, broken-resource → `network_resource_failure`, JS disabled → `browser_configuration_issue`, zero outside requests. | `uv run pytest tests/integration/test_browser_selftest.py -m "browser or not browser" -q` → **5 passed**; `uv run robots-intel adapters --selftest` printed the four categories |
| 6d.8 | **Defect found in committed code: quadratic markup stripping.** `challenges.gate_page_reason` took **31.37 s** on 280 KB of `<html><script>` repeated (measured). Replaced in both modules by linear `domain/diagnostics/markup.py` `readable_text`; existing challenge tests unchanged and green. | `test_the_gate_page_check_is_linear_on_unclosed_script_tags`; `uv run pytest tests/unit/test_markup.py -q` → **14 passed** |

#### Gate 6d — commands run

| Command | Result |
|---|---|
| `uv run pytest -q --cov --cov-fail-under=85` | **2116 passed, 13 skipped, 81 deselected** in 281.00s; **Total coverage: 91.86%** (before `test_markup.py` was added) |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | exit 0, **98%** |
| `uv run pytest -m nocrawl -q` | **429 passed, 1 skipped** |
| `uv run pytest -m browser -q` | **54 passed, 20 skipped** (the skips are Camoufox, which will not launch on this host) |
| `uv run ruff check .` / `uv run ruff format --check .` | clean |
| `uv run mypy --strict src tests scripts` | Success: no issues found in 148 source files |
| `uv run lint-imports` | Contracts: 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date |

The new domain modules: `browser.py` 100%, `javascript.py` 96%, `markup.py` 88% before its own
test file. `browser_selftest.py` is 70% in the default run because its Chromium test is marked
`browser` and deselected there, the same pattern as `infrastructure/retrieval/browser.py`.

#### What this stage deliberately did not do

- No report carries the browser or JavaScript findings yet (open issue 24, Stage 6e).
- Camoufox was not launched: the gate is proven by unit tests and by the engine's real option
  set passing it (`docs/LIMITATIONS.md` §2.3).

### Stage 6c — HTTP, headers, rate limiting and our own behaviour (2026-12-05)

Pure half written by the handed-over session; infrastructure half, the adapter repoint, the
docs and the commit by the resuming one. Decisions: [ADR 0012](adr/0012-http-headers-rate-limiting-and-our-own-behaviour.md).

| # | Task | Verified by |
|---|---|---|
| 6c.1 | **CF-16 header analysis as a self-check** on our own request configuration; the response half reports framing only and never who is in front of the origin. | `uv run pytest tests/unit/test_header_analysis.py -q` → **51 passed** (handover session) |
| 6c.2 | **CF-17 the HTTP layer** — status, timing, size and the redirect chain hop by hop; 404/410 are information, a redirect away from `/robots.txt` is an error. | `tests/unit/test_http_layer.py` → **42 passed** (handover session) |
| 6c.3 | **CF-18 `Retry-After`** in delta-seconds and all three HTTP-date forms, in the domain. | `tests/unit/test_retry_after.py` → **22 passed** (handover session) |
| 6c.4 | **CF-19, CF-20 retry policy** — `RetryPolicy`, bounded backoff with injected jitter, a refusal never retried, `stop` derived from the delay. | `tests/unit/test_rate_limit.py` → **60 passed** (handover session) |
| 6c.5 | **CF-22 our own behaviour**, judged against our own policy, with a closed set of remediations. | `tests/unit/test_own_behaviour.py` → **25 passed** (handover session) |
| 6c.6 | **CF-18 reaches the adapters.** `evidence.retry_after_seconds` delegated to the domain parser with the adapter's injected clock; the three call sites (`http.py`, `curl.py`, `browser.py`) pass `now=self.clock.now()`. An HTTP-date `Retry-After` used to be dropped by every adapter. | `tests/unit/test_retry_after.py::test_the_adapter_helper_reads_an_http_date` |
| 6c.7 | **CF-21 the limiter, tested for the first time.** `tests/integration/test_rate_limiter.py`: serialised and spaced acquires on one host, independent hosts, the interval as an unjittered floor, bounded and non-shortening `Retry-After`, the breaker tripping and recovering, and cancellation while sleeping, while queued and while holding a slot. The limiter's `clock` is now the `Clock` port rather than `SystemClock`, and it refuses a non-positive rate. | `uv run pytest tests/integration/test_rate_limiter.py -q` → **24 passed** |
| 6c.8 | **CF-21 an in-flight cap, added.** Spacing bounds request starts only. `TokenBucketRateLimiter.hold(host)` (`max_in_flight_per_host`, default 1) is a new `RateLimiter` port method, held by `AnalyseOrigin` around the whole ladder for the origin's host. | `test_cf_21_the_in_flight_cap_holds_per_host`, `test_cf_21_cancelling_a_held_request_releases_its_slot` |
| 6c.9 | **R-13 one limiter.** Every rung of a four-rung ladder and `AnalyseOrigin` hold `container.rate_limiter`; an AST scan finds `TokenBucketRateLimiter(` called only in `interfaces/composition.py`. | `test_r_13_every_rung_of_the_ladder_shares_the_containers_limiter`, `test_r_13_the_limiter_is_constructed_in_exactly_one_place` |
| 6c.10 | **Open issue 25 resolved:** `@settings(deadline=None)` on the cold-start-flaky parser property test. | full suite below |

#### Gate 6c — commands run by the resuming session

| Command | Result |
|---|---|
| `uv run pytest -q --cov --cov-fail-under=85` | **1957 passed, 19 skipped, 79 deselected** in 247.01s; **Total coverage: 91.86%** |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | exit 0, **98%** |
| `uv run coverage report --include="*/domain/diagnostics/*"` | http_headers 100%, rate_limit 100%, observation 100%, behaviour 99%, http 93%; package **99%** |
| `uv run pytest -m nocrawl -q` | **413 passed, 1 skipped** |
| `uv run ruff check .` / `uv run ruff format --check .` | clean |
| `uv run mypy --strict src tests scripts` | Success: no issues found in 140 source files |
| `uv run lint-imports` | Contracts: 4 kept, 0 broken |
| `uv run python scripts/export_openapi.py --check` | up to date |

The first full run in the resuming session (before any change, with the new limiter test file
written mid-run) gave **1930 passed, 1 failed**: the failure was
`test_nothing_on_the_not_yet_list_is_actually_covered`, because the new file named CF-21 and
R-13 while they were still on `NOT_YET`. It cleared when they were removed from the list.

Not run: `-m "nocrawl and browser"` and `-m "nocrawl and camoufox"`. The R-13 wiring test builds
all four rungs without launching a browser (browsers start lazily).

#### What this stage deliberately did not do

- The circuit breaker is tested but nothing calls `note_failure`, `note_success` or
  `is_tripped` outside the tests (open issue 26, Stage 6e).
- `global_concurrency` and `browser_concurrency` are still unread (open issue 27, Stage 9).

### Stage 6b — network, DNS and TLS (2026-12-05)

The failures that happen *before* an origin decides anything. A DNS name that does not resolve, a
port that refuses, a certificate this client will not accept: none of them is a challenge, a block
or a robots.txt rule, and the single most useful thing a report can say about them is that the
origin never got the chance to answer. Every finding in these modules says it.

| # | Task | Verified by |
|---|---|---|
| 6b.1 | **`NetworkFailureClass`** — eight classes finer than `RetrievalStatus`, which collapses every connection problem into `CONNECTION_FAILURE` because the escalation rule does not care which. Whoever has to fix one cares: a refused port, a reset mid-stream and an unreachable network have different causes. Every member maps to exactly one `RetrievalStatus` and one `RootCause`, both asserted total. | `uv run pytest tests/unit/test_network_diagnosis.py -q` → **73 passed** |
| 6b.2 | **Two classifiers that must agree.** The adapters classify *typed exceptions*, which is better evidence; this module classifies *text*, which is all a reported error (CF-10) or the probe gives. `test_the_fine_classification_never_contradicts_the_coarse_one` runs the real messages all three clients emit through both rules. A finer answer disagreeing with the status the ladder acts on would be worse than no finer answer. | `tests/unit/test_network_diagnosis.py::test_the_fine_classification_never_contradicts_the_coarse_one` |
| 6b.3 | **Bounded patterns, not the legacy bare substrings.** `/dns/` matched "the DNS server's proxy" in a message about a connection reset; `/cert|tls/` matched "un**cert**ain" and "mu**t**ua**l**ly". Each produced a confident, specific, wrong diagnosis. The sentences that used to be misread are now test cases. | `tests/unit/test_network_diagnosis.py::test_a_word_inside_another_word_is_not_a_signal` |
| 6b.4 | **CF-10 proved by taking the network away.** "No request made" is the capability, so the test monkeypatches `builtins.__import__` to raise on `socket`, `ssl`, `httpx`, `curl_cffi`, `asyncio` and `urllib.request`, then classifies a reported error. | `tests/unit/test_network_diagnosis.py::test_a_reported_error_produces_a_finding_without_touching_the_network` |
| 6b.5 | **`should_probe`, a second allow-list in the domain.** The probe opens a TCP connection and a TLS handshake; that is only justified when the retrieval got *no answer*. Deliberately not the same set as `ESCALATABLE_STATUSES` — `DNS_FAILURE` is probeable and not escalatable, because a probe *explains* a name that does not resolve while a second adapter only fails at it again. | asserted over every `RetrievalStatus`, both ways |
| 6b.6 | **Certificate findings (CF-11).** Expired, expiring within 14 days, not yet valid, hostname mismatch, self-issued, untrusted chain — each from its own fixture, with `CONFIRMED` for facts read off the certificate and `INDICATED` for the inferences. | `uv run pytest tests/unit/test_certificate_findings.py -q` → **50 passed** |
| 6b.7 | **Hostname matching is this tree's own code**, because Python removed `ssl.match_hostname` in 3.12 (measured: absent on 3.13.7 here). RFC 6125 §6.4.3 — one leftmost wildcard matching exactly one label. `*.example.test` does not cover `example.test`, `a.b.example.test`, or anything via `a*.`; `*.test` and a bare `*` match nothing. | 16 parametrised cases in `test_wildcards_match_exactly_one_label` |
| 6b.8 | **The active probe (CF-08).** DNS → TCP → TLS with ALPN, stopping at the first failure, never raising — a diagnosis that threw would have nothing to report. `ProbeResult.reached` names the furthest stage that worked, which is the one line an operator needs. Every address goes through the same SSRF guard the adapters use. | `uv run pytest tests/integration/test_network_probe.py -q` → **18 passed** |
| 6b.9 | **R-09 closed with real certificates.** The legacy TLS diagnostics were verified against *one* self-signed certificate, which cannot tell "expired" from "wrong host" from "a chain this client cannot build". `tests/fixtures/tls.py` generates all four with `trustme` ([ADR 0011](adr/0011-trustme-for-the-tls-fixture-matrix.md)) and serves them from real `ssl` servers; `test_the_four_failures_are_told_apart` asserts four certificates give four **distinct** sets of findings. Nothing is committed — there is no private key in this repository, test or otherwise. | `tests/integration/test_network_probe.py::test_the_four_failures_are_told_apart` |
| 6b.10 | **The probe sends no HTTP, measured at the other end.** The only way to prove an absence. The fixture server counts application bytes after the handshake and never replies, so a probe that expected an answer would hang. `bytes_read == 0` is the only passing number. An `ast` walk of the module also asserts no string literal holds a request line and no HTTP client is imported. | `uv run pytest tests/nocrawl/test_probe_sends_no_request.py -m nocrawl -q` → **17 passed** |
| 6b.11 | **CF-13: no trust-store workaround.** `ssl.create_default_context()` as it comes; the legacy `NODE_USE_SYSTEM_CA` compensation is not ported (AUDIT §12.1). A test CA reaches *one probe's* context and nothing else, and the test proves it by building a second probe without it and watching the same certificate be rejected. `config.py` cannot set it; a deployment has no way to add an anchor. | `tests/integration/test_network_probe.py::test_the_default_trust_store_is_used_as_it_comes` |

#### Three things measured, and one defect the integration test found

1. **`ssl.getpeercert()` is empty on a non-verifying handshake.** The first version of the probe read
   that dict, so every *failing* certificate came back with no names and no dates — and an expired
   one was reported as a hostname mismatch, because the empty SAN list matched nothing. This is why
   `cryptography` is a **runtime** dependency and the DER is parsed directly; see ADR 0011. The
   whole value of the probe on the failure path depends on it.
2. **The probe closes so promptly that the server's own handshake does not finish.** The fixture
   counts accepted TCP connections, not completed server-side handshakes, because the latter is
   usually `SSLEOFError: UNEXPECTED_EOF_WHILE_READING` — the client verified the certificate and
   dropped the socket. That is what "asks for nothing" looks like from the other side, and it is
   recorded in the fixture rather than worked around.
3. **A privileged port is refused by our own guard before the network is touched.** The first draft
   of "a refused port" used port 1 and got `blocked_by_policy`, not a connection refusal. The test
   now binds and releases an ephemeral port.

**The defect:** an expired certificate was reported as `certificate_expired` **and**
`certificate_chain_untrusted`. Both were true — OpenSSL refuses an expired certificate, and the
generic branch fired on `not verified` — but the pair reads as two problems, and would send an
operator looking for an intercepting proxy that is not there. The generic finding now fires only
when nothing specific explains the refusal, which is the real signature of a missing intermediate.
Found by `test_the_four_failures_are_told_apart`, whose whole point is that the four answers must be
distinct; the unit tests had passed, because each checked for the presence of its own finding.

#### Coverage, and the one branch left open

The probe sat at **88%** with every test above passing. The uncovered lines were all error
paths — unreadable DER, a certificate with no SAN extension, a resolver raising, a server speaking
no TLS, the `SSLContext` cache — which in a module whose entire job is explaining failures is the
wrong place to have a gap. Eight more tests took it to **97%**.

| — | Verified by |
|---|---|
| the probe and the summariser | `uv run pytest tests/integration/test_network_probe.py tests/unit/test_certificate_summarising.py --cov=robots_intel.infrastructure.network.probe --cov-report=term-missing` → **23 passed**, **97%** |
| the whole suite, after Stage 6b | `uv run pytest` → **1709 passed, 26 skipped, 79 deselected**; `uv run coverage report --fail-under=85` → **91%**; `--include="*/domain/robots/*" --fail-under=95` → **98%**; `uv run pytest -m nocrawl` → **397 passed, 1 skipped** |

One block stays uncovered and will: the `except OSError` in `_handshake`, for a non-TLS socket
error *during* the handshake. A server that accepts and closes immediately raises `SSLEOFError`,
which is an `ssl.SSLError` and takes the branch above it; forcing a bare `ECONNRESET` at exactly
that moment is not something a test can do deterministically. Recorded here rather than covered by a
flaky test or a mock that would only assert the `except` is spelled correctly.

#### What this stage deliberately did not do

- **No probe caller.** `should_probe` says when one is allowed and `Container.network_probe()` builds
  one, but nothing in the ladder or the analysis calls it yet. CF-45 — "diagnosing a failed
  retrieval, probing only after a network failure" — is Stage 6e, and it is still on the ledger.
- **No DNS detail beyond resolution.** `DnsDiagnosis` has fields for a CNAME chain, NXDOMAIN and
  SERVFAIL; the probe fills none of them, because `socket.getaddrinfo` does not expose them. Doing
  it properly needs a resolver library and an ADR. Recorded in `docs/LIMITATIONS.md` §2.12.
- **No live origin, still.** Every certificate above was generated here and served from loopback.

### Defect found while opening Stage 6b (2026-12-05)

Found by reading `domain/status.py` for the network statuses, not by a failing test.

`RetrievalStatus` carried `is_refusal`, `is_transient` and `may_escalate` **properties**, each backed
by its own frozenset, directly above the module-level `REFUSAL_STATUSES` / `ESCALATABLE_STATUSES`
and `may_escalate(status)` that the ladder actually calls. The two copies had drifted: the
property's set also held `INVALID_CONTENT`, which decision 24 and `docs/LIMITATIONS.md` §3.4
explicitly rule out, with a paragraph in the same file explaining why.

Nothing called the properties, in `src/` or `tests/`, so nothing failed and coverage said nothing —
`status.may_escalate` is dead code. It is also the spelling a reader reaches for first, and it
answered *more permissively* than the rule it shadowed: a caller who wrote the obvious thing would
have escalated past an `INVALID_CONTENT`, which is the one direction this system must not drift in.

| # | Task | Verified by |
|---|---|---|
| 6b.0 | **The three properties and their frozensets are gone**, leaving one mechanism. `TRANSIENT_STATUSES` was added beside the other two sets so the retry question keeps a home — it is not a superset of escalation, and the difference is asserted: `SERVER_ERROR` is worth asking again later but not now with a different client; `TLS_FAILURE` is the reverse. | `uv run pytest tests/unit/test_escalation.py -q` → **31 passed**, including `test_there_is_only_one_way_to_ask_whether_a_status_escalates`, which asserts the *absence* of the attributes |

The new test asserts an absence, because that is what went wrong. A test of the sets' contents
would have passed throughout.

### Stage 6a — the pure diagnostics core (2026-12-05)

The part of the Cloudflare Master Agent that has no I/O: an `Observation` of what a response looked
like goes in, and what can honestly be said about it comes out. `domain/diagnostics/` imports
nothing but the standard library's `re`, `dataclasses`, `enum` and `typing`, so every claim below is
testable without a network. 138 tests, 99.75% of the package.

Stage 6 opened by refusing to assert coverage it did not have.
`tests/unit/test_capability_matrix.py` parses the ids out of `docs/AUDIT.md` §5 and §8, greps
`tests/` for each, and fails on an uncovered id that is not on a `NOT_YET` list where every entry
names the sub-stage that will clear it. The honest starting count was **11 of 59**; Stage 6a took it
to **21 of 59**. [ADR 0010](adr/0010-diagnostics-confidence-and-the-managed-robots-block.md) records
the three decisions.

| # | Task | Verified by |
|---|---|---|
| 6a.1 | **The capability ledger, machine-checked.** An id is covered when a test file mentions it; the uncovered ones are listed with a reason and skip with it printed, so the count cannot drift from the documentation. A per-id parametrised test means the matrix reads as 46 + 13 individual results rather than one pass/fail. | `uv run pytest tests/unit/test_capability_matrix.py -q` → **21 passed, 31 skipped**, each skip naming its sub-stage |
| 6a.2 | **`Observation` and `ResponseObservation`** — the one input shape, with cookie *values* refused at the boundary. `validate_observation` raises `ObservationRejectedError` on an empty observation and on any `cookie`/`set-cookie` whose value is not `[redacted]`, so an unredacted header cannot reach a finding even by mistake. | `uv run pytest tests/unit/test_observation.py -q` → **22 passed** (CF-39, CF-40, CF-26) |
| 6a.3 | **The diagnosis is pure, proved by taking the network away.** `test_a_whole_diagnosis_runs_with_the_network_taken_away` monkeypatches `builtins.__import__` to raise on `socket`, `ssl`, `httpx`, `curl_cffi`, `urllib.request` and `asyncio`, then runs provider detection, challenge classification and the managed-block split. | `tests/unit/test_observation.py::test_a_whole_diagnosis_runs_with_the_network_taken_away` |
| 6a.4 | **Provider detection over 11 signal tables** (Cloudflare CDN and Bot Management, Akamai, Imperva, DataDome, PerimeterX, AWS WAF, CloudFront, Sucuri, Kasada, Fastly), each matching headers, header families, `server` tokens, cookie prefixes and body markers. The primary provider is ranked deterministically — strongest confidence, then more findings, then table order — so the answer does not depend on dictionary iteration. | `uv run pytest tests/unit/test_provider_detection.py -q` → **43 passed** (CF-04 … CF-07) |
| 6a.5 | **No provider is ever `CONFIRMED`**, and the reason is in the code as `WHY_NEVER_CONFIRMED`. A test walks every entry in `SIGNALS` and asserts none can produce it. This is a deliberate departure from the legacy detector, which reports `server: cloudflare` as a positive identification. | `tests/unit/test_provider_detection.py`; `docs/REUSED_COMPONENTS.md` "Departures recorded at Stage 6a" |
| 6a.6 | **Challenge classification, with the confirmation discipline as branch order.** `cf-mitigated: challenge` first, then the catalogued Cloudflare error codes (1009, 1010, 1012, 1015, 1020 — each carrying its *own* remediation, so the geographic one is never answered with a workaround), then gate-page text, then a bare refusal status. A 403 alone is `ACCESS_DENIED` at `INDICATED`, never a challenge. | `uv run pytest tests/unit/test_challenge_classification.py -q` → **53 passed** (CF-01 … CF-03) |
| 6a.7 | **No remediation ever suggests a way around a refusal.** A test asserts that no catalogued error code and no challenge class is answered with a location, identity or client change; the geographic and browser-signature cases get `NO_LOCATION_WORKAROUND` and `NO_IDENTITY_WORKAROUND`, which say so explicitly. | `tests/unit/test_challenge_classification.py` |
| 6a.8 | **The Cloudflare-managed robots.txt block, split from the origin's own file.** A new build: the legacy system has no such detection (open issue 6). Markers match inside a comment line only, line endings survive, `managed + origin_authored` reproduces the input byte for byte, and either half goes through the real parser untouched. | `uv run pytest tests/unit/test_managed_robots_block.py -q` → **20 passed** |
| 6a.9 | **It refuses to guess a boundary.** A start marker with no end marker reports `delimited=False`, leaves the file whole and records `managed_block_not_delimited` at `POSSIBLE`. The marker strings themselves are documented as unverified — no managed block appears anywhere in the legacy capture corpus (`cloudflare-master-agent/data/robots/`, searched). | `tests/unit/test_managed_robots_block.py::test_an_unterminated_block_is_reported_and_not_located`; `docs/LIMITATIONS.md` §2.11 |

#### The demonstration, and the defect it found

Every gate command above was green before this was run, which is again the point of running it. The
pure core was fed an `Observation` built from a **real `AdapterExecution`** — the fixture server in
`challenge` mode, fetched by the real HTTP adapter — rather than a constructed one.

It found that CF-07 silently did not fire. The response carried **two** `server` headers: the
fixture server's own first, then `cloudflare`. `ResponseObservation.header()` returns the first
value by design, so the token scan never saw the second, and the "served via Cloudflare" finding was
missing from real adapter output while all 41 constructed tests passed. The shape is not a fixture
artefact — a proxy in front of an origin appends its `server` rather than replacing it.

`ResponseObservation.header_values` now exists and token scans use it. After the fix the same
demonstration reports all three provider findings (`provider_header` on `cf-ray`,
`served_via_provider` on `server`, `provider_cookie_name` on `__cf_bm`), `js_challenge` at
`confirmed` via `cf-mitigated: challenge`, one request to `/robots.txt` and no bait touched.

#### Coverage found four branches no test had ever run

`coverage report --include="*/domain/diagnostics/*"` put `challenges.py` at 92% with four whole
return blocks unreached — the geographic branch, the widget-on-a-refusal branch, the widget-at-200
branch and the block-page-markers branch. Those are the hardest part of the taxonomy, because each
decides what a page *is* with no header saying so. Thirteen tests now cover them, including the two
that matter in the other direction: a reCAPTCHA on a contact form with real prose around it is
reported as `NONE` and *not* a challenge (otherwise the orchestrator would stop on an origin that
never refused), and a "you have been blocked" string on a **200** is not a block, because a page may
simply discuss one.

Two guards were unexercised too: `Finding.__post_init__`'s refusal to carry a cookie value, and
`ResponseObservation.has`. A safety guard nothing tests is a comment — it can be broken by an edit
with the suite still green.

One deliberate hole is left: `RootCauseAnalysis.is_confident` (`models.py:178`) is Stage 6e's model
and has no caller yet.

| — | Verified by |
|---|---|
| the whole suite, after Stage 6a | `uv run pytest` → **1521 passed, 32 skipped, 79 deselected**; `uv run coverage report --fail-under=85` → **91%**; `uv run coverage report --include="*/domain/robots/*" --fail-under=95` → **98%** |
| diagnostics package coverage | `uv run pytest tests/unit/test_{challenge_classification,provider_detection,observation,managed_robots_block}.py --cov=src/robots_intel/domain/diagnostics --cov-report=term-missing` → **138 passed**, **99.75%**, one line missing |

#### What this stage deliberately did not do

- **Nothing is wired.** The diagnostics core is not called by the ladder, the report, the CLI or the
  API yet; that is Stage 6e. `ParseResult.cloudflare_managed_lines`, reserved in Stage 4, is still
  unused — `split_managed_block` works on text and returns text, so connecting the two costs
  nothing later.
- **No probe, no DNS, no TLS.** Stage 6b, and the only part of Stage 6 that needs I/O at all.
- **No root cause, no recovery plan.** Stage 6e, once there are findings from every module to
  correlate.
- **No live origin, still.** Every signal table was read out of the legacy implementation and
  published documentation; which of them a real Cloudflare origin emits today is unmeasured
  (`docs/LIMITATIONS.md` §2.10).

## Decisions

| # | Decision | Record |
|---|---|---|
| 1 | Python 3.12 + uv + FastAPI + SQLAlchemy/Alembic + Jinja2/HTMX; the legacy Node tree is read-only specification material, reimplemented not discarded | [ADR 0001](adr/0001-python-stack-and-legacy-node-as-reference.md) |
| 2 | Two-tier secret scanning; archived ZIPs never rewritten; test-fixture allow-list | [ADR 0002](adr/0002-backup-secret-scan-policy.md) |
| 3 | `git init` inside `robots-intelligence-platform/` only. The legacy tree, its parent and `backups/` stay untracked. Conventional commit after each verified green increment. | this file |
| 5 | No circumvention: honest identifying UA, one fixed `curl_cffi` profile, no rotation, stop on refusal | [ADR 0003](adr/0003-user-agent-and-adapter-profile-policy.md) |
| 6 | DB-backed asyncio job queue; no Celery, no Redis | [ADR 0004](adr/0004-db-backed-asyncio-job-queue.md) |
| 7 | Loopback-only by default; remote bind needs `allow_remote_bind` and a ≥32-char API key | [ADR 0005](adr/0005-api-authentication.md) |
| 8 | Jinja2 + HTMX dashboard, vendored pinned assets, no JS build step | [ADR 0006](adr/0006-dashboard-jinja2-htmx.md) |
| 9 | `httpx2` added as a dev dependency: `starlette.testclient` deprecates plain `httpx`, and `filterwarnings = ["error"]` turns that into a collection failure | this file |
| 10 | Evidence is content-addressed and immutable; the `AdapterExecution` document is authoritative and the scalar columns plus `redirect_hops` rows are a same-transaction projection | [ADR 0007](adr/0007-evidence-storage-and-projections.md) |
| 11 | No Makefile. `tasks.ps1` is the single task runner, pure ASCII because Windows PowerShell 5.1 reads a BOM-less script as ANSI | `docs/WINDOWS.md`, this file |
| 12 | Metrics labels come only from closed vocabularies (enum members, adapter names, job types). A host, URL or origin id is never a label; per-origin detail lives in the evidence store | `tests/unit/test_metrics.py`, this file |
| 13 | One percent-encoding regime for analysis and matching, in `domain/urls/normalization.py` only (closes AUDIT R-05) | [ADR 0008](adr/0008-robots-slice-decisions.md) §1 |
| 14 | 401/403/407/429/451 give `UNKNOWN`, not `FULL_ALLOW`: RFC 9309 §2.3.1.3's "may" is narrowed, because a refusal is not evidence that there are no rules | [ADR 0008](adr/0008-robots-slice-decisions.md) §2, `docs/LIMITATIONS.md` §1.1 |
| 15 | Duplicate groups are not merged at parse time; the §2.2.1 union happens in `select_group`, so the parse stays lossless | [ADR 0008](adr/0008-robots-slice-decisions.md) §3 |
| 16 | Strict UTF-8 is tried before the declared charset, because a single-byte charset decodes anything and so can never report a mismatch | [ADR 0008](adr/0008-robots-slice-decisions.md) §4 |
| 17 | `charset-normalizer` may be imported by the domain: encoding detection is a pure function of bytes, and the layering rule is about side effects, not about third-party code | [ADR 0008](adr/0008-robots-slice-decisions.md) §5 |
| 18 | `UNPRIVILEGED_PORT_FLOOR = 1024`, honoured only while `allow_private_addresses` is set; privileged ports stay restricted to 80/443/8080/8443 in both modes | [ADR 0008](adr/0008-robots-slice-decisions.md) §6 |
| 19 | `HostResolutionError`, a subclass of `SsrfBlockedError` with its own code, so "this name does not exist" is not reported as "we refused to reach it" | [ADR 0008](adr/0008-robots-slice-decisions.md) §7 |
| 20 | Structured logs go to **stderr**, not stdout: stdout carries this program's output, and `analyse --output -` must be pipeable into `jq` | `tests/e2e/test_cli_analyse.py::test_the_report_on_stdout_is_json_and_nothing_else` |
| 21 | The CLI exit code is the honest answer, not "did the program run": 0 only when every origin's rules were read, so a 404 (`full_allow`, rules not read) exits 1 | `tests/e2e/test_cli_analyse.py`, this file |
| 22 | `docs/LIMITATIONS.md` created. Every unproven claim and deliberate narrowing lives there, and an entry leaves only when a recorded command proves the thing | `docs/LIMITATIONS.md` |
| 23 | The ladder escalates only on an *inconclusive* result — `TIMEOUT`, `CONNECTION_FAILURE`, `TLS_FAILURE` — and stops on `CHALLENGE_DETECTED`, `ACCESS_DENIED`, `RATE_LIMITED`. The rule is a pure predicate in the domain, with no setting that turns it off | [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §1, `tests/unit/test_escalation.py` |
| 24 | `DNS_FAILURE`, `SERVER_ERROR` and `INVALID_CONTENT` are deliberately not escalatable. The first two because a second attempt asks the same question of the same server; the third because the browser classifies pre-render bytes, so escalating would spend a launch to reach the same classification — a recorded gap, not a principle | [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §1, `docs/LIMITATIONS.md` §3.4 |
| 25 | `AdapterLadder` emits no log line. The layering rule forbids the import, and `LadderOutcome` carries strictly more than a log could — it reaches the report, the CLI and the database | [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §2 |
| 26 | One adapter class for both browser rungs behind a `BrowserEngine` port, so the scope guarantee has exactly one implementation and the per-rung harness asserts the same code twice | [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §3 |
| 27 | The browser hop loop lives inside the route handler with `route.fetch(max_redirects=0)`, never `route.continue_()`, which was measured to follow a redirect without calling the handler and serve the bait homepage | [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §4 |
| 28 | The browser rungs accept three measurement gaps rather than work around them: no DNS pin, no TLS evidence, a post-hoc byte cap. Working around any of them means fetching outside the browser, which makes the rung a worse curl_cffi with a launch cost | [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §5, `docs/LIMITATIONS.md` §2.5 |
| 29 | Camoufox ships implemented and documented as unproven: `availability()` says installed, `health()` prints the launch error, every test skips with it. The code is the deliverable; the host is not | [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §6, `docs/LIMITATIONS.md` §2.3 |
| 30 | Camoufox's fingerprint is fixed by seeding `random` around its own generator, not by committing the ~390 KB dict, which would be unreviewable in a diff and would silently stop matching after an upgrade | [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §7 |
| 31 | `live`, `browser` and `camoufox` are deselected by `pytest_collection_modifyitems` unless the `-m` expression names them — enforcing what `CLAUDE.md` had claimed since Stage 3. An item is kept when *any* of its markers was named, so the Camoufox rung of the scope harness appears in both browser jobs | [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §8, `tests/conftest.py` |
| 32 | Each rung's deadline is enforced by `asyncio.timeout` in the adapter, not trusted to the client library: `curl_cffi`'s `timeout=` does not bound a streaming request in 0.17.0 (measured) | [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §9 |
| 33 | A browser that will not start raises `AdapterUnavailableError` and the ladder records a skipped rung. An adapter's own failure is never reported as the origin's | [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §10 |
| 34 | No provider detection is ever `Confidence.CONFIRMED`. Every signal a client can see — a header, a cookie name, page text — is chosen by whoever answers, so `INDICATED` is the ceiling. `cf-mitigated: challenge` stays the one confirming signal for a *challenge*, because a forged one can only make this system stop | [ADR 0010](adr/0010-diagnostics-confidence-and-the-managed-robots-block.md), `domain/diagnostics/providers.py` `WHY_NEVER_CONFIRMED` |
| 35 | `split_managed_block` refuses to guess a boundary: a start marker with no end marker leaves the file whole. A guessed boundary would credit the site owner's own rules to their CDN, or the reverse. Markers are matched inside a comment line only, so a `User-agent:` line containing one stays a directive | [ADR 0010](adr/0010-diagnostics-confidence-and-the-managed-robots-block.md), `tests/unit/test_managed_robots_block.py` |
| 36 | Provider token matching reads every value of a header, not the first (`ResponseObservation.header_values`). A proxy appends its `server` rather than replacing the origin's | [ADR 0010](adr/0010-diagnostics-confidence-and-the-managed-robots-block.md), `tests/unit/test_provider_detection.py::test_a_second_server_header_is_read_too` |
| 37 | `NetworkFailureClass` is finer than `RetrievalStatus` and every member maps to exactly one of them. Two classifiers exist on purpose — the adapters read typed exceptions, the domain reads text — and a test runs the real messages of all three clients through both so the fine answer can never contradict the coarse one | `domain/diagnostics/network.py`, `tests/unit/test_network_diagnosis.py` |
| 38 | `should_probe` is a second allow-list, narrower than `ESCALATABLE_STATUSES` in one direction and wider in another: a probe explains a DNS failure, a second adapter cannot; and after *any* answer from the origin a probe is traffic it did not invite | `domain/diagnostics/network.py`, asserted over every status |
| 39 | Hostname matching is implemented in this tree (RFC 6125 §6.4.3), because `ssl.match_hostname` was removed in Python 3.12. OpenSSL stays the authority during a verifying handshake; this exists to *explain* a mismatch and to answer at all after the non-verifying diagnostic handshake | `domain/diagnostics/certificates.py`, 16 parametrised cases |
| 40 | `cryptography` is a runtime dependency, and `trustme` a dev one. The probe parses DER directly because `ssl.getpeercert()` is empty on a non-verifying handshake — the one whose certificate must be explained. No private key is committed anywhere in this repository | [ADR 0011](adr/0011-trustme-for-the-tls-fixture-matrix.md) |
| 41 | A generic `certificate_chain_untrusted` finding fires only when nothing specific explains the refusal. Expired, not-yet-valid, wrong-host and self-issued certificates are all unverified too, and reporting both reads as two problems — sending an operator after a proxy that is not there | `tests/integration/test_network_probe.py::test_the_four_failures_are_told_apart` |
| 42 | The limiter's interval is a floor and is never jittered; jitter lives only in `backoff_delay` | [ADR 0012](adr/0012-http-headers-rate-limiting-and-our-own-behaviour.md) §16 |
| 43 | Spacing and an in-flight cap are separate promises. `RateLimiter.hold(host)` caps requests open per host (default 1), held once by `AnalyseOrigin` around the ladder rather than per hop in each adapter | ADR 0012 §17 |
| 44 | R-13 is asserted by construction site (AST scan), not only by wiring | ADR 0012 §19 |
| 45 | The adapters' `Retry-After` helper delegates to the domain parser with the injected clock; the value is not capped in the parser, only in the limiter | ADR 0012 §5, §6 |
| 46 | `@settings(deadline=None)` on the one cold-start-flaky property test, rather than a project-wide profile, so every other property test keeps its deadline | open issue 25 |
| 47 | Browser outcomes about this system (crash, unavailable, host not allowed) are skipped rungs, never attempts with a status; a crash is no longer `CONNECTION_FAILURE` | [ADR 0013](adr/0013-browser-and-javascript-diagnostics.md) §1–3 |
| 48 | `retrieval.browser_allowed_hosts`: optional for Playwright, mandatory for Camoufox (empty = loopback only); checked before the guard, limiter and launch, and at every redirect hop | ADR 0013 §4–5 |
| 49 | The Camoufox gate is an allow-list of launch options; `fingerprint` and `i_know_what_im_doing` are required here though forbidden in the legacy, because this tree pins one identity | ADR 0013 §6–7 |
| 50 | The browser self-test takes no URL and serves its own loopback pages; its probe page reads no fingerprint surface | ADR 0013 §8 |
| 51 | A JavaScript-only answer at `/robots.txt` is never advice to render; challenge classification runs first | ADR 0013 §9–10 |
| 52 | Readable text is extracted in linear time (`markup.readable_text`), replacing a quadratic regex in `challenges.py` | ADR 0013 §11 |
| 53 | Root cause is weighted evidence with contradictions; `UNKNOWN` below 2.5 points, on a 90% tie or under 0.6 confidence; 0.95 ceiling; a bare 403 is `UNKNOWN` | [ADR 0014](adr/0014-root-cause-recovery-and-the-wired-master-agent.md) §1–2 |
| 54 | Recovery methods: owner-supplied copy, owner allow-listing, human verification (with a reference), backoff, stop; the legacy page-fetching methods are refused | ADR 0014 §3–4 |
| 55 | `HumanTask` is data with no methods and cannot be built as automated; only for a `CHALLENGE` | ADR 0014 §5 |
| 56 | The refused vocabulary is one module, `safety.py`, exempt from the circumvention text scan and guarded by its own test | ADR 0014 §6 |
| 57 | Patch proposals target this tree only and require approval, a test plan and a rollback | ADR 0014 §7 |
| 58 | IP intelligence asks about an operator-configured egress address; never discovered, private addresses never looked up | ADR 0014 §8 |
| 59 | Diagnosis reports are recomputed on demand and never make a request | ADR 0014 §10 |
| 60 | The breaker stays unwired until the concurrent worker (Stage 9) | ADR 0014 §12, open issue 26 |
| 61 | Hosts are discovered only from evidence naming them; variants are configured switches, never combined | [ADR 0015](adr/0015-discovery-from-evidence-and-the-stage-7-plan.md) §1–2 |
| 62 | Discovery confidence means "same site"; related = shared site root, approximated without the Public Suffix List | ADR 0015 §3 |
| 63 | Every evidenced host is recorded; only those at or above `discovery.analyse_threshold` (0.5) are analysed, up to the cap | ADR 0015 §4 |
| 64 | Discovery is one hop: additional origins are analysed and their evidence is not followed | ADR 0015 §5 |
| 65 | Non-standard candidates are recorded as resources and never fetched | ADR 0015 §7 |
| 66 | Run state and CLI exit code are judged on input origins only | ADR 0015 §8 |
| 67 | Third-party evidence goes through its own `EvidenceClient` with an exact allow-list, not `RobotsOnlyPolicy` | [ADR 0016](adr/0016-certificate-transparency-and-the-common-crawl-index.md) §1 |
| 68 | The Common Crawl query is robots.txt-only by construction: the allow-list requires the index filter and `fl=url,status` | ADR 0016 §2 |
| 69 | Sources are asked about the site root of input origins only, never about an IP; off by default | ADR 0016 §3 |
| 70 | Confidences: Common Crawl 0.75, Certificate Transparency 0.7 | ADR 0016 §4 |
| 71 | Cassettes recorded live once, with real failure answers kept; constructed MockTransport only for 429, redirect, oversize | ADR 0016 §6 |
| 72 | Passive DNS deferred: no key, no provider, no guessed API | ADR 0016 §7 |
| 73 | Archive requests pass `RobotsOnlyPolicy` and an exact shape allow-list; the CC collection list is the one exact exception | [ADR 0017](adr/0017-robots-txt-history-from-the-archives.md) §1 |
| 74 | Common Crawl WARCs only from the `robotstxt` subset and only by a one-record byte range | ADR 0017 §1 |
| 75 | One generalised `EvidenceClient`; redirects only when built with `max_redirects`, each re-checked | ADR 0017 §2 |
| 76 | A capture matches on exact host and port; scheme may differ and is kept on the snapshot | ADR 0017 §3 |
| 77 | Keep 200 changes by digest, sampled evenly with oldest and newest; `no_snapshots` only when every archive answered | ADR 0017 §3 |
| 78 | A replay landing on another URL's capture is reported as such and kept without a body | ADR 0017 §4 |
| 79 | Snapshots stored as raw documents plus `history_snapshots`; never alter attempts or the live result | ADR 0017 §5 |
| 80 | History not wired into runs until 7e; the startup warning stays | ADR 0017 §8 |
| 81 | Diffs compare rules as stated per token and as applied per bot, never text | [ADR 0018](adr/0018-snapshot-diffs-and-the-policy-timeline.md) §1 |
| 82 | A timeline period starts in a window between two snapshots, never on a date | ADR 0018 §1 |
| 83 | An unreadable version is `unknown` in diffs and skipped in timelines | ADR 0018 §2 |
| 84 | `verdict_across` / `first_crawl_delay` live in the domain matcher, shared by live and history | ADR 0018 §1 |
| 85 | History is explained from storage only; each version parsed once per parser version; live last | ADR 0018 §3 |
| 86 | A run collects history for input origins only, after the live analysis; never for a discovered origin | [ADR 0019](adr/0019-history-in-runs-the-report-the-cli-and-the-api.md) §1 |
| 87 | An IP address or a single-label name is never sent to an archive; reported as `not_requested` with the reason | ADR 0019 §2 |
| 88 | `/history/diff` diffs only the origin's own versions (archived or live), by SHA-256, from storage | ADR 0019 §3 |
| 89 | `history.enabled` no longer warned about; passive DNS still is | ADR 0019 §4 |
| 90 | Dead-rule detection is sound and incomplete: a missed dead rule is reported live, never the reverse | [ADR 0020](adr/0020-the-analysis-engine-rules-bots-and-rfc-conformance.md) §1 |
| 91 | Rule analysis indexed by identical pattern and stem; output identical to a scan in file order | ADR 0020 §1 |
| 92 | The bot catalogue is a data file; every seeded entry unverified; each bot judged under its own profile | ADR 0020 §2 |
| 93 | Several `Crawl-delay` lines in a group: the first valid value wins; all lines kept (closes open issue 16's open question) | ADR 0020 §2 |
| 94 | Literal `*`/`$` in a URL and `:`/`/` in a query are percent-encoded per RFC 9309; parser 1.1.0 | ADR 0020 §3 |
| 95 | Extension directives are read and reported, never applied to a verdict | ADR 0020 §4 |
| 96 | protego differences allowed: exactly empty query and query `:`/`/`, pinned by count | ADR 0020 §5 |
| 97 | Analysis child tables and API routes deferred to Stage 9 | ADR 0020 §6–7 |
| 98 | Analysis projection: four tables, replaced per origin in the origin's transaction, no rows for an unreadable file | [ADR 0021](adr/0021-analysis-projections-and-the-queued-run.md) §1 (proposed) |
| 99 | Job worker: lost lease records nothing; handler crash = retry; defer spends no attempt; drain releases | ADR 0021 §2 |
| 100 | Queued run: every stored result is `done`; a challenge/refusal is never retried by the queue; already stored = nothing sent | ADR 0021 §3 |
| 101 | Circuit breaker fed on the queued path; an open breaker defers, never escalates | ADR 0021 §4 |
| 102 | `browser_concurrency` is one semaphore shared by all browser rungs; `global_concurrency` sizes the worker | ADR 0021 §5 |
| 103 | Queued path runs no discovery of additional origins and no history until 9b decides | ADR 0021 |
| 104 | API key enforced in one ASGI middleware before routing; dashboard session = HMAC of the key | [ADR 0022](adr/0022-the-authenticated-api.md) §1 |
| 105 | problem+json on every error path; a 422 never echoes the rejected value | ADR 0022 §2 |
| 106 | Unsupported queued-run options refused (422), all reasons at once; adapters = configured ladder exactly (user decision 1) | ADR 0022 §4 |
| 107 | Worker in the API lifespan, only against a migrated DB, drained on shutdown (user decision 2) | ADR 0022 §5 |
| 108 | `bot_verdict` filter requires `bot` (user decision 3) | ADR 0022 §6 |
| 109 | Upload and validate only plan; only `POST /runs` enqueues (user decision 4) | ADR 0022 §7 |
| 110 | API reads are a rebuild from stored bytes via `interpret_execution`; what was never stored is left out and said | ADR 0022 §3 |
| 111 | Coverage measured with `concurrency = ["greenlet", "thread"]`; thresholds unchanged | Stage 9b section (issue 30) |
| 112 | Exports built from storage only, one origin at a time, recorded, downloaded by id within `export_dir` | [ADR 0023](adr/0023-exports.md) |
| 113 | JSON export = the CLI report per origin, `run` block last; schema generated from code and committed | ADR 0023 §3 |
| 114 | CSV = ZIP of tables; spreadsheet formulas defused; XLSX text never a formula | ADR 0023 §4–6 |
| 115 | `POST /runs/{id}/exports` returns 201 (complete on answer) | ADR 0023 §9 |
| 116 | Dashboard renders the API's response models; views select, templates print | [ADR 0024](adr/0024-the-dashboard.md) §1 |
| 117 | Review before Start; Start is the dashboard's only request-causing action; rows re-validated | ADR 0024 §2 |
| 118 | Security headers on every `/dashboard` response from the middleware; `Referrer-Policy: same-origin` | ADR 0024 §4 |
| 119 | Double-submit CSRF on every POST, with or without an API key | ADR 0024 §6 |
| 120 | HTMX is an enhancement; pages work without it; not vendored without permission | ADR 0024 §7 |
| 121 | HTMX 2.0.11 vendored, pinned by SHA-384 as SRI; strict htmx-config; errors replace `<main>`; `<noscript>` refresh fallback | ADR 0025 |
| 4 | Backup includes `cloudflare-master-agent/data/` (historical validation data → Stage 2 fixture source) and `dist/*.zip` (the v3-crawler ZIP cannot be regenerated) | [ADR 0002](adr/0002-backup-secret-scan-policy.md), manifest |

---

## Open issues

1. ~~Gate 1 awaiting sign-off.~~ **Resolved:** reviewed, Stage 2 authorised.
2. **A first backup attempt was discarded.** The initial secret-scan configuration was too
   aggressive and corrupted the snapshot (136 robots product-token values in
   `data/robots/*.json`, the allow-listed `selfsigned-test.key`, and all four `dist/` ZIPs
   rewritten). That attempt was deleted and the scanner reworked — see ADR 0002. The
   delivered backup has 0 redactions and is byte-identical to the source.
3. **`cloudflare-master-agent/data/` is a JSON file store, not SQLite.** It holds scraped
   robots.txt bodies and crawl output. It is in the backup as fixture source material;
   Stage 2 must decide which parts become test fixtures, and no scraped page content may
   enter the new tree.
4. ~~Legacy test baseline not yet captured.~~ **Resolved:** 499/499 passing, recorded in
   `docs/AUDIT.md` §1.
5. **Scope conflict found in the legacy code.** `robots_checker_web/lib/probe.js` retries
   robots.txt with curl_cffi **impersonating Chrome** after a 403 or network error. The brief
   forbids this (no circumvention, fixed documented profile, honest UA, stop on refusal). Decision
   recorded in `docs/AUDIT.md` §9.2: the behaviour is not ported. Stage 3 owes an ADR on the
   UA/impersonation policy that states this explicitly.
6. **Two capabilities the brief requires do not exist in the legacy code** and so have no inventory
   entry to regress against: provider **IP-range lists** with versioned refresh and caching, and
   detection of the **Cloudflare-managed prepended robots.txt block** with managed vs
   origin-authored splitting. Both are new builds in Stage 6, not ports. *Half done:*
   `domain/diagnostics/managed_robots.py` and `tests/unit/test_managed_robots_block.py` landed in
   Stage 6a (**20 passed**), with the marker strings recorded as unverified
   (`docs/LIMITATIONS.md` §2.11) and nothing wired into the report yet. The IP-range lists are
   Stage 6e.
   **Stage 9 closing review (2026-12-07): still OPEN for the IP-range lists.** Only the port exists
   (`ProviderRange`, `ProviderRangeSource` in `application/ports/sources.py`); `grep -rn
   ProviderRange src tests` finds no adapter, caller or test outside that file. Gate 6 passed
   without it, and `docs/LIMITATIONS.md` did not record it until now (§2.29).
   **User decision (2026-12-07):** this issue stays OPEN. It is a missed Stage 6 requirement, and it
   needs its own design decision and ADR before anything is implemented.
   **Stage 10 closure (2026-12-08): still OPEN.**
   - Gate 6 was accepted by the user with this gap recorded, not resolved
     (`docs/REVIEW_GATES_6_7_8.md` §13).
   - A draft design, `docs/ISSUE_6_PROVIDER_RANGE_DESIGN.md`, exists untracked. It is not reviewed,
     has no ADR, and is not committed.
   - Nothing is implemented beyond the port.
7. **`parser.js` carries a ReDoS risk and global mutable state** (R-01, R-02). The port must use a
   linear-time matcher with an adversarial-pattern time-bound test. Do not translate the regex
   approach.
8. **The legacy engine normalises percent-encoding in analysis but not in matching** (R-05), by
   design, to keep parity with `robots_checker_web`. The port unifies this; the one-off parity
   comparison against the stored fixtures must account for the difference rather than treat it as a
   port bug.
9. **`import-linter` cannot forbid a submodule of a third-party package.** `urllib.request` and
   `lxml.html` were both rejected as contract entries ("subpackages of external packages are not
   valid"), so the contracts forbid the whole `urllib` and `lxml` packages instead. That is
   stricter than intended but costs nothing: the domain needs neither.
10. **`scripts/` is now a package** (`scripts/__init__.py`), because the Stage 3 contract test
   imports `scripts.export_openapi` and mypy otherwise resolves the file under two module names.
   The scripts still run directly.
11. ~~Coverage is 86% and not gated yet.~~ **Resolved at Gate 5a.** Both gates are enforced in
   `pyproject.toml`, `tasks.ps1` and `.github/workflows/ci.yml`: 85% overall and a separate 95%
   gate on `domain/robots`. See the Gate 5a table for the measured figures. Do not relax either
   threshold; add tests.
12. **The CI workflow has never run.** There is no git remote. `.github/workflows/ci.yml` is
   written and every command in it was run locally on a clean `git clone` (Gate 4 above), but
   GitHub Actions itself has executed nothing. Resolve by adding a remote and pushing.
13. **`test_concurrent_workers_never_share_a_job` was flaky once** and is now claimed in rounds.
   The original assertion (`len(ids) == 12`) assumed a single 24-way race drains the queue;
   `CLAIM_CANDIDATES = 8` bounds how many rows one attempt examines, so a worker can return empty
   while jobs remain. The invariant that matters — no job handed to two workers — is asserted after
   every round and is unchanged. Seen once in roughly 20 full-suite runs; not reproduced in 20
   isolated runs or 17 subsequent full-suite runs, and the error text was not captured, so the
   failing assertion was not identified with certainty.

14. **Three modules are at 0% coverage** — `application/ports/sources.py`,
   `domain/bots/models.py` and `domain/diagnostics/models.py`. They are declarations for Stages 6
   and 7 that nothing imports yet, so the figure is accurate rather than a gap in testing. They
   will be covered by the stages that use them; until then they hold the overall percentage down,
   which is the honest direction for it to be wrong in.
   **Resolved (checked 2026-12-07, Stage 9 closing review):** `uv run coverage report
   --include="*/ports/sources.py,*/bots/models.py,*/diagnostics/models.py"` after the full
   suite → `sources.py` 98% (line 46), the other two 100%.

15. **The API schema does not project the new evidence.** `AttemptOut` has no fields for the TLS
   session, the body digest or the content validation, all of which the JSON report carries. The
   divergence is pinned by `tests/unit/test_json_report.py` — which lists every report field the
   schema does not define, with a reason, and fails if a *shared* name changes on either side — and
   recorded in `docs/LIMITATIONS.md` §2.7. Resolve in Stage 6 or 9, with the OpenAPI regenerated.

16. **`GroupOut.crawl_delay` is singular; the report's is a list.** A group may carry more than one
   `Crawl-delay` line, so the report has `crawl_delay_lines` (line number and value for each) while
   the API projects one value. Named differently on purpose, since one spelling for two meanings is
   how the two documents would drift. **Decided at Stage 8** (decision 93): the first valid value
   wins, `first_crawl_delay`; the per-bot policy uses it. The API projection itself is Stage 9.

17. **The integration suite spends most of its time on fixture-server setup.** Two measured fixes
   went in at Stage 5a: the serving thread's `poll_interval` dropped from the 0.5 s default, since
   `shutdown()` blocks until the loop next checks its flag (27 s → 12 s for
   `tests/integration/test_http_adapter.py`), and `HTTPServer.server_bind`'s `socket.getfqdn()`
   call was removed, which on this Windows host costs about 300 ms per server. What remains is
   about 0.25 s per test for a fresh `httpx` client and connection. A session-scoped adapter would
   remove it but needs a session-scoped event loop; not worth the configuration yet.

18. **The `ladder` report block has no API counterpart.** The JSON report carries `escalated`,
   `stop_reason`, every attempt with its adapter, profile, status and `aborted_requests`, and the
   skipped rungs with their reasons. `interfaces/api/schemas.py` projects none of it, so an API
   consumer cannot see the escalation trail at all. Pinned by `tests/unit/test_json_report.py`,
   which lists `origins[].ladder` and `origins[].ladder.attempts[]` as known report-only fields
   with reasons. Resolve in Stage 6 or 9, with the OpenAPI regenerated.

19. **Camoufox has never launched.** Cause proven external: `camoufox.exe -version` exits with
   errno `-4094`, through a shell it reports an incorrect side-by-side configuration, and the
   Windows Application log names it — `Dependent Assembly mozglue, language="*", type="win32",
   version="1.0.0.0" could not be found`. Three builds fail identically, including one freshly
   fetched and paired to the installed Playwright; a minimal environment block fails too; three
   manifest repairs failed and every file they added was removed again. The rung is implemented
   and wired, its evidence is unit-level, and nothing reports it as working. Resolve by running
   the Camoufox suite on a host where it starts, or on the CI Linux image, and recording the
   result here. *2026-12-06:* root cause found — the Claude desktop app's MSIX `%LOCALAPPDATA%`
   redirection ([review](REVIEW_GATES_6_7_8.md) §1). Launched by its real path through a
   scratch-only diagnostic plugin, all 29 `-m camoufox` tests passed on `11139ca`; that is
   diagnostic evidence, not a normal-configuration or CI launch, so this issue stays open.

20. **The browser rungs have three measurement gaps**, all from fetching through Playwright's
   network stack: no DNS pin (Chromium has no `CURLOPT_RESOLVE`, so the SSRF guard approves the
   host before the request and cannot verify the peer afterwards), no TLS evidence, and a byte cap
   applied after reading rather than while reading. Asserted as absences in
   `tests/integration/test_browser_adapter.py` rather than left to be assumed away. ADR 0009 §5,
   `docs/LIMITATIONS.md` §2.5. Not resolvable without fetching outside the browser.

21. **The two new CI jobs have never executed**, and not only for want of a remote (issue 12).
   `Scope harness (Chromium)` installs Chromium with `playwright install --with-deps`, which has
   only been run on Windows here, not on the `ubuntu-latest` image the job names. And
   `Scope harness (Camoufox)` has only ever been observed *skipping*, because the sole host it has
   run on cannot launch Camoufox — so whether that job can go green anywhere is itself unproven.

22. **Playwright is exercised on Chromium only.** `ChromiumEngine` takes a `browser_name` and only
   `chromium` is installed. The `route.continue_()` redirect leak that shaped the adapter was a
   Chromium measurement; Firefox and WebKit have not been checked for it, so nothing should be
   assumed about their interception behaviour. Resolve by installing them and running
   `-m "nocrawl and browser"` against each, or by narrowing the parameter to Chromium and saying so.

23. ~~17 of the 59 capability and defect ids are still uncovered.~~ **Resolved in Stage 6e**
   except R-10: `NOT_YET` holds only R-10, a property of the Stage 10 benchmark, and the ledger
   skips it with that reason (`uv run pytest tests/unit/test_capability_matrix.py -q` → 52 passed).

24. ~~The diagnostics core is unreachable from outside the tests.~~ **Resolved in Stage 6e:**
   `DiagnoseRetrieval` runs after every ladder, so the providers, challenge, HTTP, header, network,
   rate-limit, JavaScript, probe and IP modules reach `OriginAnalysis.diagnosis`, the JSON report and
   `robots-intel analyse`. The API's diagnosis endpoints remain Stage 9 stubs
   (`docs/LIMITATIONS.md` §2.16).

25. ~~A Hypothesis deadline flake on a cold run.~~ **Resolved in Stage 6c** with
   `@settings(deadline=None)` on the test (decision 46); the full suite then ran 1957 passed.
   Original report:
   `tests/unit/test_robots_parser.py::test_the_parser_never_raises_on_arbitrary_bytes` failed once
   on 2026-12-05 with `FlakyFailure` / `DeadlineExceeded`: "Test took 333.89ms, which exceeds the
   deadline of 200.00ms … on a subsequent run it took 1.14 ms". It is a cold-start timing effect,
   not a logic failure, and it did not recur in the same session's final full run (1931 passed).
   It is pre-existing and unrelated to Stage 6c. A flake that only fires on a cold machine is
   exactly the kind CI finds first, so resolve it before a remote exists — `@settings(deadline=None)`
   on that test, or a project-wide Hypothesis profile that disables deadlines.

26. **The limiter's circuit breaker is not wired.** `TokenBucketRateLimiter.note_failure`,
   `note_success` and `is_tripped` are tested (`tests/integration/test_rate_limiter.py`) but no
   adapter or use case calls them, so a host that fails repeatedly is not yet left alone. The
   ladder is the natural caller. **Stage 6e deferred it to Stage 9** (ADR 0014 §12): runs are
   sequential with one ladder per origin, so no host can accumulate failures, and wiring it needs
   an "origin skipped by the breaker" analysis shape.
   **Stage 9a (2026-12-06, `97e2e21`):** wired on the queued path only — `AnalyseQueuedOrigin`
   notes failure/success per host and defers a job while the breaker is open (nothing sent).
   The synchronous `AnalyseRun` path still does not feed it. Breaker state is per process.
   Partially addressed; awaiting review.

27. **`retrieval.global_concurrency` and `retrieval.browser_concurrency` are read by nothing.**
   `AnalyseRun` processes origins sequentially, so actual concurrency is one; the settings become
   live when the job worker runs origins concurrently (Stage 9). The per-host cap (decision 43)
   already holds regardless.
   **Stage 9a (2026-12-06, `97e2e21`):** both are now read — the worker's concurrency and one
   browser semaphore shared by every browser rung. The synchronous path stays sequential.
   Partially addressed (queued path only); awaiting review.

28. **An intermittent aiosqlite thread exception.** One full-suite run on 2026-12-05 failed
   `tests/integration/test_operational_routes.py::test_metrics_serves_the_prometheus_text_format`
   with `PytestUnhandledThreadExceptionWarning: Exception in thread Thread-514
   (_connection_worker_thread)`. With `filterwarnings = ["error"]`, a worker thread raising after
   some earlier test is reported against whichever test runs when it is collected, so the named
   test is probably not the cause. The file passed alone and the next two full runs were green.
   Not reproduced; the leaking engine or connection is not identified. Resolve by running with
   `-p no:randomly` repeatedly and `PYTHONTRACEMALLOC` to find the allocation.
   **Investigated 2026-12-06 (Stage 9a):** mechanism found in aiosqlite — the per-connection
   non-daemon thread raises only when completing a future whose loop has closed, i.e. a
   connection outlived its test. Scratch detectors over the full suite found no leaking test now
   (0 open at teardown, 0 collected unclosed, 0 thread exceptions). Added the autouse guard
   `no_aiosqlite_connection_outlives_its_test`, which fails the leaking test by name.
   **Status: OPEN, mitigated** — the 2026-12-05 culprit was not identified.

29. **No run with history on has been made against a real archive.** The archive adapters are
   proven by replaying cassettes recorded live once (Stage 7c), and the run, report, CLI and API
   paths by constructed archive answers (Stage 7e), because the fixture origin is an IP address
   and is never sent to an archive. A single opt-in live run of `robots-intel analyse example.com
   --history` would join the two; it is not part of any gate, and it is not run by default or in CI
   (`docs/LIMITATIONS.md` §2.16e).
   **Stage 10 closure (2026-12-08): still DEFERRED.**
   - Gate 7 was accepted by the user with this gap recorded.
   - The live archive run would be part of P7b (A2), which the user accepted as "Not executed".
   - No live request was made.

30. **Coverage misses API route lines after the first `await` under `httpx.ASGITransport`.** In
   `tests/integration/test_history_run.py` the history routes run and their responses are
   asserted, yet `api/app.py` lines 237–240 and 273–279, and the matching lines of
   `ExplainHistory.between`, were reported as missed until `between` was tested directly. The
   cause has not been investigated: possibly the transport runs the app in a task or context
   coverage does not trace. Until it is understood, a route's coverage figure understates it, and
   the logic behind a route should be tested at the use-case level too.
   **Cause found and fixed in Stage 9b (2026-12-07):** SQLAlchemy's async layer runs the database
   call in a greenlet, and coverage without greenlet support stopped tracing the coroutine after
   it. `concurrency = ["greenlet", "thread"]` in `[tool.coverage.run]` fixes the measurement
   (`app.py` 59% → 74% on `test_api_runs.py` alone; whole tree 93.85% → 94.72%). Use-case tests
   were added as well (`tests/unit/test_run_control.py`). **Resolved.**

31. **The bot catalogue is unverified.** All 20 entries are `verified: false`: tokens, operators,
   purposes, URLs and crawl-delay support were written from knowledge, not checked against each
   operator's page (`docs/LIMITATIONS.md` §2.19). Resolve entry by entry and date each.
   **Stage 10 closure (2026-12-08): still OPEN.** Gate 8 was accepted by the user with all 20
   entries still `verified: false`, which §7.5 permits for an unverified entry. No entry has been
   checked.

32. **Rule-analysis speed is measured on generated files only** (`docs/LIMITATIONS.md` §2.21).
   `conflicts_with` is quadratic in output for thousands of identical opposite pairs, by design.
   Stage 10 benchmarks on real large files.

33. ~~Stage 8 results reach the report and the CLI, not the API.~~ **Resolved in Stage 9b:** the
   tables exist (9a) and `/origins/{id}/analysis`, `/bots`, `/warnings`, the `bot_verdict` filter
   and `/reanalyse` serve them (`tests/integration/test_api_runs.py`). Extension readings are not
   yet a field of `AnalysisOut`; they are in the JSON report (Stage 9c export).

34. **Content-Signal `use` is not parsed** (proposed 2026-12-06, review §3.3). Brief §7.5 asks for
   search / ai-input / ai-train / use; `ContentSignals` keeps `use=` only in `raw_values`
   (`docs/LIMITATIONS.md` §2.22a). Small additive domain change; awaiting approval.
   **Stage 10 closure (2026-12-08): still OPEN, not implemented.** Gate 8 was accepted by the user
   with this gap recorded: "§7.5 full" is met except this field. The fix still needs its own
   approval.

35. ~~The Camoufox rung sent Camoufox's generated Firefox User-Agent, not ours.~~ **Fixed in
   `11139ca`:** the leash sets the configured User-Agent explicitly on every intercepted request
   and redirect hop. Proven over the wire for Chromium in the normal configuration; for Camoufox
   only through the scratch-only real-path diagnostic (29 passed), because Camoufox does not
   launch inside the Claude desktop app (issue 19). Camoufox stays disabled for real hosts.

36. ~~`GET /api/v1/adapters` still answers 501~~ **Resolved in Stage 9b** (ADR 0022 §3,
   `test_api_runs.py::test_adapters_lists_every_rung_without_a_request`). The browser-launch path
   of `check_health` is not exercised by the default suite.

37. **Two diagnostic `-q` runs hung at about 13%** (2026-12-06, Stage 9a issue 28 investigation)
   with the scratch leak-detector plugins loaded; both were stopped. Not reproduced with `-v` or
   with `faulthandler`; cause unknown. Not seen in any normal gate run. Recorded so it is not
   forgotten; if a normal run ever hangs, run with `-p faulthandler -o faulthandler_timeout=120`.

38. ~~**The queued path does not run discovery of additional origins or history**~~ **Resolved
   2026-12-10 (ADR 0029, uncommitted):** the run records its discovery and history options;
   input jobs run them and queue additional origins one hop only. Proof in the 2026-12-10
   Stage 11 section. Original text: (ADR 0021,
   `docs/LIMITATIONS.md` §2.24). Stage 9b decides how a queued run asks for them.
   **Stage 9b decision (user, decision 1):** it cannot ask; such a run is refused with 422 naming
   each option. Still open: implementing them on the queued path.

39. **Breaker and rate-limiter state are per process** (ADR 0021, consequences). One worker per
   process is safe; several worker processes would each be polite alone, not together. Needs a
   shared limiter before a multi-process deployment.
40. ~~**`test_no_more_than_the_configured_number_of_jobs_run_at_once` is timing-sensitive.**~~
   **Resolved 2026-12-07 and committed as `3dc835a`** ("test(worker): make concurrency test
   deterministic"; implemented and validated, test only). It was opened
   on 2026-12-07 as a test reliability problem, not a defect in the worker.
   - *What fails:* the test asserts `peak == 2`. Two 20 ms handlers overlap only if the worker's
     second `claim()` (a SQLite write transaction) finishes before the first handler does. Neither
     is guaranteed: under CPU load a claim took up to 157 ms. On Windows, `asyncio.sleep(0.02)`
     sometimes returned after 0.9–4.5 ms.
   - *What still holds:* the safety property, `peak <= 2`, held in every run.
   - *Evidence, full suite:* it failed in 2 of the 4 full-suite coverage runs of 2026-12-07 (the
     M1/M2 run and the pre-commit run). It passed in the Gate 9 run and in the first HTMX run.
   - *Evidence, run alone:* it failed 0/40 and 0/30 times. Under 32 busy processes on 16 CPUs it
     failed 4/30.
   - *Evidence, under coverage tracing* (`--cov --cov-fail-under=0`): its file failed 1/15 times.
     Tracing slows the Python-heavy claim but not the sleep, so the overlap window shrinks. That is
     why it shows up in `--cov` full-suite runs.
   - *Evidence, injected delay:* with 50 ms added to `claim()`, the peak was 1 on every run; with
     300 ms handlers it was 2. These runs used a scratch probe outside the tree, and neither the
     test nor the worker was modified.
   - *Shared state:* none. Each test has its own database file (`file_engine` → `db_file`), and
     running the HTMX tests first made no difference: 1/20 without coverage and 0/8 with it,
     against 0/15 for `test_dashboard_pages.py` first. The only shared factor is machine load and
     tracing overhead.
   - *Root cause:* a timing-sensitive concurrency test. It depended on two 20 ms jobs happening
     to overlap.
   - *Resolution:* deterministic coordination with `asyncio.Event`. A `Paired` handler in
     `tests/integration/test_job_worker.py` runs the jobs in rounds of two. In each round:
     - the test waits up to 10 s for both jobs of the round to be running at once (otherwise it
       fails: "two jobs never ran at the same time");
     - it holds them 0.3 s, so a worker that broke its bound would have time to start a third;
     - it asserts that exactly 2 are active, then releases them.

     At the end it still asserts that all 6 jobs are done and that `peak == 2`. A `finally`
     releases every round, stops the worker and awaits it. **The production job-worker code was
     not modified.**
   - *The test detects both limits.* With the worker set to `concurrency=3`, it fails ("round 0: 3
     jobs running with concurrency=2"). With `concurrency=1`, it fails ("round 0: two jobs never ran
     at the same time"). The file was restored byte for byte after each check.
   - *Validated:*
     - 20/20 stress runs of the whole file passed: 10 under 32 busy processes on 16 CPUs, and 10
       under that load with coverage tracing;
     - before that, 30/30 repeats idle, 30/30 under CPU load, and the whole file 20/20 idle;
     - the full suite with coverage: **3315 passed, 0 failed, 2 skipped**; 94.36%.
41. ~~**Packaging: the sdist includes `.import_linter_cache/`**~~ **RESOLVED 2026-12-08 in
   `776026e`** (Stage 11, approved by the user). Resolution and evidence: "Stage 11 — Issue 41"
   above.
   - **Root cause:** Grimp (import-linter's engine) writes the cache with its own nested
     `.gitignore`. Git honours it, but hatchling reads only the root `.gitignore`, so the
     directory went into the sdist.
   - **Fix:** `exclude = ["/.import_linter_cache"]` in `[tool.hatch.build.targets.sdist]` in
     `pyproject.toml`.
   - **Regression test:** `tests/integration/test_sdist_contents.py`.
   - **Effect:** the sdist no longer contains the cache, and the wheel is byte-identical to the
     pre-fix build.

   The original entry, kept: *Packaging: the sdist includes `.import_linter_cache/`* (found in
   Stage 10 P1, 2026-12-07; open). `uv build` (the `package` command) builds the sdist with that cache directory in it,
   because the hatch build configuration has no sdist excludes. The wheel is not affected.
   Fixing it is a packaging-configuration change outside P1 scope, so it is recorded here and in
   `docs/LIMITATIONS.md` §2.30, not changed. It needs its own approval.
   **Stage 10 closure (2026-12-08): still OPEN, not fixed.** It is not a Stage 10 criterion. It is
   a Stage 11 release blocker (§13 item 16: "no … caches"), and the first proposed Stage 11 task.
42. ~~**curl_cffi reports a small gzipped robots.txt as `oversize`**~~ **RESOLVED 2026-12-11
   (uncommitted)**; see "Stage 11 — final end-to-end completion". Original text: (found in Stage 10 P5,
   2026-12-07; open, **not fixed**: a production change needing approval). Evidence: the adapter
   benchmark's `gzipped` scenario, 20/20 measured fetches `oversize` with HTTP 200 and validity
   `valid_robots`, while HTTP and Playwright report `success`
   (`docs/reports/evidence/adapter_fetches.jsonl`). Cause, read from the code:
   `infrastructure/retrieval/curl.py` `_read_capped` marks the body truncated when the declared
   `Content-Length` exceeds the bytes read; libcurl returns the *decoded* body while
   `Content-Length` is the *encoded* size (fixture: 94 bytes decoded, 99 gzipped), so a body that
   gzip makes larger is called truncated, and `classify_outcome` turns a truncated body under
   500 KiB into `OVERSIZE`. The HTTP adapter does not compare with `Content-Length`. **Proposed
   fix:** compare the declared length only when the response has no `Content-Encoding` (or drop the
   comparison, as the HTTP adapter does), with a regression test first: a curl_cffi fetch of the
   `gzip` fixture is `success`, not truncated.
   **Stage 10 closure (2026-12-08): still OPEN, not fixed.** It is not a Stage 10 criterion. It is
   a Stage 11 release risk; the fix is production code and needs its own separate approval.
43. ~~**The §8 performance targets are not met**~~ **RESOLVED 2026-12-08** by Fix 1 (`c70bee2`,
   T1) and Fix 2 (`e4c57b9`, T2), each approved by the user. Resolution evidence:
   `docs/reports/PERFORMANCE_ADDENDUM_FIX2.md`:
   - T1: queued Mix A 163.7, 163.7 and 165.2 s;
   - T2: all 12 runs under 500,000,000 bytes, highest 191,995,904;
   - T6 pass.
   The cause was measured before each fix (`docs/reports/FIX2_SYNC_MEMORY.md`; "Stage 10 Fix 1 and
   Fix 2" above). The P6 record (`docs/reports/PERFORMANCE.md`) is unchanged. The original entry,
   kept: *The §8 performance targets are not met* (found in Stage 10 P6, 2026-12-07; open, **not
   fixed**: production work, A12). Evidence: `docs/reports/PERFORMANCE.md`. T1: the queued path
   took 307.7 s for 1,000 origins in one of three runs (287.7 s and 291.5 s in the others). T2:
   the synchronous path (`AnalyseRun`) peaks at 686,940,160 to 762,621,952 bytes, over
   500,000,000, in all six runs; the queued path stays near 200 MB. Where the time and the
   synchronous path's memory go was **not measured** (no profiler was run). **Proposed, not
   done:** profile one queued Mix A run and one synchronous run (time per job: fetch, parse,
   analysis, SQLite writes; memory held across origins in `AnalyseRun`), then propose the
   specific change with a regression benchmark. Politeness stays as it is.
44. ~~**The capability ledger test fails on R-10**~~ **RESOLVED 2026-12-08 in `b296b77`** (the
   user approved the proposed fix). Resolution evidence: a mutation check (a `verdict` that
   assumes a browser is better, or judges one that never ran, fails the P5 tests); `uv run pytest
   --cov --cov-fail-under=85`: 3,526 passed, 0 failed, 3 skipped, coverage 94.39%; `uv run
   coverage report --include="*/domain/robots/*" --fail-under=95`: 98%. The original entry, kept:
   *Found in Stage 10 P8, 2026-12-07; open, **not fixed**: needs approval, O10.*
   `tests/unit/test_capability_matrix.py::
   test_nothing_on_the_not_yet_list_is_actually_covered` fails with "covered but still listed as
   not yet: ['R-10']": `tests/benchmarks/test_adapter_benchmark.py` (added in P5, `6e39b46`)
   names AUDIT R-10, and its tests assert the R-10 property (the verdict never calls a browser
   justified without measured value, and gives none for a browser that did not run), while
   `NOT_YET` still lists R-10. The default suite has failed since `6e39b46`. **Proposed fix:**
   remove the R-10 entry from `NOT_YET` (and the sentence about it in that file's docstring),
   a test-only change; then re-run the full suite.
45. **A 404 counts as "failed" in a run's tally** (found 2026-12-08 in the dashboard audit; a
   **design question, not a defect**; nothing changed). Evidence: a run of four local fixtures
   (robots.txt, challenge, 404, 500) reports "1 completed, 3 failed" and ends
   `completed_with_failures`. Cause: `application/use_cases/queued_run.py` `FinishRunWhenDone`
   is deliberate. Its docstring says a run is `COMPLETED` "only when every input origin's rules
   were read", and it sets the final counts from `_SUCCEEDED` (`success`, `redirected_success`).
   A 404 has no rules to read, so it lands in `failed`. Its policy is still right
   (`full_allow`). **Option, needs approval:** keep the state rule, but count `not_found` as
   completed in `set_counts`, with a regression test first (one 404 origin gives
   `completed_count == 1` and still `completed_with_failures`). Until a decision, the dashboard's
   run page explains how the tally is counted (`docs/LIMITATIONS.md` §2.37).
46. ~~**The loopback-only rule is not applied to the address the server actually binds**~~
   **Resolved 2026-12-10 (Option A, approved by the user; uncommitted).** Requests from a
   non-loopback TCP peer are refused with 403 unless `allow_remote_bind` and a key are set.
   `robots-intel serve` binds only the validated setting, with uvicorn's proxy headers off.
   Proof is in the 2026-12-10 Stage 11 section. Original text: (found
   2026-12-10 while writing `docs/api/GUIDE.md`; open, **not fixed**: a security-boundary change
   that needs the user's review first). `config.py` `ServerSettings._remote_bind_needs_a_key`
   validates the `server.host` *setting*; nothing in `src/` reads it to bind, and the documented
   start command is uvicorn, whose own `--host` flag decides the socket. The middleware enforces
   the key only when one is configured and never looks at the client address. Evidence (in
   process, no socket opened): with no key and default settings, a request from `192.168.1.77` to
   a server bound to `0.0.0.0` answered **200** on `GET /api/v1/runs`. Uvicorn's default and the
   `tasks.ps1`/`Makefile` commands bind `127.0.0.1`, so exposure needs an explicit non-loopback
   `--host`. **Proposal, not implemented:** `docs/ISSUE_46_REMOTE_BIND_PROPOSAL.md` (a client-address
   guard in `RequestContextMiddleware` that refuses remote requests unless `allow_remote_bind` and
   a key are set, plus a `robots-intel serve` command that binds the validated setting; tests
   written first). Recorded in `docs/LIMITATIONS.md` §2.38 and `docs/api/GUIDE.md` §2.
47. ~~**A committed document carries the user's Windows profile path**~~ **RESOLVED 2026-12-11
   (uncommitted)**: the 5 occurrences in `docs/REVIEW_GATES_6_7_8.md` were redacted to
   `C:\Users\<user>\`, and no tracked file names the profile now (`docs/RELEASE_DOCUMENT_INVENTORY.md`).
   Original text: (Stage 11 release-audit
   finding F1, 2026-12-08, first recorded here 2026-12-10; open). `git grep` finds it 5 times in
   `docs/REVIEW_GATES_6_7_8.md`, and nowhere else in tracked files. It would ship in the sdist and
   the release ZIP. Not a secret, but personal. **Decision needed:** redact the path in that
   document (it is a review record, and historical records are otherwise never rewritten), or ship
   it as it is. No change made.
48. **Which session documents ship in the release is undecided.** **2026-12-11: the inventory and
   a proposed classification are in `docs/RELEASE_DOCUMENT_INVENTORY.md`; the decision is still the
   owner's, so this stays OPEN.** Original text: (Stage 11 release-audit finding
   F3, 2026-12-08, first recorded here 2026-12-10; open). `HANDOFF.md`, `CLAUDE.md`,
   `docs/CONTINUATION_PROMPT.md`, `docs/SESSION_RESUME_CHECKPOINT.md` and the session checkpoint
   would go into the sdist and the ZIP. **Decision needed** before S11-8 (the release ZIP). The
   audit's F2 (untracked files leak into a *local* sdist, so release builds must come from a clean
   clone) is already recorded under "Stage 11 — Issue 41", "What stays open".
---

## Notes for future sessions

- Operating rule: never claim something works without a command run in that session that
  proves it. Record the command and its result here.
- The legacy tree is read-only. Do not edit, move, reformat or delete anything in
  `cloudflare-master-agent/`, `robots_checker_web/`, `dist/`, `evidence/` or `backups/`.
- `backups/` is read-only by design. To make a new snapshot, re-run
  `scripts/backup_project.py`; it writes a new timestamped directory and ZIP rather than
  touching an existing one.

## Final audit — our crawler's User-Agent match (ADR 0035), 2026-12-11, uncommitted

- **Change.** Our configured User-Agent is matched against the file, and the result is stored
  beside the retrieval status, never in place of it.
  - Domain: `domain/robots/identity.py`.
  - Storage: migration `c4d2e8f1a6b3` (11 nullable columns).
  - API: `OriginOut.retrieval_outcome` and `.agent`; `AnalysisOut.own_agent`.
  - Dashboard: Results and Run gain User-Agent match, Allow, Disallow, Sitemaps and Details;
    the Overview tab gains an "Our crawler" section.
- **Evidence:**
  - `tests/unit/test_own_agent_identity.py`: 32 passed.
  - `tests/integration/test_agent_match_status.py`: 9 passed. Eight loopback cases plus the
    owner's Googlebot/Bingbot example; each server saw only `/robots.txt`.
  - Full `pytest --cov`: 3941 passed, 3 skipped, coverage 94.48%; parser gate 98.08%.
  - `-m nocrawl`: 651 passed, 2 skipped.
  - Real `-m "camoufox or (nocrawl and browser)"`: 53 passed, 0 skipped; no pre-existing
    screenshot changed.
  - Static checks clean: ruff, format, `mypy --strict` (307 files), import contracts 4/4,
    bandit; OpenAPI current; alembic up/down/up on a scratch DB.
- **Live check.** On the restarted review dashboard (127.0.0.1), the example file served from
  loopback shows: retrieved, 200, No match, Allow 0 / 0, Disallow 0 / 2, Sitemaps 1; the
  explanation is shown; the server log shows only `/robots.txt`. `review.db` was migrated
  after a byte-identical copy was saved as `review.db.pre-adr0035-2026-12-11`.
- **Also fixed:** `scripts/export_openapi.py` now writes LF on Windows (it wrote CRLF).
- **Open:** export and CLI report do not carry the summary; older origins show "not
  recorded" until reanalysed (LIMITATIONS §2.47).

## Codebase organisation and cleanup, 2026-12-12, uncommitted

- **Audit and decisions:** `docs/reports/CODEBASE_ORGANISATION_AND_CLEANUP_REPORT.md`. The
  owner approved the subset below; issue 48 records and the parent-folder notes were left as
  they are.
- **Dependencies removed:** `dnspython` (main) and `pre-commit` (dev). Neither is imported,
  directly or dynamically, nor used by CI, `tasks.ps1` or `Makefile`. `uv.lock` lost 8
  packages: those two plus `cfgv`, `distlib`, `identify`, `nodeenv`, `python-discovery`,
  `virtualenv`. No other version changed. `LIMITATIONS.md` §2.12 notes the removal.
- **Unused symbols removed:**
  - `RetrievalPolicyError`, with its unused `retrieval_policy_error` row in the API's
    `DOMAIN_STATUS`;
  - `STANDARD_KEYS`, `_OWNER`, `NO_PROVIDER`, `NUM`.
- **Empty package removed:** `tests/regression/`. Test collection is unchanged: 3944 of 4042
  collected.
- **Documentation:** the `docs/ARCHITECTURE.md` test-layout diagram now places the CF and R
  tests in `tests/unit` and `tests/integration`.
- **Verified:**
  - full `pytest --cov`: 3941 passed, 3 skipped, coverage 94.48%. The first run had one fuzz
    timeout on `GET /api/v1/adapters?check_health=true`, under load. It passed 3 of 3 times
    alone and in the second full run.
  - `-m nocrawl`: 651 passed, 2 skipped.
  - real `-m "camoufox or (nocrawl and browser)"`: 53 passed.
  - ruff, format, `mypy --strict`, import contracts 4/4, bandit: clean. OpenAPI and report
    schema current; `uv lock --check` passes; alembic up/down/up on a scratch DB.

## Retrieval improvements (ADR 0036), 2027-01-01, uncommitted

- **Bug A fixed.** A 403, 429, challenge or other answer keeps its status, headers and
  `Retry-After` when its body is cut off, stalls or times out, on all four methods. Only an
  interrupted 2xx stays a technical failure and may escalate.
- **Bug B fixed.** One site's browser error no longer reaches the next site, for Playwright and
  Camoufox. The route handler never raises.
- **Defaults.** curl_cffi, Playwright and Camoufox are on. New setting
  `retrieval.camoufox_public_hosts` (default `true`): with no host list, Camoufox may try any
  public host. The SSRF guard, `may_escalate` and the order are unchanged.
- **Found on the way and fixed:** a failed browser launch is retried after
  `browser_launch_retry_seconds` (the ladder used to remember it for the life of the process); the
  browser rungs check the address they reached; the diagnosis of a cut-off 200 no longer says both
  "served the document" and "no answer arrived".
- **Evidence (loopback only):**
  - `pytest --cov --cov-fail-under=85`: 4092 passed, 3 skipped, coverage 94.80%; parser gate 98%.
    Three dashboard wording cases were added to `test_default_ladder.py` after that run: 43 passed.
  - `-m nocrawl`: 651 passed, 2 skipped.
  - `-m browser`, without the dashboard file: 107 passed, 21 skipped (Camoufox without its path).
  - `-m camoufox` with `retrieval.camoufox_executable` set: 77 passed, 0 skipped.
  - `-m "browser and not camoufox" tests/e2e`: 3 passed; new screenshots directory
    `var/screenshots/e2e-20270101T081620Z-14312-7f9867/`.
  - ruff, format, `mypy --strict` (311 files), import contracts 4/4: clean. OpenAPI regenerated
    (one description) and current.
- **No migration, no dependency change, no commit.** Limits: `LIMITATIONS.md` §2.48.

## Test isolation from `.env`, 2027-01-01, uncommitted

- **Why.** A local `.env` naming the Camoufox build made one settings test fail and one Camoufox
  test skip. Tests could read this machine's settings.
- **Change (tests only).** `tests/conftest.py` hides `.env` and every `ROBOTS_INTEL__` variable from
  all tests. The real-browser and `live` tests ask for this machine's settings by name
  (`OPERATOR_SETTINGS`, `configured_camoufox_executable`), read from the project folder wherever
  pytest starts. A configured Camoufox that is on disk and does not launch now fails the
  fourth-method test instead of skipping it.
- **Found in reverse order:** loggers kept the closed output stream of an earlier test, which failed
  two tests in `test_browser_shutdown.py`. Fixed in `conftest.py`.
- **Evidence, with only `.env` configured:** full suite 4098 passed, 3 skipped, coverage 94.80%;
  `-m nocrawl` 651 passed, 2 skipped; `-m camoufox` 77 passed, 0 skipped;
  `-m "browser and not camoufox"` 110 passed; settings and browser subset in reverse order 2474
  passed. The `live` tests were edited and collected, not run.

## orjson replaced by the patched fork (ADR 0037), 2027-01-01, on `fix/orjson-security`

- **Why.** `pip-audit` in CI reported four vulnerabilities in orjson 3.13.0, the newest release. None
  has a fixed version. Only Camoufox and fpgen import it; our code never does.
- **Change.** The `camoufox` extra requires `meteorjson[orjson]`, and `uv.lock` excludes orjson. No
  other package changed version. The audit command in CI and `tasks.ps1` now checks exactly the
  pinned list (`--no-deps --disable-pip`).
- **Tests.** New `tests/integration/test_json_library.py`: the four bugs fail on orjson 3.13.0 and
  pass with the fork.
- **Evidence:** full suite 4104 passed, 3 skipped, coverage 94.80%, parser gate 98%; `-m nocrawl` 651
  passed, 2 skipped; `-m camoufox` 77 passed; `-m "browser and not camoufox"` 110 passed. ruff,
  format, `mypy --strict` (312 files), import contracts 4/4 and bandit clean; `pip-audit`: no known
  vulnerabilities.
- **Limits:** the fork is maintained until 31 May 2027 (LIMITATIONS §2.49).

## GitHub checks fixed, 2027-01-02, on `fix/github-ci-checks`

Four jobs failed on GitHub for `97a10ab` and passed here. Five causes:

- **Code, Windows:** when `Get-NetAdapter` ran out of time, its PowerShell process and pipe stayed
  open, and a later test reported the pipe. `SystemNetworkInterfaces.tunnels` now ends the command.
  New test in `test_egress.py`; it fails on the old code.
- **Test setup, Linux:** the anyio and pytest-asyncio plugins both handled tests marked `anyio`. The
  one listed last by the filesystem set up the fixtures, so on Linux they closed on another event
  loop. The marks are gone and `-p no:anyio` keeps the second plugin off.
- **Test, both systems:** newer Python 3.12 releases print `::ffff:7f00:1` as `::ffff:127.0.0.1`. The
  test now compares addresses, not text. The SSRF guard was right and is unchanged.
- **Typing, Linux:** mypy took everything after the `sys.platform` check as unreachable.
- **Workflow:** the Camoufox job did not install Chromium, which its four-method test passes through.
- **Evidence, with the plugins in the order Linux lists them, before the PowerShell change:** full
  suite 4104 passed, 3 skipped, coverage 94.78%, parser gate passed; `-m nocrawl` 651 passed, 2
  skipped; `-m camoufox` 77 passed; `-m "browser and not camoufox"` 110 passed. After it: the 331
  tests of the egress check, dashboard, API and worker passed in both plugin orders, and `-m nocrawl`
  passed again. `mypy --strict` is clean for both `--platform linux` and `win32`.
- **Not proven here:** a run on Linux itself, or on Python 3.12.16. GitHub's own run does that.
