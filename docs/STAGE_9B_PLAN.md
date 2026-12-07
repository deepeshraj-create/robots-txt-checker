# Stage 9b plan: the API layer (plan only, not started)

> **Implemented 2026-12-07** in `e2ddcf3` (9b), followed by 9c `7b6b322`, 9d `a0457e9` and 9e `992ad5b`. See
> `docs/PROGRESS.md` (Stage 9b–9e sections) for what was built and the commands that verified it.
> The plan below is kept as written.

- **Date:** 2026-12-06. **Base:** commit `97e2e21` (Stage 9a).
- **Status:** proposal for the user's review. **No Stage 9b code, migration or route has been
  written.** Stage 9b starts only on the user's explicit approval. Gates 6–8 remain subject to the
  user's review.
- **Source of truth:** the original brief, quoted by section number. It was read for this plan
  from the session transcript: §3 (stack), §6.4 (data model), §7.1 (inputs), §7.7 (reporting),
  §7.8 (API), §8 (non-functional), §9 (gates), §10 (testing) and §14 (definition of done).
  Plus ADR 0005 (authentication) and ADR 0021 (queued run).

---

## 1. What the brief asks of the API

Brief §7.8, in full scope:

- **Runs:** create, get, list, cancel, resume.
- **Inputs:** upload and validate.
- **Data:** origins; retrievals and attempts; analysis (per-origin, per-bot, rules, warnings);
  raw document download; history; exports.
- **System:** adapters (availability and health); `/healthz` (liveness); `/readyz` (database,
  migrations, job worker); `/metrics`.
- **Conventions:** cursor pagination; consistent problem+json errors (RFC 9457); request IDs;
  "simple API-key or local-only auth, configurable, with an ADR".

Related requirements elsewhere in the brief:

- §3: Pydantic v2 at every boundary; OpenAPI committed to `docs/api/openapi.json`.
- §7.1: uploads in TXT, CSV, XLSX, YAML and JSON.
  - Size, row-count, extension and MIME checks; no macros and no formula execution.
  - Invalid inputs are reported with reasons; they never fail the batch.
  - Provenance is kept: file, row and original string.
- §8:
  - safe upload handling; response size caps;
  - no cookie values or auth headers in logs;
  - JSON logs carry `run_id`, `origin_id`, `attempt_id` and `correlation_id`;
  - partial batch failures never abort a run;
  - runs can be resumed after a crash.
- §9 Gate 9: "API contract tests, Playwright E2E of the full dashboard workflow, exports
  validated". The E2E and export parts belong to 9c–9e.
- §10: API contract tests with schemathesis against the OpenAPI document, where practical.
- §4 and CLAUDE.md (unchanged and non-negotiable):
  - robots.txt only; no crawling; Sitemap lines never fetched;
  - SSRF guard, redirect validation, host allow-list and request blocking;
  - no circumvention;
  - Camoufox stays off for real hosts.

**Not 9b:**
- exports and report formats: 9c (§7.7);
- the dashboard: 9d (§7.9);
- Playwright E2E and the Gate 9 close: 9e.

The two export routes stay 501, labelled "implemented in Stage 9c". That is a documented, explained
501, not an unexplained one.

---

## 2. Codebase audit (HEAD `97e2e21`)

### 2.1 API inventory (`interfaces/api/app.py`, `schemas.py`)

