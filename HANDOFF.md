# HANDOFF — Robots.txt Intelligence Platform rebuild

**Written:** 2026-12-05, at the moment the session was stopped for handover.
**Purpose:** let a different Claude account resume at the exact point this session stopped,
without repeating finished work and without re-deriving any decision.

Read this file, then `docs/PROGRESS.md`, then `CLAUDE.md`. `docs/PROGRESS.md` remains the
long-term source of truth; this file is the snapshot of the uncommitted moment.

---

## 1. Where things stand in one paragraph

Stages 0–5b are complete and committed. Stage 6 (the Cloudflare Master Agent) is in flight:
**6a (pure diagnostics core)** and **6b (network, DNS, TLS and the active probe)** are complete
and committed. **Stage 6c** — HTTP, headers, rate limiting and our own behaviour — is **written
but not committed**. Its *pure domain half* (CF-16, CF-17, CF-18, CF-19, CF-20, CF-22) is
finished, tested and green. Its *infrastructure half* (**CF-21** and **R-13** — testing the real
`TokenBucketRateLimiter` for concurrency, cancellation and stop conditions, and proving one
limiter is shared by every adapter) has **not been started**. Stages 6d, 6e and 7–11 have not
been started.

Nothing is committed from this session. Nine new files and three modified files are in the
working tree, unstaged.

---

## 2. Git state, exactly as it is

```
HEAD = 7194701  feat(stage6b): network, DNS and TLS diagnosis, and the active probe
        c64c7d7  fix(status): one implementation of the escalation rule
        b84a01f  feat(stage6a): the pure diagnostics core
        055f350  test(stage6): make the capability inventory machine-checked
        6ff080e  fix(retrieval): bound each curl hop, and stop blaming the origin for a dead browser
        61fb168  docs: record Stage 5b — ADR 0009, the new limitations, Gate 5b
```

`git status --short` at handover:

```
 M src/robots_intel/domain/diagnostics/observation.py
 M tests/unit/test_capability_matrix.py
 M tests/unit/test_challenge_classification.py
?? src/robots_intel/domain/diagnostics/behaviour.py
?? src/robots_intel/domain/diagnostics/http.py
?? src/robots_intel/domain/diagnostics/http_headers.py
?? src/robots_intel/domain/diagnostics/rate_limit.py
?? tests/unit/test_header_analysis.py
?? tests/unit/test_http_layer.py
?? tests/unit/test_own_behaviour.py
?? tests/unit/test_rate_limit.py
?? tests/unit/test_retry_after.py
```

There is **no git remote** (open issue 12), so CI has never run. Do not `reset`, `stash`,
`checkout --` or `clean` — every line above is the session's unsaved work.

---

## 3. Files created this session (all untracked, all passing their own tests)

| File | Lines | What it is | Audit ids |
|---|---|---|---|
| `src/robots_intel/domain/diagnostics/http_headers.py` | 653 | Header hygiene on both sides. Request half is a **self-check** on our own configuration; response half reports framing only. Owns `parse_retry_after`. | CF-16, CF-18 |
| `src/robots_intel/domain/diagnostics/http.py` | 548 | Status line, timing, size, and the redirect chain hop by hop. | CF-17 |
| `src/robots_intel/domain/diagnostics/rate_limit.py` | 404 | `RetryPolicy`, `backoff_delay`, `next_delay`, `analyse_rate_limit`, `RateLimitDiagnosis`. | CF-19, CF-20 |
| `src/robots_intel/domain/diagnostics/behaviour.py` | 445 | Our own request history judged against our own policy, with a closed set of remediations. | CF-22 |
| `tests/unit/test_retry_after.py` | 117 | All three HTTP-date forms, delta-seconds, malformed values. **22 passed.** | CF-18 |
| `tests/unit/test_header_analysis.py` | 450 | **51 passed.** | CF-16 |
| `tests/unit/test_http_layer.py` | 365 | **42 passed.** | CF-17 |
| `tests/unit/test_rate_limit.py` | 379 | **60 passed.** | CF-19, CF-20 |
| `tests/unit/test_own_behaviour.py` | 365 | **25 passed.** | CF-22 |

