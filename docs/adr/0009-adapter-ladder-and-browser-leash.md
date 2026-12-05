# 0009 — The adapter ladder, and the leash the browser rungs run on

Date: 2026-12-05
Status: Accepted
Stage: 5b

## Context

Stage 5b added three rungs above the httpx adapter — `curl_cffi`, Playwright
(Chromium) and Camoufox — and the orchestration that chooses between them.

That orchestration is where a robots.txt analyser quietly becomes something
else. An escalation ladder is, structurally, a retry loop that tries harder
when a server says no; the difference between that and circumvention is not in
the code's shape but in *which* "no" it escalates past. And a browser rung is
where the no-crawl guarantee is hardest to keep, because a page's
sub-resources are fetched by the browser's network stack, not by our code.

Ten decisions, each with a defensible alternative. Five were forced by
measurements that contradicted what the documentation implied, and those are
marked.

---

## 1. Escalation is on inconclusiveness, never on refusal

**Decision.** `domain/status.py` holds two frozen sets and one predicate:

```python
ESCALATABLE_STATUSES = {TIMEOUT, CONNECTION_FAILURE, TLS_FAILURE}
REFUSAL_STATUSES = {CHALLENGE_DETECTED, ACCESS_DENIED, RATE_LIMITED}


def may_escalate(status):
    return status in ESCALATABLE_STATUSES
```

The ladder escalates only when the server gave no answer at all. A refusal
stops the ladder for that origin with `StopReason.REFUSED`.

**Why.** "Cloudflare challenged us, so try the stealth browser" is
circumvention with an escalation ladder's name on it, and it is exactly what
the brief forbids. "The TCP connection died, so try a different HTTP client"
is not: nothing was refused, and nothing is being got around.

The rule lives in the domain, as a pure predicate over a status, so it is
testable without a network and cannot be edited by configuration. There is no
setting that turns it off.

**Cost.** This system reads fewer protected origins than the legacy one.
`tests/unit/test_escalation.py` asserts the two sets are disjoint and that
every refusal status stops the ladder, so widening `ESCALATABLE_STATUSES` to
include a refusal fails the suite rather than shipping.

### Three deliberate absences

- **`DNS_FAILURE`.** Every rung resolves through the same resolver. A second
  attempt asks the same question of the same server and cannot get a better
  answer.
- **`SERVER_ERROR`.** A 500 is an answer. The origin was reached and replied;
  a different client would get the same reply from the same application.
- **`INVALID_CONTENT`.** This one is a genuine gap, not a principle. A
  JavaScript-rendered challenge interstitial served with status 200 classifies
  as `HTML_SOFT_404`, and a browser rung *could* in principle render it. It is
  not escalated because the browser adapter classifies the bytes it fetched,
  before any render, so escalating would spend a browser launch to reach the
  same classification. Recorded in `docs/LIMITATIONS.md` §3 rather than
  papered over.

---

## 2. The ladder is a use case, and it logs nothing

**Decision.** `application/use_cases/retrieve_robots.py` holds `AdapterLadder`,
which returns a `LadderOutcome` — every attempt, every skipped rung with its
reason, the stop reason, and the chosen attempt. It emits no log line.

**Why.** Two reasons, and the second is the stronger one. The application layer
may not import infrastructure, `observability.logging` included; `lint-imports`
broke two contracts when the first draft imported it, which is the contract
doing its job. But more usefully, `LadderOutcome` carries strictly more than a
log line could: it reaches the JSON report, the CLI summary and the database as
one `AttemptRecord` per attempt. A log line would have been the same
information, worse, in a place nothing can assert against.

**Cost.** Callers that want the trail have to carry the outcome. `AnalyseOrigin`
does, on `OriginAnalysis.attempts`.

---

## 3. One adapter class for both browser rungs, behind a `BrowserEngine` port

**Decision.** `BrowserRetrievalAdapter` holds all the scope logic; the engine
protocol supplies only `launch()`, `profile` and `availability()`.
`ChromiumEngine` and `CamoufoxEngine` implement it.

**Why.** The scope guarantee should have one implementation. Two browser
adapters would mean two route handlers and two hop loops, and the second one is
where the favicon gets through. `tests/nocrawl/test_per_adapter_scope.py` runs
the same assertions against both rungs, which is only meaningful because the
code under them is literally the same code.

**Cost.** `BrowserRetrievalAdapter.name` has to come from the engine, so it is
a field set in `__post_init__` rather than a property — the `RetrievalAdapter`
port declares a settable attribute, and mypy is right to insist.