| Endpoint | Current behaviour | State |
|---|---|---|
| `GET /healthz` | 200 `{"status":"ok"}`, touches nothing | **Complete** |
| `GET /readyz` | DB, migrations at head, `job_worker` flag (`Container.worker_running`, never set true by anything yet) | **Complete** for DB and migrations; **partial** for the worker (nothing starts one) |
| `GET /metrics` | Prometheus text; 404 when disabled | **Complete**; **no auth** yet (ADR 0005 requires it when a key is set) |
| `GET /api/v1/origins/{id}/history` | Stored snapshots, storage only | **Complete** |
| `GET /api/v1/origins/{id}/history/diff` | Diff by SHA-256, storage only | **Complete** |
| `POST /api/v1/runs` | 501 | Placeholder |
| `GET /api/v1/runs` | 501 (cursor, limit declared) | Placeholder |
| `GET /api/v1/runs/{id}` | 501 | Placeholder |
| `POST /api/v1/runs/{id}/cancel` | 501 | Placeholder |
| `POST /api/v1/runs/{id}/resume` | 501 | Placeholder |
| `GET /api/v1/runs/{id}/origins` | 501 (`policy_status`, `provider`, `bot_verdict` filters declared) | Placeholder |
| `POST /api/v1/inputs/validate` | 501 | Placeholder |
| `POST /api/v1/inputs/upload` | 501; **no request body declared yet** | Placeholder |
| `GET /api/v1/origins/{id}` | 501 | Placeholder |
| `GET /api/v1/origins/{id}/attempts` | 501 | Placeholder |
| `GET /api/v1/origins/{id}/analysis` | 501 (`profile` override declared) | Placeholder (issue 33) |
| `GET /api/v1/origins/{id}/bots` | 501 | Placeholder (issue 33) |
| `GET /api/v1/origins/{id}/warnings` | 501 | Placeholder (issue 33) |
| `GET /api/v1/origins/{id}/raw` | 501 | Placeholder |
| `POST /api/v1/origins/{id}/reanalyse` | 501 | Placeholder |
| `POST /api/v1/runs/{id}/exports` | 501 | Placeholder (9c) |
| `GET /api/v1/runs/{id}/exports` | 501 | Placeholder (9c) |
| `GET /api/v1/adapters` | 501, labelled "Stage 5b" | Placeholder (issue 36) |

Twenty-three operations: 5 complete, 18 placeholders (2 of them belong to 9c).

### 2.2 Cross-cutting API state

- **Errors:** only `DomainError` is mapped to problem+json (`_domain_error_handler`).
  - `HTTPException` (every 404 and 501 today) and `RequestValidationError` (422) still use
    FastAPI's default `{"detail": …}` with `application/json`.
  - Errors are therefore **not consistent RFC 9457 today**.
  - There is no handler for an unhandled exception (a 500 must not leak a traceback).
- **Request IDs:**
  - `Problem.request_id` echoes an incoming `X-Request-ID` without validating it.
  - There is no middleware: nothing generates an ID, sends it back, or binds it to the log
    context.
  - `logging.bind_context` already exists and supports `correlation_id`.
- **Authentication:** decided in ADR 0005 and validated at configuration time.
  - `ServerSettings.api_key` must be ≥ 32 characters, not a placeholder; a remote bind needs the
    key plus `allow_remote_bind`.
  - **Not enforced on any route.**
  - `api_key` is a plain `str`, so it appears in `repr(Settings)`; it should become `SecretStr`.
  - The log redactor already lists `authorization` and `api_key`.
- **Versioning:** `/api/v1` prefix; OpenAPI at `/api/v1/openapi.json`; committed copy checked by
  `scripts/export_openapi.py --check`.
- **Pagination:** `Page[T]` with `next_cursor`. `RunRepository.list` and
  `OriginRepository.list_for_run` already page by cursor.
- **Filtering:**
  - `list_for_run` takes no filters, although the route declares three.
  - `origins_with_bot_verdict` (9a) covers the bot-verdict filter.
  - `policy_status` and `provider` filters need a repository method.
- **Body limits:** `analysis.max_upload_bytes` (10 MiB) and `max_input_rows` (50 000) exist as
  settings and are used nowhere in the API.

### 2.3 Database and repositories

| Need | Exists | Gap |
|---|---|---|
| Runs: get, list, state | `RunRepository.get/list/set_state`, rejected inputs | `completed_count`/`failed_count` are **never updated** after creation, on either path, so run progress cannot be reported. Needs a counter update when an origin is stored or a job fails |
| Origins: get, list per run | `get`, `find_by_key`, `list_for_run` (cursor) | Filters by status and provider |
| Attempts and ladder | `AttemptRepository.list_for_origin`, redirect hops stored | A read model to `AttemptOut` (hops, aborted requests) |
| Raw document | `RawDocumentRepository.get/stream` | None; serve with `nosniff`, SHA-256 header |
| Analysis (groups, rules, bots, findings) | 9a projection tables, `get_origin_projection`, `origins_with_bot_verdict` | Origins stored before migration `65f9f365e9b2` have no rows; `/analysis` must recompute from stored bytes and the stored parse (`get_parse_result`) rather than depend on the projection alone |
| Reanalyse | `documents_needing_reparse`, `put_parse_result`, stored bytes | No use case. A reparse from stored bytes plus a projection rewrite is needed, with no network |
| Diagnosis | `ReportDiagnosis` (recomputed from storage) | Map to `ProviderDiagnosisOut` |
| Jobs | `SqlJobQueue`: enqueue, claim, heartbeat, fail, defer, cancel_run, reclaim | **Resume**: no method requeues failed or cancelled jobs of a run |
| Exports | `ExportRow` table, `ReportWriter` port | 9c |

