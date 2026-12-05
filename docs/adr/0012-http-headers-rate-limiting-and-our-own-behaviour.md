# 0012 — HTTP, headers, rate limiting and our own behaviour

Date: 2026-12-05
Status: accepted
Stage: 6c

## Context

Stage 6c reimplements six legacy capabilities (`docs/AUDIT.md` §5) and closes
one legacy defect (§8):

| Id | Legacy | New |
|---|---|---|
| CF-16 | `diagnostics/headers.js` | `domain/diagnostics/http_headers.py` |
| CF-17 | `diagnostics/http.js` | `domain/diagnostics/http.py` |
| CF-18 | `parseRetryAfter` | `http_headers.parse_retry_after`, used by every adapter |
| CF-19, CF-20 | `diagnostics/ratelimit.js` `analyzeRateLimit`, `nextDelayMs` | `domain/diagnostics/rate_limit.py` |
| CF-21 | `DomainScheduler` | `infrastructure/system.py` `TokenBucketRateLimiter` |
| CF-22 | `diagnostics/behavior.js` | `domain/diagnostics/behaviour.py` |
| R-13 | two independent schedulers | one limiter, constructed once |

The legacy modules were written to grade *other people's* crawlers. In this
system we are the crawler, and the hard scope and politeness rules apply to us.
That single change of perspective is behind most of the departures below.

## Decision

Each item is asserted by the named test.

### Headers (CF-16, CF-18)

1. **The request-header analysis is a self-check.** Every request finding
   carries `EvidenceBasis.OUR_OWN_BEHAVIOUR` at `Confidence.CONFIRMED` — we
   know what we sent — and concerns something this deployment controls.
   `test_every_request_finding_is_about_us_and_not_about_them`.
2. **`http_headers.py` never reports who is in front of the origin.** The legacy
   reported `server`, `cf-ray` and `cf-mitigated` in three modules. Provider
   identity is `providers.py`'s answer; challenge class is `challenges.py`'s.
   `test_this_module_never_reports_who_is_in_front_of_the_origin`.
3. **Only problems are reported.** A clean request produces an empty tuple.
   `test_a_correctly_configured_request_produces_no_findings`.
4. **`Retry-After` accepts all three HTTP-date forms** (RFC 9110 §5.6.7), via
   `email.utils.parsedate_to_datetime`, a naive date read as UTC. The legacy
   gate admitted IMF-fixdate only; a rejected header records no wait, so the
   stricter parser was the impolite one.
   `test_all_three_http_date_forms_are_accepted`.
5. **The parser does not cap the value.** The bound belongs to the limiter
   (`max_retry_after_seconds`, 300 s). `RETRY_AFTER_SANE_LIMIT` only decides
   when a human is told the two numbers differ.
   `test_the_parse_does_not_cap_what_the_header_asked_for`.
6. **The adapters use that parser.** The delta-seconds-only
   `evidence.retry_after_seconds` now delegates to `parse_retry_after` with the
   adapter's injected clock, so an HTTP-date `Retry-After` reaches the limiter.
   `tests/unit/test_retry_after.py::test_the_adapter_helper_reads_an_http_date`.
7. **`x-forwarded-for` is not a proxy signal** on a response: origins echo it
   from their own load balancer. `test_x_forwarded_for_is_not_treated_as_a_proxy_signal`.

### HTTP layer (CF-17)

8. **404 and 410 are `Severity.INFO`.** RFC 9309 §2.3.1.3: an unavailable
   robots.txt allows access; "no robots.txt" is a complete answer.
   `test_a_missing_robots_txt_is_information_and_not_a_failure`.
9. **A redirect whose target is not a `/robots.txt` is `Severity.ERROR`**,
   because whatever is at the end is site content this system may not read.
   No legacy counterpart; it exists because of the hard scope rule.
   `test_a_redirect_away_from_robots_txt_is_an_error_because_the_target_is_site_content`.
10. **Redirect-chain evidence is the shape plus both ends**, not the full join,
    which would pass the 200-character evidence cap mid-URL.
    `test_a_chain_longer_than_the_budget_is_reported_with_its_shape_and_both_ends`.
11. **`validate_observation` refuses a cookie value on the request side too**,
    rather than stripping it: a value that reached a diagnosis means redaction
    upstream failed. `test_a_cookie_value_in_a_request_header_is_refused_rather_than_stripped`.

### Retry policy (CF-19, CF-20)

12. **`stop` is derived from the delay**, so the legacy's "not retryable, no
    delay, not stopped" cannot be constructed.
    `test_stop_and_the_delay_can_never_disagree`.