---

## 4. The hop loop lives inside the route handler (forced by measurement)

**Decision.** The route handler does not call `route.continue_()`. It calls
`route.fetch(url=…, max_redirects=0)` once per hop, SSRF-checks each
`Location` itself, and `route.fulfill()`s the final response into the page.

**Why.** Because the obvious version leaked. With `route.continue_()`, Chromium
followed a 302 from `/robots.txt` to `/` **without calling the handler again**,
and the fixture server's bait homepage was served. Nothing in the adapter's own
result showed it: the retrieval looked like an ordinary redirect. Only the
fixture server's request log caught it.

That is the most important measurement in Stage 5b, and it is why the scope
harness asserts the *server's* log rather than the adapter's report.
`test_a_browser_never_follows_a_redirect_out_of_scope` is its regression test.

**Cost.** Redirect handling is implemented twice in this tree — once in httpx's
hop loop, once in the leash — and the two have to agree about the hop limit and
the SSRF check at every hop. The alternative was trusting an interception API
that had already been measured to be untrustworthy for this purpose.

---

## 5. `route.fetch` is used knowing what it costs

**Decision.** Accept three limitations on the browser rungs rather than
work around them.

**Why.** `route.fetch` performs the request in Playwright's own network stack,
which gives no peer address, no TLS handshake detail, and no streaming hook.
So the browser rungs report `resolved_ips=()` and `tls=None`, and cap the body
*after* reading it rather than while reading it. Chromium cannot be DNS-pinned
at all — there is no equivalent of `CURLOPT_RESOLVE` — so the SSRF guard
approves the host before the request and cannot verify afterwards which
address was reached.

Working around any of these would mean driving the fetch outside the browser,
at which point the browser rung is a worse curl_cffi rung with a launch cost.

**Cost.** Stated in the module docstring, in `docs/LIMITATIONS.md` §3, and in
two tests that assert the absences rather than pretend they are not there. The
pre-flight approval is weaker than the post-hoc verification the httpx and
curl_cffi rungs do; a DNS answer that changes between approval and request is
not caught on this rung. For a robots.txt fetch of a public origin that is a
small window, and it is recorded rather than hidden.

---

## 6. Camoufox is implemented, documented as unproven, and skips loudly (forced)

**Decision.** `CamoufoxEngine` is complete and wired. On this host it does not
launch. `availability()` reports it installed, `health()` reports the launch
error verbatim, every Camoufox test skips with that error printed, and the CI
job may skip but never silently.

**Why.** The failure is external and proven so. `camoufox.exe -version` exits
with errno `-4094`; run through a shell it says the side-by-side configuration
is incorrect; the Windows Application log names the cause — `Dependent Assembly
mozglue … could not be found`. It is not a corrupt download: three builds,
including a freshly fetched one paired to the installed Playwright, fail
identically. It is not the environment block: it fails with a minimal one.
Three manifest repairs failed, and every file added during those attempts was
removed afterwards.

**Why not drop the rung.** The code is the deliverable; the host is not. A rung
that works where Camoufox works is worth more than a gap, provided nobody can
mistake "installed" for "working" — which is what `health()` and the printed
skips are for.

**Cost.** A rung whose only evidence is unit-level. `docs/LIMITATIONS.md` §3
says so, and the entry leaves that file only when a real launch is recorded in
`docs/PROGRESS.md`.

---

## 7. A fixed fingerprint by seeding, not by committing a blob

**Decision.** `fixed_fingerprint()` seeds `random` with
`FIXED_FINGERPRINT_SEED = 20261204`, calls Camoufox's own
`generate_fingerprint(os="windows")`, and restores the previous random state.

**Why.** ADR 0003 requires one fixed documented profile with no per-request
rotation, and Camoufox's default *is* rotation: `identity_salt()` draws from
`secrets.randbits(64)` on every launch. `fingerprint_seed` is not a real
option, and pinning `config={'navigator.userAgent': …}` was measured not to be
deterministic either. An explicit `fingerprint=` dict is the only thing that
is, and it was measured identical across three runs.

**Why not commit the dict.** It is about 390 KB of generated data whose meaning
would be unreviewable in a diff, and it would silently stop matching the
installed Camoufox after an upgrade. The seed regenerates it from whatever
version is installed, and the version is reported.