## 4. Files modified this session

| File | Change | Why |
|---|---|---|
| `src/robots_intel/domain/diagnostics/observation.py` | +107/−20. Added `RedirectHop`, `RequestObservation`; `ResponseObservation.redirect_locations` is now a **property** derived from a new `redirect_hops` field; added `elapsed_ms` and `body_bytes`; `Observation.request`; `validate_observation` now refuses a cookie value on the **request** side too, via a new `_refuse_cookie_values` helper. | CF-16 needs a request side; CF-17 needs per-hop statuses, timing and size. |
| `tests/unit/test_challenge_classification.py` | Its `response()` helper now builds `redirect_hops=` instead of `redirect_locations=`, and imports `RedirectHop`. | Follows the field rename. Behaviour unchanged; still passes. |
| `tests/unit/test_capability_matrix.py` | Removed CF-16, CF-17, CF-18, CF-19, CF-20 and CF-22 from `NOT_YET`; rewrote the CF-21 entry to say the pure half is done and this is the infrastructure half. | The ledger fails if an id is covered and still listed. |

**Breaking change to know about:** `ResponseObservation(redirect_locations=…)` no longer
constructs. Pass `redirect_hops=(RedirectHop(status=…, location=…), …)`;
`redirect_locations` is still readable as a property. Only
`tests/unit/test_challenge_classification.py` and `domain/diagnostics/challenges.py` touched it,
and both are already updated/compatible.

---

## 5. Verification actually run in this session

These are real results from commands run in this session. Nothing below is estimated.

| Command | Result |
|---|---|
| `uv run pytest -q` | **1931 passed, 20 skipped, 79 deselected in 187.41s** |
| `uv run ruff check .` | `All checks passed!` |
| `uv run ruff format --check .` | `161 files already formatted` |
| `uv run mypy --strict src tests scripts` | `Success: no issues found in 139 source files` |
| `uv run lint-imports` | `Contracts: 4 kept, 0 broken.` |
| `uv run python scripts/export_openapi.py --check` | `docs\api\openapi.json is up to date.` |
| `uv run pytest -m nocrawl` (as part of a 471-test subset run) | `471 passed, 20 skipped, 40 deselected` — the `tests/nocrawl/` directory was included in that run and was green |

### Not run, and therefore not claimed

- **Coverage has not been re-measured since Stage 6b.** `uv run pytest --cov --cov-fail-under=85`
  and `uv run coverage report --include="*/domain/robots/*" --fail-under=95` were **not run**
  after the Stage 6c modules were added. The last recorded figures (Stage 6b, committed) were
  **91% overall** and **98% for the parser**. The four new modules add ~1,800 lines of source;
  the overall figure will have moved and is **unknown**. Run both before committing.
- `uv run pytest -m "nocrawl and browser"` and `-m "nocrawl and camoufox"` were not run.
- No Gate 6 report has been produced; Stage 6 is not finished.

### One intermittent failure observed, then not reproduced

`tests/unit/test_robots_parser.py::test_the_parser_never_raises_on_arbitrary_bytes` failed **once**
with:

```
hypothesis.errors.FlakyFailure: ... produces unreliable results:
Failed on the first call but did not on a subsequent one
hypothesis.errors.DeadlineExceeded: Test took 333.89ms, which exceeds the deadline of 200.00ms
Unreliable test timings! On an initial run this test took 333.89ms ... on a subsequent run 1.14 ms
```

It is a **cold-start timing flake in Hypothesis's deadline**, not a logic failure, and it did
**not** recur in the final full run (1931 passed). It is pre-existing and unrelated to Stage 6c.
Worth fixing with `@settings(deadline=None)` on that test, or a project-wide Hypothesis profile,
before CI exists — a flake that only fires on a cold machine is exactly the kind CI finds first.
Not fixed here, because the session was stopped.

