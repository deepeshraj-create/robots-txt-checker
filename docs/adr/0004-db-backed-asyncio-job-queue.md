# 0004 — A DB-backed asyncio job queue inside the monolith

- **Status:** accepted
- **Date:** 2026-12-04

## Context

Runs are long and bursty: a batch of 1,000 origins at ≤ 1 request/second per host, with optional
browser escalation. Jobs must survive a restart, never double-fetch an origin, and never let one bad
origin abort the batch. The legacy system used an in-process runner writing results to JSON files
(`src/robots/jobs.js`), which worked but gave no resumability, no leases and no durable state
(AUDIT.md R-11).

The brief's default is a DB-backed asyncio queue inside the monolith, with Celery or Redis only if
an ADR justifies them.

## Options considered

1. **DB-backed asyncio queue in-process** (the brief's default).
2. Celery + Redis.
3. `asyncio.Queue` in memory, as the legacy did.

## Decision

**Option 1.** A `jobs` table is the queue. Workers are asyncio tasks in the same process.

- **Identity and idempotency.** A job is keyed `(run_id, origin_id, resource_id)` with a unique
  constraint, so enqueueing twice is a no-op and a retried job cannot double-fetch.
- **Leases.** A worker claims a job with a conditional update (`status='pending' → 'leased'`,
  `lease_owner`, `lease_expires_at`) and heartbeats while it works. An expired lease is reclaimable,
  so a crashed worker's jobs resume rather than hang. On SQLite the claim runs inside an
  `IMMEDIATE` transaction; on Postgres it uses `FOR UPDATE SKIP LOCKED`.
- **Retries.** Jittered exponential backoff, bounded attempts, **transient errors only**. A refusal
  or a challenge is a result, not a failure, and is never retried.
- **Resumability.** Run state lives entirely in the DB, so `POST /runs/{id}/resume` picks up exactly
  what is unfinished.
- **Isolation.** A job failure marks that job and continues the run. Per-origin circuit breakers and
  global plus per-adapter concurrency limits (browser default 2) are enforced by the orchestrator.
- **Shutdown.** SIGINT/SIGTERM stops claiming, waits briefly for in-flight work, then releases
  leases so nothing is stranded.

## Rationale

Redis and a broker would add two deployment dependencies and a second source of truth for state that
already has to be in the database for the API, the dashboard and resumability. At this scale — one
operator, batches of thousands, politeness limits that cap throughput far below what a broker
relieves — the queue is not the bottleneck; the 1 req/s per host is. Keeping the queue in the
database means one backup, one migration path, and the job list is queryable with the same session as
everything else.

## Consequences

- Single-process by default. Horizontal scaling would need the Postgres backend and the
  `SKIP LOCKED` path; the design allows it but Stage 10 will not prove it.
- Polling the `jobs` table costs a small amount of idle DB traffic. Mitigated with a short backoff
  when the queue is empty and an in-process wake-up signal on enqueue.
- The lease/heartbeat logic is ours to test: crash-mid-job, expired-lease reclaim, double-claim and
  graceful-drain each need an integration test before Stage 9 closes.
- SQLite writer serialisation is a real limit under heavy concurrent writes. WAL mode plus short
  transactions mitigate it; the Postgres path exists for anything heavier and is tested in CI.