### 2.4 Application layer

- **Reusable:**
  - `plan_origins` (normalisation, dedup, provenance, rejects with reasons) for
    `/inputs/validate` and `POST /runs`;
  - `EnqueueRun`, `JobWorker`, `AnalyseQueuedOrigin`, `FinishRunWhenDone` (9a);
  - `ReportDiagnosis`, `ExplainHistory`;
  - the analysis functions in `domain/robots` (pure, recomputed from bytes);
  - `adapter.availability()` and `run_browser_selftest` (loopback only), already used by
    `robots-intel adapters`;
  - `json_report._analysis` and `_bot` shapes as a reference (built from in-memory `RunResult`).
- **Missing, to be added as use cases below the routes** (so route logic is tested without HTTP,
  issue 30):
  - run and origin queries;
  - an analysis read model from storage;
  - reanalyse;
  - cancel and resume;
  - input-file parsing;
  - adapter status.
- **Worker in the API process:** nothing starts `JobWorker` in the FastAPI lifespan, and
  `worker_running` is never set. Without that, `POST /runs` creates runs that never progress.
- **Queued-path limits (issue 38):** `RunOptionsIn` declares `discover_hosts`,
  `include_http_variant`, `include_www_variant`, `include_history`, `adapters` and
  `ignore_cache`. The queued path honours none of these today.

### 2.5 Tests

- `tests/unit/test_api_contract.py` (Stage 3):
  - the declared path set is pinned;
  - every route declares problem responses;
  - unimplemented routes answer 501;
  - models forbid unknown fields;
  - bind and API-key configuration rules;
  - no credential-looking values in OpenAPI.

  9b must update the 501 test deliberately, never delete it.
- `tests/integration/test_operational_routes.py`: healthz, readyz, metrics, lifespan.
- `tests/integration/test_history_run.py`: history routes through `httpx.ASGITransport`. This is
  where issue 30 was seen.
- **Schemathesis** is a declared dev dependency (`>=3.36`). **No schemathesis test exists.**
- **Issue 30:** coverage misses route lines after the first `await` under `ASGITransport`; not
  investigated. `[tool.coverage.run]` sets no `concurrency` option. That is a lead, not a
  finding.

---

## 3. Requirement mapping

| Brief requirement | Today | Planned in |
|---|---|---|
| Runs create/get/list/cancel/resume (§7.8) | 501; queued run exists (9a) | 9b.2 (read), 9b.4 (create, cancel, resume) |
| Inputs validate (§7.8, §7.1) | 501; `plan_origins` exists | 9b.4 |
| Inputs upload, 5 formats, limits (§7.1, §8) | 501; no file parsers; no body declared | 9b.5 |
| Origins, retrievals and attempts (§7.8) | 501; repositories exist | 9b.2 |
| Analysis per-origin, per-bot, rules, warnings (§7.8, issue 33) | 501; projection tables (9a) | 9b.3 |
| Raw document download (§7.8) | 501; raw store exists | 9b.2 |
| Reanalyse from stored bytes (§6.4, route declared) | 501; no use case | 9b.3 |
| History (§7.8) | Complete | unchanged; auth added in 9b.1 |
| Exports (§7.8, §7.7) | 501 | **9c** (explained 501 kept in 9b) |
| Adapters availability/health (§7.8, issue 36) | 501 | 9b.6 |
| `/healthz`, `/readyz`, `/metrics` (§7.8) | Done; worker flag never true | 9b.4 (worker in lifespan sets it) |
| Cursor pagination (§7.8) | Repositories page; no route uses it | 9b.2 |
| problem+json everywhere (§7.8) | Domain errors only | 9b.1 |
| Request IDs (§7.8, §8) | Echo only | 9b.1 |
| API-key or local-only auth (§7.8, ADR 0005) | Config only | 9b.1 |
| No auth headers in logs (§8) | Redactor lists them | 9b.1 test |
| Response size caps (§8) | None at the API | 9b.1 (request body cap), 9b.2 (raw is capped at 512 KiB by storage) |
| Pydantic at every boundary (§3) | Models declared | every sub-stage |
| API contract tests, schemathesis (§9, §10) | Stage 3 contract only | 9b.7 |
| Partial failures never abort; resumable (§8) | Queue and worker (9a) | 9b.4 |