---

## 6. The remaining checklist, in order

### 6c — finish it (the only work that is half-done)

1. **CF-21 — the per-domain limiter, tested.** `TokenBucketRateLimiter`
   (`src/robots_intel/infrastructure/system.py:86`) has **no test file at all**. Write
   `tests/integration/test_rate_limiter.py` (it needs `asyncio`, so integration rather than
   unit) proving, with a fake `Clock` so nothing actually sleeps:
   - concurrent `acquire()` calls for one host are serialised and spaced by at least `interval`;
   - different hosts do not block each other;
   - `note_retry_after` holds a host off, and is **bounded** by `max_retry_after_seconds`
     (default 300 s) — a hostile or mistaken header cannot stall a run;
   - the circuit breaker trips after `failure_threshold` (5) failures and recovers after
     `breaker_seconds` (60);
   - **cancellation**: cancelling a coroutine waiting in `acquire()` releases the per-host lock
     and does not leave the host permanently blocked. This is the one behaviour most likely to
     be actually broken — check it rather than assuming.
   - the interval is a **floor** and is never jittered downward; jitter lives only in
     `backoff_delay` (CF-20). Say so in a test, because "add jitter to the limiter" is the
     obvious-looking change that would break the promise.
2. **R-13 — one limiter, used by every adapter.** Assert it two ways:
   - build a `Container` and check `adapter.rate_limiter is container.rate_limiter` for **every**
     rung the ladder returns (`retrieval_ladder()`; the adapters are constructed in
     `src/robots_intel/interfaces/composition.py:140-210`);
   - a source scan asserting `TokenBucketRateLimiter(` is constructed **only** in
     `interfaces/composition.py` — the legacy defect was two independent schedulers, so the
     regression test has to be about construction sites, not just about one wiring.
3. **Repoint the partial parser.** `retry_after_seconds` in
   `src/robots_intel/infrastructure/retrieval/evidence.py:401` still parses delta-seconds only
   and carries a `"""Deliberately partial"""` docstring. Replace its body with a call to
   `domain.diagnostics.http_headers.parse_retry_after(value, now=clock.now())` and delete the
   caveat. Its two call sites are `infrastructure/retrieval/browser.py:486` and
   `infrastructure/retrieval/curl.py:310`, each followed by
   `self.rate_limiter.note_retry_after(host, retry_after)`. **Note:** the pure parser needs a
   `now`, and those call sites have a `Clock` — pass it through rather than reaching for
   `datetime.now()`. Until this is done, CF-18 is proven in the domain but the *adapters* still
   ignore an HTTP-date `Retry-After`.
4. **Remove CF-21 and R-13 from `NOT_YET`** in `tests/unit/test_capability_matrix.py` once their
   tests name the ids.
5. **Measure coverage** (both commands) and fix any shortfall.
6. **Write ADR 0012** covering the Stage 6c decisions listed in §8 below.
7. **Update `docs/PROGRESS.md`** with a Stage 6c section, new decision rows (the last used number
   is **41**) and any new open issue (the last used number is **24**). Update
   `docs/LIMITATIONS.md` and `docs/REUSED_COMPONENTS.md` (departures at 6c).
8. **Commit.** Suggested message:
   `feat(stage6c): HTTP, headers, rate limiting and our own behaviour`.

### Then, in order

- **6d — browser and JavaScript diagnostics:** CF-23, CF-24, CF-25, CF-27, CF-28, CF-29.
- **6e — orchestration and reporting:** CF-32 … CF-38, CF-41 … CF-45, plus R-08. This is also
  where the diagnostics core finally gets **wired** to a report, CLI run or API response
  (open issue 24 — nothing outside the tests calls any of it today), and where
  `ParseResult.cloudflare_managed_lines` stops being an unused field.
