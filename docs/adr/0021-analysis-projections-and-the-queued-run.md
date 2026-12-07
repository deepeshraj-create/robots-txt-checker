# ADR 0021 — Analysis projections, the job worker and the queued run

- **Status:** proposed (Stage 9a, 2026-12-06), awaiting review; implemented in commit `97e2e21`
- **Builds on:** [ADR 0004](0004-db-backed-asyncio-job-queue.md) (DB-backed queue, leases,
  idempotency key), [ADR 0007](0007-evidence-storage-and-projections.md) §6 (analysis child tables
  deferred), [ADR 0020](0020-the-analysis-engine-rules-bots-and-rfc-conformance.md) §6 (analysis
  results recomputed from stored bytes), [ADR 0009](0009-adapter-ladder-and-browser-leash.md)
  (the ladder and the browser leash), [ADR 0012](0012-http-headers-rate-limiting-and-our-own-behaviour.md)
  (one rate limiter, the circuit breaker)

## Context

Stage 9 adds the API's run endpoints and the dashboard. Both need two things that did not exist:

1. **Queryable analysis.** Stage 8 computes per-rule analysis, per-bot verdicts and findings, but
   stored only the origin row and its JSON. "Which origins in this run block GPTBot?" needed every
   origin's analysis to be recomputed.
2. **A run that is not one blocking call.** `SqlJobQueue` (ADR 0004) had leases, heartbeats,
   reclaim and backoff, but no worker consumed it. `AnalyseRun` analyses a whole plan in a
   single call, which suits the CLI and not an HTTP request.

Two settings were also present but unused (open issues 26 and 27):
- `retrieval.global_concurrency` and `retrieval.browser_concurrency`;
- the rate limiter's circuit breaker, which nothing fed with failures.

## Decision

### 1. Four projection tables, written in the same transaction as the origin

`origin_groups`, `origin_rules`, `origin_bot_policies` and `origin_findings` are added by
migration `65f9f365e9b2`. The migration is reversible: its downgrade drops the four tables, and
`tests/integration/test_migrations.py` steps it down and up again.

- Each row carries the `analysis_profile` it was computed under.
- They are a **projection**, not evidence. They are rebuilt from the analysis by the pure
  function `application/analysis_projection.py` `project_analysis`.
- `put_origin_projection` *replaces* an origin's rows; it never patches them.
- An origin with no readable robots.txt has no projection. "No rows" means "nothing was read",
  never "nothing is disallowed".
- `origins_with_bot_verdict(run_id, token, verdict)` is the cross-origin query the tables exist
  for. It is indexed on `(token, verdict)`.
- A `BotVerdict` still travels with the origin's `EffectivePolicyStatus`: the query joins the
  origin row.

### 2. A job worker (`application/use_cases/job_worker.py`)

`JobWorker` claims leased jobs and runs one handler per job type. Its guarantees each have a test
in `tests/integration/test_job_worker.py`:

- A job is only run under a lease. A heartbeat renews the lease every `lease_seconds / 3`.
- **Lost lease:** the handler is cancelled and *nothing is recorded*, because another worker may
  hold the job now.
- **Handler outcomes:**
  - `done`
  - `retry` (transient; backoff through `backoff_delay`, until `max_attempts`)
  - `fail` (permanent)
  - `defer` (back in the queue at a time, **no attempt spent**; `SqlJobQueue.defer` is new)
- An unexpected exception counts as `retry`.
- **Graceful drain:** on stop nothing new is claimed. In-flight jobs get `drain_seconds`; the
  rest are cancelled and their leases released.
- Expired leases are reclaimed on each idle pass.
- At most `concurrency` jobs run at once.

### 3. The queued run (`application/use_cases/queued_run.py`)

- **`EnqueueRun`** opens the run `PENDING` and enqueues one `RETRIEVE_ROBOTS` job per input
  origin.
  - The payload carries the origin key and its input provenance.
  - `resource_id` is the SHA-1 hex digest of the origin key. The column is `String(40)` and a
    hostname can be 253 characters, so the digest keeps the idempotency key exact on every
    backend. This is not a security use.