---

## 4. Sub-stages

Each one is small, separately reviewable, and ends with its own gate commands (§5). Each stops
for the user's review if the user asks for that; by default 9b ends with a single report.

### 9b.1 — API foundation: errors, request IDs, authentication

- **Objective:** make every response consistent and every route protected before any new route
  exists.
- **Capabilities:**
  - **problem+json for every error:** `HTTPException`, `RequestValidationError` (422 with field
    errors, no echo of a secret-looking value) and unhandled exceptions (500 with a generic
    detail and the request ID, never a traceback). The `Problem` body always carries `code`
    and `request_id`.
  - **Request IDs:**
    - accept an incoming `X-Request-ID` only if it matches a strict pattern (≤ 64 characters,
      `[A-Za-z0-9._-]`); otherwise generate a UUID4;
    - send it back in the `X-Request-ID` response header;
    - bind it as `correlation_id` in the structlog context for the request;
    - put it in every problem body.
  - **API key (ADR 0005):**
    - `Authorization: Bearer <key>` compared with `secrets.compare_digest` on UTF-8 bytes;
    - enforced on every `/api/v1` route and `/metrics` when a key is set, loopback included;
      `/healthz` and `/readyz` always open;
    - missing, malformed (wrong scheme, empty, extra parts) and wrong keys each give 401
      problem+json with `WWW-Authenticate: Bearer`, and no hint which part was wrong beyond
      "missing" versus "invalid";
    - when no key is set and the bind is loopback, no credential is required.
  - **`server.api_key` becomes `SecretStr`.** The validators stay; the value never appears in
    `repr`, logs, errors or OpenAPI.
  - **Request body size cap** from `analysis.max_upload_bytes`, giving 413 problem+json.
- **Files:**
  - `interfaces/api/app.py`;
  - new `interfaces/api/errors.py`, `interfaces/api/middleware.py`, `interfaces/api/auth.py`;
  - `config.py` (`SecretStr` only);
  - `infrastructure/observability/logging.py` (only if redaction needs a key);
  - `docs/api/openapi.json` (security scheme);
  - tests.
- **Database:** none.
- **Security:**
  - constant-time comparison;
  - no key in logs: a test captures structlog output with the key set and asserts the key
    string never appears;
  - no reflection of untrusted header values except the validated request ID;
  - 401 before validation, so a route's errors cannot be probed without a key.
- **Tests:**
  - unit tests of the auth dependency and request-ID policy with no HTTP;
  - integration tests through `ASGITransport` that every declared operation answers 401 without
    the key and that `/healthz` and `/readyz` do not;
  - the existing ADR 0005 configuration tests;
  - the problem+json shape for 401/404/413/422/500/501.
- **Acceptance:**
  - every non-2xx response from every route is `application/problem+json` with `code` and
    `request_id`;
  - ADR 0005's five required tests exist and pass;
  - the OpenAPI document declares the bearer scheme.
- **Risks:**
  - changing 422 to problem+json changes the committed contract. That is intended, and it is
    regenerated and reviewed;
  - the Stage 3 test that pins 501 must keep passing for routes not yet built.
- **Depends on:** nothing.

### 9b.2 — Read API: runs, origins, attempts, raw document

- **Objective:** everything a caller needs to observe stored runs, read-only.
- **Capabilities:**
  - `GET /runs` (cursor, newest first) and `GET /runs/{id}`, with rejected inputs;
  - `GET /runs/{id}/origins` with cursor and the three filters:
    - `bot_verdict` through `origins_with_bot_verdict`, which needs a bot token. The current
      query parameter is a verdict only, so the contract needs a `bot` parameter too; this is
      decided in review;
    - `policy_status` and `provider` through a new repository filter;
  - `GET /origins/{id}`;
  - `GET /origins/{id}/attempts` (ladder in order, redirect hops, aborted requests);
  - `GET /origins/{id}/raw`:
    - `text/plain` from stored bytes;
    - `X-Content-Type-Options: nosniff`, `Content-Disposition: attachment`;
    - SHA-256 and truncation headers;
    - storage only, no network.
- **Files:**
  - new `application/use_cases/queries.py` (run and origin read models);
  - `application/ports/repositories.py` and `infrastructure/persistence/repositories.py`
    (filters);
  - `interfaces/api/app.py`, `schemas.py` if the filter contract changes.