- **Also outstanding in Stage 6:** R-02 (assert the matcher is stateless — true by construction,
  unasserted), R-11 (the SQL store replaces the JSON one — exercised but not named by the id),
  R-12 (nothing writes run output into the source tree — `var/` is gitignored, unasserted).
  All three are cheap and could be cleared alongside 6c or 6e.
- **Gate 6 report**, then Stages 7–11 per the brief's gate table.

### The capability ledger right now

`tests/unit/test_capability_matrix.py` reads the ids out of `docs/AUDIT.md` and fails if one is
covered-but-listed or uncovered-and-unlisted. After this session's changes, **25 ids remain** on
`NOT_YET`:

```
CF-21 CF-23 CF-24 CF-25 CF-27 CF-28 CF-29 CF-32 CF-33 CF-34 CF-35 CF-36
CF-37 CF-38 CF-41 CF-42 CF-43 CF-44 CF-45 R-02 R-08 R-10 R-11 R-12 R-13
```

That is **34 of 59 covered**, up from 28 at the start of the session. Each entry carries the
sub-stage that will clear it and is printed as a skip reason.

---

## 7. Environment and commands

- **Host:** Windows 11. Shell: PowerShell primary; a Bash tool is also available.
- **Working directory for every command below:**
  `<workspace>\robots-intelligence-platform`
  (the session's *parent* directory is `<workspace>`; `cd` into the project
  first — several commands fail silently from the parent).
- **Legacy, read-only, never edit:** `..\cloudflare-master-agent`, `..\robots_checker_web`,
  `..\dist`, `..\evidence`, `..\backups`.
- **Toolchain:** Python 3.13.7 on this host (project targets 3.12+), uv 0.10.6, git 2.47.0,
  Node 22.19.0 (only for reading the legacy tree, never for the build).

```powershell
uv sync --all-extras
```

```powershell
uv run pytest -q
```

```powershell
uv run pytest -m nocrawl
```

```powershell
uv run ruff check . ; uv run ruff format --check .
```

```powershell
uv run mypy --strict src tests scripts
```

```powershell
uv run lint-imports
```

```powershell
uv run pytest --cov --cov-fail-under=85
```

```powershell
uv run coverage report --include="*/domain/robots/*" --fail-under=95
```

```powershell
uv run python scripts/export_openapi.py --check
```

Markers `live`, `browser` and `camoufox` are deselected by default and never run in the default
CI job; `nocrawl` and `slow` are opt-in by `-m`. `filterwarnings = ["error"]`, so a
`DeprecationWarning` fails the suite.

### Two environment quirks that cost time in this session

- **Heredoc backslash mangling.** A Bash heredoc mangles `\\n` inside a Python single-quoted
  string into a literal newline, producing unterminated string literals. It aborted one patch
  script at an `assert` and silently applied nothing. Workarounds used: `chr(92) + "n"`,
  line-based file surgery, or the dedicated Write/Edit tools for anything containing a regex.
- `--cov=src/robots_intel/...` reports "No data to report". Use the **module** path:
  `--cov=robots_intel.infrastructure.network.probe`.

---

## 8. Technical decisions made this session (need ADR 0012)

Each of these is a departure from the legacy module it reimplements, and each is recorded in the
new file's docstring and asserted by a test.

1. **The request-header analysis is a self-check, not a diagnosis of someone else.** The legacy
   `headers.js` graded *other people's* crawlers. Here we are the crawler, so every request
   finding carries `EvidenceBasis.OUR_OWN_BEHAVIOUR` at `Confidence.CONFIRMED` — we know what we
   sent — and is about something this deployment controls.
   *Test:* `test_every_request_finding_is_about_us_and_not_about_them`.