- **`AnalyseQueuedOrigin`** handles each job, in this order:
  1. The run is missing: the job fails.
  2. The run is closed: the job is done.
  3. **The origin is already stored: the job is done and nothing is sent.** A lease that expired
     after the commit cannot cause a second request.
  4. The run's options are rebuilt from what the run recorded. If the configured bot catalogue
     is not the one the run was created with, the job fails instead of guessing.
  5. The host's circuit breaker is open: the job is deferred and nothing is sent.
  6. Otherwise the origin goes through the same `AnalyseOrigin` as every other path: the same
     SSRF guard, redirect validation, allow-lists, rate limiter, `hold` and ladder.
- **Every stored result is `done`.** A challenge, a refusal or a timeout is evidence about the
  origin, not a job failure, and is never retried by the queue. Only a crash before the commit
  is retried.
- **`FinishRunWhenDone`** closes the run once no job is pending.
  - `COMPLETED` only when every input origin's rules apply.
  - Otherwise `COMPLETED_WITH_FAILURES`, which includes an origin whose job failed outright.

### 4. The circuit breaker is fed, on the queued path

- After each analysis, a status in `TRANSIENT_STATUSES` calls `note_failure(host)` and any other
  status calls `note_success(host)`. `TRANSIENT_STATUSES` is timeout, connection failure and
  server error.
- `RateLimiter` gained the two methods. `TokenBucketRateLimiter` already implemented them.
- An open breaker **defers**; it never escalates. This sits alongside `may_escalate` and does
  not change it.

### 5. Concurrency settings are used

- `global_concurrency` sizes the worker.
- `browser_concurrency` sizes one `asyncio.Semaphore` that the container shares between every
  browser rung (Chromium and Camoufox). `BrowserRetrievalAdapter.fetch` waits for a slot before
  the attempt starts, so waiting is not timed as fetching.
- Per-host politeness is unchanged: one request in flight per host (`hold`), and at most one per
  second by default.

## What the queued path does not do (yet)

- **Discovery of additional origins** is not run. An origin's own Sitemap/Host/redirect evidence
  is still *recorded*, never fetched, exactly as on the synchronous path.
- **History collection** is not run.

Both stay on the synchronous path (`AnalyseRun`, the CLI) until Stage 9b decides how a queued run
asks for them. This is recorded in `docs/LIMITATIONS.md`.

## Options considered

- **Keep analysis JSON only and query it in Python.** Rejected: every dashboard filter would
  recompute every origin.
- **Store the projection as evidence.** Rejected: evidence is immutable and content-addressed,
  and the projection changes whenever the analyser's version changes.
- **Retry a challenged or refused origin through the queue.** Rejected: it is a retry loop that
  tries again when a server says no, which is exactly what ADR 0009 refuses.
- **A third-party task queue (Celery, arq, RQ).** Rejected: ADR 0004 already chose the database
  queue, and no new dependency was needed.

## Consequences

- The breaker is process-local memory. Two worker processes do not share breaker state, so each
  must trip on its own. The per-host rate limit is likewise per process. Stage 9a runs one worker
  per process and documents this; a multi-process deployment needs a shared limiter first.
- The "already stored" check prevents a second request when a lease expired after the commit.
  It cannot recall a request already in flight when a lease is lost mid-request: the handler is
  cancelled at the next heartbeat, but the one request it started may complete. With a
  60-second lease, this needs a single request to outlive its 20-second heartbeat interval and
  the lease to be reclaimed meanwhile. It is bounded to one extra request for that robots.txt.
- Issue 28 (aiosqlite worker thread) is not caused by the worker. The conftest guard
  `no_aiosqlite_connection_outlives_its_test` fails any test that leaves a connection open,
  including the new worker tests.