- **Database:** existing tables; possibly an index for status and provider filtering. If an
  index is needed, it gets a reversible migration and is reported.
- **Security:**
  - IDs are opaque; an unknown ID is 404, never 500;
  - the raw body is never rendered as HTML;
  - cursors are opaque and validated: a tampered cursor is 400, not a SQL error.
- **Tests:**
  - use-case tests for every query, which also addresses issue 30;
  - route tests for paging (first page, next cursor, last page, invalid cursor, limit bounds),
    filters, 404s, raw headers and byte equality with the stored SHA-256.
- **Acceptance:**
  - every read route returns stored data equal to what the use case returns;
  - pagination is stable under inserts;
  - no route in this sub-stage can cause an outbound request: the fixture server request log
    stays empty during the tests.
- **Risks:**
  - `completed_count`/`failed_count` are always 0 today (§2.3); `RunOut` would report wrong
    progress until 9b.4 fixes it. 9b.2 either reports counts derived from stored origins or
    lands with 9b.4.
- **Depends on:** 9b.1.

### 9b.3 — Analysis API (issue 33) and reanalyse

- **Objective:** expose Stage 8 results: per-origin analysis, groups and rules, per-bot verdicts,
  findings and diagnosis.
- **Capabilities:**
  - `GET /origins/{id}/analysis`:
    - `AnalysisOut` built from the stored parse and stored bytes (recomputed, as ADR 0020
      requires), including groups with rules, sitemaps (listed, never fetched), directives,
      encoding, bots, warnings, diagnosis and Cloudflare-managed lines;
    - the `profile` query parameter recomputes under another parser profile from stored bytes;
      an unknown profile is 400 `unknown_parser_profile`.
  - `GET /origins/{id}/bots`:
    - from the projection when present, otherwise recomputed;
    - every verdict travels with the origin's `EffectivePolicyStatus` and `catalogue_verified`
      (issue 31);
    - optional `verdict` filter (contract addition, reviewed).
  - `GET /origins/{id}/warnings`: findings, with optional `severity`/`code` filters (contract
    addition, reviewed).
  - `POST /origins/{id}/reanalyse`: reparse stored bytes with the current parser version, store
    the parse result and rewrite the projection. No network: asserted by an empty fixture-server
    log and an adapter double that fails if called.
  - An unreadable robots.txt answers `policy_status: unknown` with no verdicts presented as
    permission. Never "allowed".
- **Files:**
  - new `application/use_cases/read_analysis.py` and `reanalyse_origin.py`;
  - `interfaces/api/app.py`;
  - `schemas.py` (mapping only; field additions reviewed).
- **Database:** 9a tables; `put_parse_result`; `put_origin_projection`.
- **Security:**
  - robots.txt text is untrusted: JSON-encoded only, never interpreted;
  - no rule text ever becomes a URL that is requested;
  - bounded output per origin (the raw body cap and parser limits already apply).
- **Tests:**
  - use-case tests against fixtures: RFC 9309 and Google examples, a challenge origin, an
    unreadable origin, an origin stored before the projection, and a profile override;
  - an equivalence test that the API's analysis equals `json_report`'s for the same origin;
  - a reanalyse test showing no network, the parser version bumped, and the projection
    replaced not patched;
  - route tests for 404 and 400.
- **Acceptance:**
  - issue 33 is closed with these commands recorded;
  - the analysis for an unreadable file never reports a bot as allowed.
- **Risks:**
  - schema drift between `json_report` and `AnalysisOut`; the equivalence test pins it;
  - cost of recomputing on large files, bounded by the measured Stage 8 speed (issue 32).
- **Depends on:** 9b.1. Independent of 9b.2 except the shared query helpers.

### 9b.4 — Run lifecycle: validate, create, cancel, resume, worker in the API process