2. **`http_headers.py` never reports who is in front of the origin.** The legacy reported
   `server`, `cf-ray` and `cf-mitigated` in `headers.js` *and* `detector.js` *and* the challenge
   classifier: three modules, three findings, one header. Provider identity is `providers.py`'s
   answer at `providers.py`'s confidence; challenge class is `challenges.py`'s.
   *Test:* `test_this_module_never_reports_who_is_in_front_of_the_origin`.
3. **Only problems are reported.** The legacy emitted a finding per header checked, fine or not.
   A clean request here produces an empty tuple. *Test:*
   `test_a_correctly_configured_request_produces_no_findings`.
4. **`Retry-After` accepts all three HTTP-date forms.** The legacy gate
   `/^[A-Za-z]{3},\s/` admitted IMF-fixdate only and silently dropped the two obsolete forms that
   RFC 9110 §5.6.7 says a recipient **must** accept. Rejecting the header is the *impolite*
   outcome, because a rejected header means no wait is recorded — so the stricter parser was the
   less respectful one. Implemented with `email.utils.parsedate_to_datetime` (measured: it reads
   all three), with a naive date read as UTC. *Test:*
   `test_all_three_http_date_forms_are_accepted`.
5. **The parser does not cap what the header asked for.** Shortening the wait inside the parser
   would make the limiter impolite. The bound belongs to the limiter, which can also decide to
   stop. `RETRY_AFTER_SANE_LIMIT` (one day) only decides when a human is told the two numbers
   will differ. *Test:* `test_the_parse_does_not_cap_what_the_header_asked_for`.
6. **404 and 410 are `Severity.INFO`.** RFC 9309 §2.3.1.3: an unavailable robots.txt allows
   access, so "no robots.txt" is a complete and correct answer, not a failed retrieval. Filing it
   under errors invites an operator to retry an origin that answered correctly. *Test:*
   `test_a_missing_robots_txt_is_information_and_not_a_failure`.
7. **A redirect whose target is not a `/robots.txt` is `Severity.ERROR`.** Whatever is at the end
   of that chain is site content this system may not read and may never parse as a policy;
   `/robots.txt` → `/` is the common shape and it is a soft-404. This finding has no legacy
   counterpart and exists because of the hard scope rule. *Test:*
   `test_a_redirect_away_from_robots_txt_is_an_error_because_the_target_is_site_content`.
8. **`stop` is derived from the delay, so they cannot disagree.** The legacy `analyzeRateLimit`
   reported `retryable: false, nextDelayMs: null, stop: false` for a failed attempt with no
   status — three answers and no decision. `RateLimitDiagnosis.stop` is a property equal to
   `next_delay_seconds is None`, so the combination cannot be constructed. *Test:*
   `test_stop_and_the_delay_can_never_disagree`.
9. **Jitter is a parameter in `[-1, 1]`, not a random call.** It keeps the domain pure and makes
   "the delay never shrinks" and "the cap holds" properties checkable at both extremes rather
   than claims about a random number generator. Upward jitter is clamped by the cap; downward
   jitter at the cap is kept, because a thousand origins all waiting the same ten minutes come
   back in the same second. *Tests:*
   `test_the_delay_grows_with_the_attempt_whatever_the_jitter`,
   `test_the_cap_holds_even_when_the_raw_growth_would_pass_it`.
10. **A refusal is never retried at any backoff**, including when it carries a `Retry-After` —
    the one place the header does not win. `NEVER_RETRIED = {401, 403, 451}`. *Test:*
    `test_a_refusal_is_never_retried_at_any_backoff`.
11. **A `RetryPolicy` that could speed us up is refused at construction** (`ConfigurationError`):
    a negative budget, a zero base delay, a cap below the base, a factor below 1.0, or a jitter
    fraction at or above 0.5 — at 0.5 a jittered delay could reach zero, and the point of a delay
    is that it is not zero. *Test:*
    `test_a_policy_that_could_speed_us_up_is_refused_at_construction`.