13. **Jitter is a parameter in `[-1, 1]`, not a random call**, keeping the
    domain pure and the "never shrinks" and "cap holds" properties checkable at
    both extremes. `test_the_delay_grows_with_the_attempt_whatever_the_jitter`,
    `test_the_cap_holds_even_when_the_raw_growth_would_pass_it`.
14. **A refusal (401, 403, 451) is never retried**, even with a `Retry-After`.
    `test_a_refusal_is_never_retried_at_any_backoff`.
15. **A `RetryPolicy` that could speed us up is refused at construction.**
    `test_a_policy_that_could_speed_us_up_is_refused_at_construction`.

### The limiter (CF-21, R-13)

16. **The interval is a floor and is never jittered.** Jitter lives only in
    `backoff_delay`. Downward jitter on the floor is a request sooner than the
    promised one per second.
    `test_cf_21_the_interval_is_a_floor_and_is_never_jittered_downward`.
17. **Spacing and an in-flight cap are different promises, and the limiter
    keeps both.** Spacing bounds request *starts*; with a five-second response
    and a one-second interval, spacing alone allows five open requests on one
    host. `TokenBucketRateLimiter.hold(host)` is a per-host semaphore
    (`max_in_flight_per_host`, default 1) that `AnalyseOrigin` holds around the
    whole ladder for the origin's host. Redirect hops to the *same* host still
    call `acquire` inside it, which uses a different lock, so there is no
    self-deadlock. The legacy default was two in flight; ours is one, matching
    `BehaviourLimits.max_concurrent_per_host`.
    `test_cf_21_the_in_flight_cap_holds_per_host`.
18. **Cancellation releases everything**: a caller cancelled while sleeping in
    `acquire`, queued behind the lock, or holding a slot leaves the host usable
    and does not push the next caller back.
    `test_cf_21_cancelling_a_sleeping_acquire_releases_the_host` and two siblings.
19. **One limiter, constructed in one place.** Wiring is asserted for every rung
    the ladder can return, and an AST scan asserts `TokenBucketRateLimiter(` is
    called only in `interfaces/composition.py`: the legacy defect was a second
    construction site, so the regression test is about construction sites.
    `test_r_13_the_limiter_is_constructed_in_exactly_one_place`.
20. **The limiter's clock is the `Clock` port**, not `SystemClock`, so a test
    proves the waiting without waiting.

### Our own behaviour (CF-22)

21. **The advice is a closed set** (`POLITE_REMEDIATIONS`), every sentence of
    which asks for less traffic; `_finding` raises on anything else.
    `test_the_advice_this_module_can_give_is_closed_and_entirely_about_asking_for_less`.
22. **`BehaviourLimits` defaults are our policy** (1 req/s per host, one at a
    time), not the legacy's 60/min, 4 concurrent, 250 ms floor.
23. **The burst threshold is derived from the per-minute budget.**
    `test_the_burst_threshold_follows_the_budget_rather_than_being_a_separate_knob`.
24. **One millisecond of slack on the floor** (`FLOOR_TOLERANCE_SECONDS`), so a
    limiter landing either side of exactly one second is not reported broken.
    `test_a_burst_cannot_fire_under_the_default_floor_and_can_under_a_shorter_one`.
25. **Concurrency counts opens before closes at equal instants**, so a request
    with no duration counts as one, not zero.
    `test_a_request_with_no_recorded_duration_cannot_inflate_the_concurrency`.
26. **Two legacy checks are dropped**: `endpoint.concentration` (100% of our
    traffic goes to `/robots.txt`, correctly) and the module's own URL parsing
    (`RequestRecord` takes host and path already split).

## Options considered for the in-flight cap (item 17)

1. **Leave it to the job worker's concurrency.** Today `AnalyseRun` is
   sequential, so in-flight is one anyway. Rejected: it is true by accident,
   and Stage 9 makes the worker concurrent — the cap would vanish silently then.
2. **Hold a slot inside each adapter around each hop.** Rejected: a same-host
   redirect would need a second slot while holding the first, and every adapter
   would have to get it right.
3. **One `hold(host)` around the ladder in `AnalyseOrigin`** (chosen). One call
   site, outside the adapters, keyed by the origin's host.

## Consequences

- The `RateLimiter` port gains `hold(host)`. Every implementation must provide it.
- The circuit breaker exists and is tested (`note_failure`, `note_success`,
  `is_tripped`), but **nothing outside the tests calls it yet**. Wiring it to
  the ladder is orchestration work and is deferred to Stage 6e (PROGRESS open
  issue 26, LIMITATIONS).
- `settings.retrieval.global_concurrency` and `browser_concurrency` are still
  read by nothing; they become live when the worker runs origins concurrently
  (Stage 9, open issue 27).
- Breaking change: `ResponseObservation(redirect_locations=…)` no longer
  constructs; pass `redirect_hops`. `redirect_locations` remains a property.