- **Objective:** a run started over HTTP progresses to completion through the 9a queue.
- **Capabilities:**
  - `POST /inputs/validate`: `plan_origins` dry run (accepted origins, duplicates, rejects with
    reasons). Never fetches.
  - `POST /runs`: `EnqueueRun`; 202 with `RunOut`; invalid inputs reported in `rejected`, never
    aborting.
  - **Options the queued path cannot honour are refused, not ignored** (proposed): with
    `discover_hosts`, `include_history`, the variants or `ignore_cache` set, the response is
    422 problem+json `option_not_supported_on_queued_run`, until a reviewed decision implements
    them (issue 38).
  - **Adapters:** the requested list must be a subset of the rungs enabled in configuration.
    The API can never enable a rung, so Camoufox stays off unless the operator configured it.
  - `POST /runs/{id}/cancel`:
    - `cancel_run` on the queue, then the run state is set to `CANCELLED`;
    - a leased job's next heartbeat reports the lease lost, and nothing is recorded (9a);
    - idempotent; 409 for an already closed run.
  - `POST /runs/{id}/resume`:
    - requeue the run's failed jobs, and its cancelled jobs if the run was cancelled, with fresh
      attempts;
    - already-stored origins are completed without a request (9a idempotency);
    - 409 for a running or completed run.
  - **Run counters:** `completed_count`/`failed_count` updated when an origin is stored or a job
    fails, so `GET /runs/{id}` reports progress. This adds behaviour to the 9a queued-run
    handlers, done here with tests.
  - **Worker in the lifespan:**
    - optional setting `server.run_worker` (default true for a loopback single-process
      deployment; decided in review);
    - starts `JobWorker.run(stop)`, sets `worker_running`, and drains on shutdown;
    - `/readyz` then reports it.
- **Files:**
  - `application/use_cases/queued_run.py` (counters, option checks);
  - new `application/use_cases/run_control.py` (cancel, resume);
  - `application/ports/jobs.py` and `infrastructure/persistence/jobs.py` (`requeue_run`);
  - `interfaces/composition.py`, `interfaces/api/app.py` (lifespan);
  - `config.py` (`run_worker`);
  - `schemas.py` if options are narrowed.
- **Database:** existing tables. `requeue_run` is a new queue method, not a migration.
- **Security:**
  - every created job goes through the same `AnalyseOrigin`;
  - a no-crawl test drives `POST /runs` against the fixture server with bait pages and asserts
    only `/robots.txt` was requested, once per origin;
  - an SSRF test asserts a private, metadata or loopback address in `urls` is rejected or
    classified exactly as on the CLI path (loopback is only reachable with
    `allow_private_addresses`, test-only);
  - the input count is capped by `max_input_rows`.
- **Tests:**
  - use-case tests for cancel and resume state transitions (including the lost-lease path);
  - an API run to completion with the worker in the lifespan;
  - an API run under a tripped breaker defers and sends nothing;
  - a refused-option test;
  - adapter-subset refusal;
  - `/readyz` showing the worker.
- **Acceptance:**
  - a bulk run over three fixture origins completes over HTTP with exactly three `/robots.txt`
    requests and no bait hits;
  - cancel and resume behave as specified;
  - counts are correct.
- **Risks:**
  - worker and API in one process share the SQLite file: WAL mode and issue 28's guard watch
    for leaked connections;
  - shutdown ordering (drain before the engine is disposed);
  - several API processes would each run a worker with separate rate limiters (issue 39).
    Documented; a single process is the supported deployment.
- **Depends on:** 9b.1 and 9b.2 (`RunOut`).

### 9b.5 — Input upload (§7.1)

- **Objective:** `POST /inputs/upload` accepts TXT, CSV, XLSX, YAML and JSON safely and returns
  the same validation shape as `/inputs/validate` (optionally `?start=true` to create a run;
  contract decision for review).
- **Capabilities:**
  - multipart upload (`python-multipart` is already a dependency);
  - an extension allow-list (`.txt .csv .xlsx .yaml .yml .json`) and the declared MIME type,
    both checked, plus content sniffing (an XLSX must be a zip with the OOXML parts);
  - size ≤ `max_upload_bytes`; rows ≤ `max_input_rows`;
  - **XLSX:**
    - `openpyxl` read-only;
    - `.xlsm` and any `vbaProject.bin` refused;
    - formulas never evaluated: a formula cell is rejected as an input with a reason;
    - zip-bomb guard (total uncompressed size and ratio limits checked before parsing);
  - **YAML:** `yaml.safe_load` only (pyyaml is already a dependency), with a size and depth cap;
  - **JSON:** a list of strings or of objects with a `url` field;
  - **CSV:** the first column or a `url` header, with an encoding detected by the existing
    decoder;
  - provenance (file, row, original string) is kept through `InputProvenance`;
  - invalid rows are reported, never failing the batch.