12. **`behaviour.py`'s advice is a closed set.** `POLITE_REMEDIATIONS` is a frozenset of seven
    sentences, every one of which asks for less traffic; `_finding` raises if a code would advise
    anything else, and a test drives the module into every finding and checks both directions
    (nothing outside the set is used; nothing in the set is unreachable except
    `ASK_THE_OWNER`, which is named as an operator decision for the recovery planner).
    A behaviour analyser is the one place in a crawler where "look more human" is one careless
    sentence away. *Test:*
    `test_the_advice_this_module_can_give_is_closed_and_entirely_about_asking_for_less`.
13. **`BehaviourLimits` defaults are *our* policy, not the legacy's generous standard.** The
    legacy allowed 60/min, 4 concurrent and a 250 ms floor because it graded other crawlers.
    These defaults are what this system promises — 1 req/s per host, one at a time — so the
    analyser is a check that the limiter is working, not a lower bar it happens to clear.
14. **The burst threshold is derived from the per-minute budget, not configured.**
    `max_in_burst_window` is a property: the budget prorated over the window, plus the endpoint.
    On traffic that respects the interval floor it cannot fire, which is correct; it becomes the
    binding check when a deployment shortens the floor. *Test:*
    `test_the_burst_threshold_follows_the_budget_rather_than_being_a_separate_knob`.
15. **A millisecond of slack on the interval floor** (`FLOOR_TOLERANCE_SECONDS`). Timestamps are
    floats and a limiter aiming at exactly one second lands either side of it, so a strict
    comparison reports the limiter *working* as the limiter *broken*. Found by a test that
    configured a 0.1 s floor and generated records at 0.1 s intervals. *Test:*
    `test_a_burst_cannot_fire_under_the_default_floor_and_can_under_a_shorter_one`.
16. **Concurrency counts opens before closes at equal instants**, so a request with no recorded
    duration counts as one rather than cancelling itself out to zero. Before the fix,
    `max_concurrent` was `0` for any history with no durations. The cost is a hair of
    over-reporting on an exact tie, which real timing data does not produce. *Test:*
    `test_a_request_with_no_recorded_duration_cannot_inflate_the_concurrency`.
17. **`x-forwarded-for` is not treated as a proxy signal**, unlike the legacy list: plenty of
    origins echo it from their own load balancer, so on a *response* it says nothing about the
    path between us and them. *Test:*
    `test_x_forwarded_for_is_not_treated_as_a_proxy_signal`.
18. **Two legacy behaviour checks are deliberately dropped.** `endpoint.concentration` flagged
    traffic concentrating on one path; here 100% of requests go to `/robots.txt` and that is
    correct. And the legacy module parsed URLs itself; `RequestRecord` takes a host and a path
    already split, because there is no URL resolver in the domain and a behaviour analyser is a
    poor place to put one.
19. **Redirect-chain evidence is the shape plus both ends**, not the full join: seven ordinary
    URLs are well past the 200-character evidence cap, and a chain cut mid-URL tells a reader
    less. Every hop worth a judgement already has its own finding. *Test:*
    `test_a_chain_longer_than_the_budget_is_reported_with_its_shape_and_both_ends`.
20. **`validate_observation` now refuses a cookie value on the request side too.** A request
    `Cookie` is as much a credential as a response `Set-Cookie` — more so, since it is one the
    client decided to send. Refused rather than stripped, because a value that reached a
    diagnosis means redaction upstream failed and a silent repair would hide that. *Test:*
    `test_a_cookie_value_in_a_request_header_is_refused_rather_than_stripped`.

---

## 9. Architecture, in the form a resuming session needs

```
domain  ←  application  ←  infrastructure
                       ←  interfaces
```

Four `import-linter` contracts in `pyproject.toml` enforce it; `uv run lint-imports` fails the
build on a violation.

- `domain/` is **pure**. Forbidden imports include `httpx`, `fastapi`, `sqlalchemy`, `asyncio`,
  `socket`, `ssl`, `pathlib`, `urllib`, `subprocess`. `datetime`, `re`, `email.utils` and
  `itertools` are fine — the Stage 6c modules use all four. **Note `urllib` is forbidden**,
  which is why `http.py` resolves a relative `Location` by hand against the origin rather than
  with `urljoin`.