**Cost.** Seeding the global `random` is a side effect, so it is bracketed by
`getstate`/`setstate`. The fingerprint changes if Camoufox changes its
generator; that is visible in the profile string, which carries the seed.

---

## 8. The opt-in markers are enforced in `conftest.py` (forced)

**Decision.** `pytest_collection_modifyitems` deselects `live`, `browser` and
`camoufox` unless the `-m` expression names them. An item is kept when *any* of
its markers was named, so the Camoufox rung of the scope harness — marked both
`browser` and `camoufox` — appears in both jobs.

**Why.** `CLAUDE.md` and `tasks.ps1` had said since Stage 3 that a plain
`pytest` leaves these out. Nothing implemented it. The marks were decoration:
a default run on a host without a browser would have failed rather than
skipped, and the CI test job would have tried to launch Chromium it never
installed. Two CI jobs now run the scope harness again with Chromium and with
Camoufox.

**Cost.** Browser tests no longer contribute to the default coverage run, so
`infrastructure/retrieval/browser.py` reports 51% there. Measured rather than
assumed: the overall gate still passes at 88.54%, and the honest number is
preferable to a number that depended on an undocumented accident.

## 9. Each rung's deadline is ours, not the client library's (forced)

**Decision.** The curl_cffi adapter wraps each hop in
`asyncio.timeout(request.timeout_seconds)` as well as passing `timeout=` to
curl.

**Why.** Because `timeout=` does not bound a streaming request in curl_cffi
0.17.0. Measured against a fixture server that sleeps 1.5 s before responding,
with `timeout=0.5`:

| | Result |
|---|---|
| `stream=False` | raised curl error 28 after **0.52 s** |
| `stream=True` | returned 200 after **1.504 s** |

The adapter streams, so the configured timeout was silently not enforced on
that rung. A Gate 5b demonstration is what exposed it: a slow origin produced
`http:timeout -> curl_cffi:success`, which reads as a working escalation and
was really curl ignoring the deadline. The second rung would have read a slow
origin for as long as it cared to take.

**Cost.** Two deadlines for one request, which has to be understood rather
than tidied: curl's still bounds the connect phase, and ours bounds the whole
hop. `asyncio.timeout` raises a bare `TimeoutError` with an empty message, so
`_status_for_error` recognises it by type before it falls through to curl's
message matching. `test_the_configured_timeout_actually_bounds_a_slow_origin`
asserts both the status and the elapsed time, because the status alone passed
before the fix.

---

## 10. A browser that will not start is an unusable adapter, not a failed fetch (forced)

**Decision.** `BrowserRetrievalAdapter` raises `AdapterUnavailableError` when
the launch fails, past its own broad transport handler. `AdapterLadder` catches
it, records a `SkippedAdapter` with the reason, and remembers it for the rest
of the ladder.

**Why.** The same demonstration showed the ladder reporting
`camoufox:connection_failure` — a transport failure for a request that was
never made. The fixture server's request log had three entries for three real
attempts and nothing for Camoufox, which is the contradiction. A status that
blames the origin for the client's broken install is the kind of inaccuracy
this system exists not to produce.

Remembering it matters at scale: `availability()` is asked once per ladder for
exactly this reason, and a launch that fails once per origin would reintroduce
the cost it avoids.

**Cost.** One more error type crossing the port boundary, and the honest
consequence that a run can now end with no attempt at all — `StopReason.NONE_USABLE`,
and `NoUsableAdapterError` from `AnalyseOrigin`. Asserted with a stub engine in
`tests/integration/test_camoufox_adapter.py`, so it runs on hosts where
Camoufox *does* start, and in `tests/unit/test_escalation.py`.

---

---

## Consequences

- `may_escalate` is the single place the ladder's ethics live, in the domain,
  untouchable by configuration.
- Four adapters share one evidence builder, one addressing module and — for the
  browsers — one route handler and hop loop, so the scope guarantee has one
  implementation and `tests/nocrawl/` asserts it per rung.
- The browser rungs are honest about what they cannot measure: no peer address,
  no TLS detail, no DNS pin, a post-hoc byte cap.
- Camoufox ships implemented and unproven, and nothing in the repository reads
  as though it had been proven.
- A fifth rung added to `AdapterName` without an entry in the scope harness's
  table fails `test_every_adapter_in_the_ladder_is_covered`.
- Every rung is bounded by the same configured timeout, enforced by this code
  rather than trusted to the client library.
- An adapter's own failure is never reported as the origin's.