- **Files:**
  - new `application/input_files.py`, pure parsing over bytes, with no `pathlib`/network, so it
    is unit-testable. The location is checked against the import-linter contracts: parsing
    XLSX needs `openpyxl`, an infrastructure concern, so the XLSX reader may sit in
    `infrastructure/inputs/` behind a small port;
  - `interfaces/api/app.py`.
- **Database:** none (or `rejected_inputs` when the upload starts a run).
- **Security:**
  - this is the largest new attack surface;
  - tests with hostile files: zip bomb, macro workbook, formula injection strings, billion-laughs
    YAML (safe_load refuses custom tags; the depth cap guards nesting), a huge single line,
    wrong MIME, wrong extension, a NUL byte, and an oversize body that must be refused before
    full buffering where possible.
- **Tests:**
  - unit tests per format with no HTTP;
  - API tests for 413/415/422 problem+json;
  - provenance assertions.
- **Acceptance:** every hostile fixture is refused with a stable `code`; no fixture causes an
  outbound request or a crash.
- **Risks:**
  - `openpyxl` memory on large sheets (read-only mode, row cap);
  - Starlette's multipart spooling (temporary files) must stay within the size cap.
- **Depends on:** 9b.1; 9b.4 if `start=true` is adopted.

### 9b.6 — Adapters API (issue 36)

- **Objective:** `GET /api/v1/adapters` reports what `robots-intel adapters` reports.
- **Capabilities:**
  - availability for every rung (installed, usable, version, browser present, profile, reason,
    install hint) from `adapter.availability()`, as the CLI does;
  - `check_health=true` runs only the existing loopback self-test (`run_browser_selftest`)
    against a local, in-process fixture; never an external host;
  - a launch failure is reported as `healthy: false` with the reason, never hidden;
  - the label "Stage 5b" is removed;
  - the route is read-only and cannot enable, configure or launch a rung for a real host.
- **Files:**
  - new `application/use_cases/adapter_status.py` (shared with the CLI so the two cannot
    disagree);
  - `interfaces/cli/main.py` (call the shared use case);
  - `interfaces/api/app.py`.
- **Database:** none.
- **Security:**
  - health checks are loopback-only, asserted by a test that the self-test's target is a
    loopback address;
  - Camoufox's health may launch a browser only on loopback, and the route is authenticated
    when a key is set;
  - rate-limit the health check (one at a time) so the route cannot launch browsers in a loop.
- **Tests:**
  - a use-case test with adapter doubles;
  - a route test without health;
  - a route test with health on the `browser` marker only (opt-in);
  - CLI and API output equivalence.
- **Acceptance:**
  - issue 36 is closed with commands recorded;
  - with Camoufox not launchable here, the route reports it unusable or unhealthy with the
    `spawn UNKNOWN` reason (issue 19), not an error.
- **Risks:** browser launch cost on a health request (mitigated by opt-in plus serialisation).
- **Depends on:** 9b.1.

### 9b.7 — Contract tests, issue 30 and the 9b gate

- **Objective:** prove the contract and close the 9b gate.
- **Capabilities:**
  - schemathesis against the generated OpenAPI for every operation;
  - **with the worker off, and an egress guard:** every outbound attempt during contract tests
    fails the test. POST `/runs` with fuzzed URLs must never reach the network. Run with
    `allow_private_addresses` off and a transport double that refuses any connection;
  - checks: response conforms to schema, status code is declared, problem+json content type on
    errors, no 500;
  - the Stage 3 contract test updated: the explained-501 set shrinks to exactly the two 9c
    export routes, each with a message naming 9c;
  - OpenAPI regenerated and committed with the code;
  - **Issue 30:**
    - investigate the coverage blind spot (coverage `concurrency` settings, how `ASGITransport`
      and anyio schedule the app) and record the finding;
    - whatever the outcome, every route's logic is already covered at the use-case level by
      9b.2–9b.6;
    - the coverage threshold is never lowered.
- **Files:**
  - `tests/contract/test_schemathesis.py` (new; default suite, no network);
  - `tests/unit/test_api_contract.py`;
  - `docs/api/openapi.json`;
  - `pyproject.toml` only if a coverage setting is the issue 30 fix (then an ADR note).
- **Acceptance:** §5 below.
- **Depends on:** 9b.1–9b.6.

---

## 5. Stage 9b acceptance criteria (measurable)