- `application/` may not import `infrastructure` **at all**; it holds use cases and ports as
  `typing.Protocol`.
- `config.py` is the **only** module that reads environment variables.

### The Stage 6c module map and its dependency direction

```
observation.py   (Observation, RequestObservation, ResponseObservation, RedirectHop)
      ↑
http_headers.py  (parse_retry_after, target_url, REDIRECT_RANGE, request/response findings)
      ↑                                   ↑
http.py          (status/body/redirect)   rate_limit.py (RetryPolicy, next_delay, analyse_…)
      ↑
behaviour.py     (imports CLIENT_ERROR_FLOOR from http.py)
```

`http_headers.target_url()` is the shared URL parse (it wraps `domain.urls.normalize_url` and
returns `None` on a rejected URL — a diagnosis runs on a failure and must not fail itself).
`REDIRECT_RANGE`, `CLIENT_ERROR_FLOOR`, `SERVER_ERROR_FLOOR`, `STATUS_OK`,
`STATUS_TOO_MANY_REQUESTS`, `REFUSAL_STATUSES` and `ABSENT_STATUSES` are named constants so
nothing compares against a bare number (ruff `PLR2004` enforces it).

### Invariants a resuming session must not break

- **Status is multi-axis** and never collapsed: `RetrievalStatus`, `EffectivePolicyStatus`,
  `ContentValidity`, `DiscoveryStatus`, `HistoricalStatus`, `ProviderName`, `ChallengeClass`,
  `BotVerdict`, `Confidence`, `EvidenceBasis`, `Severity`, `RootCause`, `NetworkFailureClass`.
- **One escalation mechanism.** `ESCALATABLE_STATUSES = {TIMEOUT, CONNECTION_FAILURE,
  TLS_FAILURE}` + `may_escalate()`; `REFUSAL_STATUSES = {CHALLENGE_DETECTED, ACCESS_DENIED,
  RATE_LIMITED}`; `TRANSIENT_STATUSES = {TIMEOUT, CONNECTION_FAILURE, SERVER_ERROR}`.
  `INVALID_CONTENT` is deliberately **not** escalatable.
  `tests/unit/test_escalation.py` asserts the *absence* of the old duplicate spellings
  (`is_refusal`, `is_transient`, `may_escalate` as properties) — do not reintroduce them.
- **A second, narrower allow-list for probing.** `PROBEABLE_STATUSES = {DNS_FAILURE, TLS_FAILURE,
  CONNECTION_FAILURE, TIMEOUT}` + `should_probe()`. `DNS_FAILURE` is probeable but not
  escalatable; the two lists differ on purpose.
- **Confirmation discipline (ADR 0010).** Provider detection never returns
  `Confidence.CONFIRMED`; `INDICATED` is the ceiling. `cf-mitigated: challenge` is the one
  confirming *challenge* signal, because a forged one can only make the system stop — the safe
  direction. A bare 403 is `ACCESS_DENIED` at `INDICATED`. The branch order in
  `challenges.py::_classify_one` **is** the discipline; do not reorder it.
- **Hard scope.** Only the root `/robots.txt`, redirect targets reached while fetching it
  (max 5 hops, SSRF-checked at every hop), and archival records of that exact URL. Never a
  homepage, product page, login page, internal link, sitemap XML, or directory listing.
  `Sitemap:` declarations are parsed and reported, never downloaded.
- **No circumvention.** No CAPTCHA solving, no challenge bypass, no proxy rotation, no residential
  proxies, no cookie replay, no fingerprint randomisation. One fixed documented profile per
  browser adapter, an honest identifying User-Agent (`config.py` refuses to boot on a
  browser-like one).
