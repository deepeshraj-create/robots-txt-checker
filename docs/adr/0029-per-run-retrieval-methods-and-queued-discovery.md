# ADR 0029: Per-run retrieval methods, and discovery and history on the queued path

Status: proposed (awaiting review)

## Context

Two limits of the queued path (ADR 0021, ADR 0022) blocked the dashboard workflow the
product owner asked for on 2026-12-10:

1. A queued run had to use exactly the configured ladder. The dashboard showed the four
   retrieval methods (http, curl_cffi, Playwright, Camoufox) as checkboxes, then refused any
   choice other than the configuration. The owner asked for the methods to be selectable
   per run, in a chosen order, and for each origin to record which methods were chosen,
   tried, skipped and why.
2. Discovery of additional hosts, the http/www variants and archived history ran only on
   the CLI's synchronous path. A queued run refused them with a 422 (open issue 38).

The Stage 9b rule "a run cannot choose or enable a rung" was decided with the user before
Stage 9b. The 2026-12-10 instruction replaces it; that change is recorded here so the
product owner can confirm it at review.

## Decision

**Methods.** `RunRequest.adapters` is optional. `None` means the configured ladder, and
`StartRun` records the resolved list with the run (`options.adapters`), so the run can say
and repeat which methods it used even if the configuration changes. Any non-empty list
without repeats is accepted, in the order given. `Container.ladder_for(names)` builds one
`AdapterLadder` per selection and shares one adapter instance per rung across ladders
(`_rung`), so there is still one connection pool and one browser per rung per container,
and every rung still gets the one `RetrievalPolicy`, SSRF guard and rate limiter.

Choosing a method changes nothing about what it may do:

- `may_escalate` is unchanged: a later method is tried only after `TIMEOUT`,
  `CONNECTION_FAILURE` or `TLS_FAILURE`; a challenge, a 403 or a 429 stops at the method
  that met it (`test_selected_rungs_escalate_only_on_no_answer_and_stop_on_a_challenge`);
- browsers still abort every request that is not the target robots.txt;
- Camoufox with no `retrieval.browser_allowed_hosts` is still confined to loopback, so
  choosing it for a real origin records a skip, never a request.

A rung the ladder could not use (not installed, host not allowed, failed to launch) is
stored with the origin as `origins.skipped_adapters` (`[[adapter, reason], ...]`, migration
`b7e3c1d9a2f4`, nullable: `NULL` on older rows means "not recorded"). The API (`OriginOut.
skipped_adapters`, `RunOut.adapters`) and the dashboard's run page and Retrieval tab show
them. A skipped method is never an attempt and never a success.

The dashboard form adds an optional "Order" field (comma-separated names). An unknown name,
or no method at all, is refused on the form.

**Discovery and history.** The run records the `DiscoveryOptions` and `HistoryOptions` it
was created with (`options.discovery`, `options.history`). The dashboard and API switches
map onto them as the CLI's `--discover` and `--variant` do: any switch turns discovery on,
and each variant switch adds only its own variant. The input's job then:

1. analyses the input and runs discovery from its evidence as the run recorded it;
2. stores it;
3. collects the input's history if the run asked for it (archives only, through
   `check_archive_request`, never about an IP or a single-label name: ADR 0017, ADR 0019);
4. queues each additional origin discovery planned as a job of its own.

The job payload says an origin is `additional`, with the host evidence that named it. Its
job uses discovery off (one hop: ADR 0015) and collects no history (ADR 0019). Jobs are
keyed by origin, so an origin already queued in the run (an input that discovery also
names) is never queued twice. `FinishRunWhenDone` counts inputs only, so an additional
origin neither completes nor fails the run, as on the synchronous path.

## Consequences

- Open issue 38 is resolved. Tests: `tests/integration/test_queued_run.py` (discovery
  analyses the evidenced host one hop only, two requests, no bait; history for the input
  only, with labelled fake archives; the payload round-trips an additional origin).
- `test_run_control.py` and the API/dashboard refusal tests now assert the new rules: the
  four switches are accepted; an empty or repeated method list is a 422.
- A history collection that crashes after the origin is stored is not retried: the
  retried job finds the origin stored and completes. The origin keeps
  `historical_status=not_requested`. Recorded in `docs/LIMITATIONS.md`.
- Per-method timeouts are not implemented: one `retrieval.timeout_seconds` applies to every
  method. Retries remain the queue's (crash only) and the circuit breaker's; a refusal is
  never retried.