1. **Routes:**
   - every §7.8 operation in 9b's scope is implemented;
   - the only 501s are the two export routes, each with a problem body naming Stage 9c, pinned
     by `test_api_contract.py`.
2. **Errors:** every non-2xx response from every operation is `application/problem+json` with
   `status`, `code` and `request_id`. Schemathesis plus explicit tests for
   401/404/409/413/415/422/500/501.
3. **Request IDs:**
   - a valid incoming ID is echoed;
   - an invalid one is replaced;
   - every response carries `X-Request-ID`;
   - log lines for the request carry the same `correlation_id` (captured-log test).
4. **Authentication (ADR 0005 list):**
   - a non-loopback bind without a key is refused;
   - a placeholder key is refused;
   - every `/api/v1` route and `/metrics` answers 401 without the key when one is set;
   - `/healthz` and `/readyz` stay open;
   - wrong and malformed credentials answer 401;
   - comparison is constant-time;
   - **the key string appears in no log line, response, error or OpenAPI document**
     (captured-output test).
5. **Validation:**
   - unknown fields are refused (existing test);
   - limits on `limit`, cursor, URL count, body size and upload size each have a test.
6. **Analysis API:**
   - `/analysis`, `/bots`, `/warnings` and `/reanalyse` match the JSON report for the same
     origin (equivalence test);
   - an unreadable file never yields an allowed verdict;
   - reanalyse makes zero requests.
7. **Adapters API:** availability equals the CLI's; health only on loopback; Camoufox's failure
   reported with its reason.
8. **Pagination and filtering:** first, next and last pages; an invalid cursor is 400; each
   filter is tested.
9. **Business logic below HTTP:** every route delegates to an application use case with its own
   tests that do not use HTTP (issue 30 mitigation).
10. **Scope and safety:**
    - `uv run pytest -m nocrawl` passes, including new API-driven no-crawl tests;
    - the SSRF, redirect-validation and allow-list suites are unchanged and passing;
    - no new request type exists;
    - Camoufox is not enabled for real hosts.
11. **Contract:** `scripts/export_openapi.py --check` is clean; schemathesis passes with zero
    outbound connections.
12. **Full gate:**
    - `ruff check`, `ruff format --check`, `mypy --strict src tests scripts`, `lint-imports`
      (4 contracts);
    - `pytest --cov --cov-fail-under=85`;
    - `coverage report --include="*/domain/robots/*" --fail-under=95`;
    - `-m nocrawl`, `-m browser` (skips reported with reasons, never counted as passes);
    - `alembic upgrade head` / `downgrade -1` round trip if any migration was added.
13. **No regression:** test count ≥ 3089 passed with no previously passing test removed or
    skipped; Stages 4–9a behaviour intact.
14. **Docs:** PROGRESS (commands and results), LIMITATIONS (§2.6, §2.7, §2.16, §2.22, §2.22b
    revisited), an ADR for any non-trivial decision (refused queued options, worker in the
    lifespan, contract additions), memory updated.

Security tooling: brief §3 and §8 name pip-audit and bandit, which are Stage 10 in the current
plan. Running both once at the end of 9b, as information and not a gate, is proposed.

---

## 6. Risks and dependencies

- **Blockers:** none for starting 9b.1. Decisions the user should make before 9b.4 and 9b.5:
  1. refuse or implement the queued-run options that are not supported (issue 38);
  2. run the worker in the API process by default;
  3. the `bot` parameter for the verdict filter;
  4. whether upload can start a run directly.
- **Security risks:**
  - the API turns a URL from a caller into a request, so an exposed instance is an SSRF proxy
    (ADR 0005's threat). Mitigations: the bind default, the key requirement, and the unchanged
    SSRF guard;
  - upload parsing (9b.5) is the largest new attack surface;
  - fuzzing `POST /runs` must never reach the internet (9b.7 egress guard);
  - secrets in `repr(Settings)` until `SecretStr` (9b.1).
- **Architecture:**
  - use cases stay in `application/` and routes stay thin;
  - the XLSX reader's location must satisfy import-linter;
  - no global state outside the composition root.
- **Known issues carried:**
  - 28: open, mitigated; the worker in the API process increases aiosqlite use, and the guard
    watches it;
  - 30: may persist; mitigated by use-case tests;
  - 38 and 39: queued-path limits;
  - 19: Camoufox does not launch in this app, so adapter health reports it;
  - 12: CI never run;
  - Gates 6–8 under review.