- **No cookie values** anywhere in a finding, a log, a report or a fixture. `Finding.__post_init__`
  raises if a `COOKIE_NAME` basis carries a `=`.
- **The active probe has no URL at all.** `ProbeRequest` has no path field;
  `tests/nocrawl/test_probe_sends_no_request.py` asserts the server received **zero** bytes.

### A source-scan test that will bite

`tests/nocrawl/test_tree_contains_no_crawler.py::test_every_url_in_the_source_is_a_robots_txt_or_an_approved_archive`
parses every source file's AST and rejects any string literal containing a URL that is not a
`/robots.txt`, not an approved archive prefix, and not on `ALLOWED_URL_LITERALS`. **Docstrings
are included on purpose.** It caught `https://example.org/robots-intel` in a `User-Agent`
example in `http_headers.py` during this session; the fix was to reuse the already-allowed
`https://example.org/bot`. If you add a URL to a docstring, either make it a `/robots.txt` or add
it to that dict with a reason.

Likewise, **writing `CF-nn` or `R-nn` anywhere under `tests/` claims coverage of that id.** Two
incidental mentions (`CF-35`, `R-13`) in a docstring broke the ledger during this session and
were reworded. Mention an id only where a test actually covers it.

---

## 10. Working rules carried over from the original brief

1. **Truthfulness over completion.** Never fabricate test results, benchmark numbers, screenshots
   or validation reports. If something fails or is skipped, say so with the exact error. A
   mock-based result is labelled as mock and never presented as proof of live access.
2. **Evidence for every claim.** Marking a task done requires the command run and its result.
   "Should work" is not done.
3. `docs/PROGRESS.md` updated at the end of every task.
4. Every non-trivial decision gets `docs/adr/NNNN-title.md` — context, options, decision,
   consequences. **Next free number: 0012.**
5. **Stage gates.** Do not start the next stage until the current gate's commands pass. Print a
   short gate report. Gates 1 and 3 stop for review; Stage 6's does not, so 6c→6d→6e proceed
   without waiting.
6. Small verifiable steps; a conventional commit after each green increment.
7. Known legacy bugs are R-01 … R-13 in `docs/AUDIT.md` §8; legacy capabilities are CF-01 … CF-46
   in §5. Each needs at least one passing Python test before Stage 6 closes.
8. **Never touch the original project.** It is read-only reference material.
9. **No secrets.** Never copy real `.env` values, API keys, tokens, cookies or credentials into
   this tree, its logs, tests, fixtures or reports. Use sanitised templates.
10. Windows host: `pathlib` always, never a hard-coded separator, PowerShell forms for every
    documented command, and the project path contains spaces.

### Definition of done for a change

`mypy --strict`, `ruff check`, `ruff format --check`, `lint-imports` clean; tests pass including
`tests/nocrawl/`; coverage ≥ 85% overall and ≥ 95% for `domain/robots`; no new environment read
outside `config.py`; no new dependency without an ADR; `docs/PROGRESS.md` updated; OpenAPI
regenerated if the API changed; `docs/LIMITATIONS.md` updated if the change leaves something
unproven.

---

## 11. Documents to read, in order

| File | What it is |
|---|---|
| `HANDOFF.md` | this file — the uncommitted moment |
| `docs/PROGRESS.md` | the source of truth for what is done and which command proved it |
| `CLAUDE.md` | the standing rules for working in this tree |
| `docs/AUDIT.md` | the legacy audit; §5 is CF-01 … CF-46, §8 is R-01 … R-13 |
| `docs/ARCHITECTURE.md` | layering, data flow, the status taxonomy |
| `docs/LIMITATIONS.md` | everything unproven, with how to prove it |
| `docs/REUSED_COMPONENTS.md` | reimplemented / referenced / dropped, with departures per stage |
| `docs/adr/0001` … `0011` | the decisions so far |
| `docs/CONTINUATION_PROMPT.md` | the prompt to paste into the next session |
