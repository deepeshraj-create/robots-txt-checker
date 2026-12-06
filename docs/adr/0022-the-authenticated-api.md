# ADR 0022 — The authenticated API: enforcement, errors, the run lifecycle and the read model

- **Status:** proposed (Stage 9b, 2026-12-07), awaiting review
- **Builds on:** [ADR 0005](0005-api-authentication.md) (API key, loopback bind),
  [ADR 0021](0021-analysis-projections-and-the-queued-run.md) (queued run, job worker,
  projections), [ADR 0020](0020-the-analysis-engine-rules-bots-and-rfc-conformance.md) §6
  (analysis recomputed from stored bytes)
- **Decided with the user before implementation (Stage 9 authorisation, decisions 1–5):**
  1. Unsupported queued-run options are rejected explicitly, never silently ignored.
  2. The worker runs inside the API process at first, started by the lifespan and drained on
     shutdown.
  3. Filtering origins by verdict requires a `bot` parameter.
  4. Upload and run creation stay separate; uploading never starts requests.
  5. Open issue 39 stays open: no multi-process safety is claimed while the rate limiter and
     circuit breaker are process-local.

## Context

Stage 3 declared the `/api/v1` contract with 501 handlers. The Stage 9b audit
(`docs/STAGE_9B_PLAN.md`) found:

- only a `DomainError` was problem+json;
- there was no request-ID handling;
- ADR 0005's key was configured but not enforced;
- run counts and the indicated provider were never stored;
- there was no resume, reanalyse or upload parser;
- nothing started the job worker in the API.

## Decision

### 1. One pure ASGI middleware, outermost

`interfaces/api/middleware.py` `RequestContextMiddleware` does four things, in order:

1. **Request ID.**
   - An incoming `X-Request-ID` is kept only if it matches `^[A-Za-z0-9._-]{1,64}$`; otherwise a
     UUID4 is used.
   - The ID is echoed on every response, bound to logs as `correlation_id`, and included in every
     problem.
2. **API key.**
   - When `server.api_key` is set, every `/api/…` path and `/metrics` need
     `Authorization: Bearer <key>`. That includes `/api/v1/openapi.json` and `/api/v1/docs`.
   - The check uses `secrets.compare_digest` on bytes and runs *before* routing or body parsing.
   - A refusal is 401 problem+json with code `auth_missing`, `auth_malformed` or `auth_invalid`,
     plus `WWW-Authenticate: Bearer`.
   - `/healthz` and `/readyz` stay open.
   - Dashboard pages need a session cookie whose value is an HMAC of the key, never the key itself.
     Without it, the request is redirected (303) to the login form.
3. **Body cap.** `analysis.max_upload_bytes` is enforced by `Content-Length` and by counting
   received bytes. Over the cap is 413.
4. **Last resort.** An uncaught exception becomes a 500 problem. The traceback goes to the log only.

`server.api_key` is now a `SecretStr`, so `repr(Settings)` never shows it. The OpenAPI document
declares an `HTTPBearer` scheme on every protected router. Enforcement is the middleware's alone,
so one place decides.

### 2. problem+json on every error path

`interfaces/api/errors.py` maps errors to RFC 9457 problem documents with a stable `code`:

- `ApiError` (raised by routes);
- `HTTPException` (404 route, 405);
- `RequestValidationError` (422 `validation_failed`, with each failing field's location and
  message but **not the rejected value**, which may be a pasted secret);
- `DomainError` (status from `DOMAIN_STATUS`);
- any other exception (500 `internal_error`).

Three upload codes split the old single `unsafe_upload`:

| Code | Status | Meaning |
|---|---|---|
| `unsafe_upload` | 413 | a limit was exceeded, or the content was refused (macros, zip bomb, nesting) |
| `unsupported_upload_type` | 415 | wrong extension, or a MIME that contradicts it |
| `unreadable_upload` | 400 | a supported type that could not be read |

### 3. Routes are thin; the use cases are below HTTP

Each route maps HTTP to one application use case and the result to a response model
(`interfaces/api/presenters.py`, pure mapping). The use cases are:

- `run_control.py`:
  - `ValidateInputs` plans only;
  - `StartRun` checks options, plans and enqueues — the one action that leads to requests;
  - `CancelRun` cancels jobs, then sets `CANCELLED` (409 when the run is already closed);
  - `ResumeRun` reclaims expired leases for an open run, or requeues failed and cancelled jobs
    and reopens the run (409 when the run is `COMPLETED` or nothing can be resumed).
- `stored_results.py` `StoredResults` rebuilds a stored origin through the same pure
  `interpret_execution` the live path uses, plus the passive `diagnosis_from_attempts`. It makes
  no request. What it cannot know, it leaves out and says so:
  - the ladder's skipped adapters and its stop reason;
  - an input's duplicate rows;
  - a catalogue change since the run (reported as `catalogue_note`).
- `reanalyse_origin.py` rebuilds the analysis and re-stores the parse and the projections. No
  network.
- `adapter_status.py` `ReportAdapters`:
  - lists every rung with its availability, never asking one to fetch;
  - with `check_health`, launches a *present* browser once, under a lock;
  - reports a plain rung's health as "not run".

### 4. Refused options (decision 1)

`unsupported_options` refuses, with a reason naming open issue 38:

- `discover_hosts`, `include_http_variant`, `include_www_variant` and `include_history` on a
  queued run;
- any `adapters` list that is not exactly the configured ladder. A caller cannot choose or enable
  a rung; Camoufox stays off unless the operator turned it on.

All reasons are returned together as one 422 `option_not_supported_on_queued_run`. No run is
created. `ignore_cache` is accepted, because the queued path never reuses an earlier retrieval.

### 5. The worker in the lifespan (decision 2)

When `server.run_worker` is true (the default, also in `.env.example`), the lifespan starts one
`JobWorker`. It does so only when the database is reachable and at the migration head; otherwise
`/readyz` names the problem.

On shutdown the lifespan sets `stop` and waits up to 30 s for the drain, then cancels.
`worker_running` is cleared when the task ends for any reason, so `/readyz` reports a dead worker
honestly. One process only (issue 39, decision 5).

### 6. Filtering by verdict needs a bot (decision 3)

`GET /runs/{id}/origins?bot_verdict=…` without `bot` is 422 `bot_required`. With a bot, the filter
is a subquery on `origin_bot_policies` by lower-cased token. `policy_status` and `provider` filter
the origin row; `provider` is the provider the diagnosis *indicated* (never confirmed), now stored
with the origin.

### 7. Uploads (decision 4)

`infrastructure/inputs/upload.py` `read_upload` reads the following and only yields numbered rows:

- TXT;
- CSV (a URL-like header picks the column);
- XLSX (read-only; formulas never evaluated, their text is passed on and rejected by the planner);
- YAML (`safe_load`);
- JSON.

Limits are checked before parsing:

- the extension, and a contradicting MIME;
- `.xlsm` and `vbaProject.bin`;
- ZIP member count, inflated size and compression ratio;
- nesting depth;
- size;
- row count (refused, never truncated).

`POST /inputs/upload` returns the same plan as `/inputs/validate`. It never creates a run.

### 8. Exports

Exports are Stage 9c. Until then the export routes answer 501 problem+json naming the stage. No
other route answers 501.

## Consequences

- With a key configured, every API call must authenticate, including the OpenAPI document and the
  Swagger page. A browser opening `/api/v1/docs` without a header gets a 401. That is deliberate
  (ADR 0005: everything under `/api/v1` is protected).
- `content_validity` is not on the stored origin row. Listings leave it empty;
  `GET /origins/{id}` rebuilds and fills it. `AnalysisOut.content_validity` became optional,
  because "no body was received" has no truthful validity.
- A rebuilt analysis is recomputed under the *current* parser and catalogue. The parser version is
  in the response; a catalogue change is stated in `summary_points`.
- The CLI's `adapters` command keeps its own printer, because it also runs the browser
  JavaScript self-test. It calls the same `availability()` and `health()`, so the two cannot
  disagree on facts.
- Open issue 39 is unchanged.
