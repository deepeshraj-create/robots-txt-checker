# Limitations

What this system does not do, cannot do, or does differently from what a reader
might reasonably assume. Kept here so that nothing in this repository has to be
read optimistically.

Every entry says what the limitation is, why it exists, and how it would be
resolved. An entry is removed only when the thing is actually proven, with the
command that proved it recorded in `docs/PROGRESS.md`.

Last updated: 2026-12-08, issue 44 resolved (`b296b77`), on HEAD `b296b77`. Before that:
Stage 10 P8 (gate review), committed as `c4fdf1f`; Stage 10 P6, committed as `ed369b1`; Stage 10 P5, committed as `6e39b46`; Stage 10 P4, committed as `b9ba1c6`; Stage 10 P3, committed as `a306a1e`; Stage 10 P2, committed as `77c56c1`; Stage 10 P1, committed as `6952380`. Before that: the Stage 9 closing review, 2026-12-07, on HEAD `200de55`. The user
accepted Stage 9 with the limitations below.

---

## 1. Deliberate, and not going to change

### 1.1 An unreadable robots.txt is `unknown`, never permission to crawl

RFC 9309 §2.3.1.3 says a crawler **may** treat an unavailable robots.txt as
unrestricted. This system narrows that: 404 and 410 give `full_allow`, but 401,
403, 407, 429 and 451 give `unknown`. A server that declined to answer has not
told us there are no rules.

The consequence worth stating plainly: on origins behind bot protection this
system will report `unknown` where a more permissive tool reports "allowed". It
is less decisive on purpose. See [ADR 0008](adr/0008-robots-slice-decisions.md)
§2.

### 1.2 Nothing but `/robots.txt` is ever requested

No homepage, no product or login page, no directory listing, no sitemap XML.
`Sitemap:` declarations are parsed and reported with `fetched: false`; they are
never downloaded. There is no crawl, extraction or link-following code in this
tree, and `tests/nocrawl/` fails the build if any appears.

So this system cannot answer questions that need page content: whether a page
exists, what a page says, whether a sitemap is valid. Those are out of scope,
not unimplemented.

### 1.3 No circumvention, so protected origins stay unread

No CAPTCHA solving, no challenge bypass, no proxy rotation, no cookie replay,
no fingerprint randomisation. One fixed documented client profile and an honest
identifying User-Agent ([ADR 0003](adr/0003-user-agent-and-adapter-profile-policy.md)).
When a challenge or a refusal is detected the orchestrator stops for that
origin and records the classification.

Measured against the legacy system, this will look like a lower success rate on
challenged origins. That is the correct behaviour, not a regression.

### 1.4 robots.txt is not a bot-protection decision

Every origin in a report carries a note saying so. A permissive robots.txt does
not mean a crawler will be let through, and a restrictive one is not what
blocked it. The two are different systems with different owners.

---

## 2. Not yet proven (Stage 7a)

### 2.1 No live origin has been analysed

Everything verified so far ran against the local fixture server
(`tests/fixtures/server.py`). One single request to a real origin has ever been
made from this tree — `https://1.1.1.1/robots.txt`, while establishing which
`httpx` response extension carries the peer address — and it is recorded in
`docs/PROGRESS.md`. No benchmark, success-rate or provider-detection figure in
this repository comes from live traffic.

Resolved by the Stage 10 validation run, against a published origin list, with
the numbers recorded as measured.

### 2.2 The CI workflow has never executed

`.github/workflows/ci.yml` is written and every command in it has been run
locally. There is no git remote, so GitHub Actions has run nothing. Open issue
12 in `docs/PROGRESS.md`.

Two caveats specific to the Stage 5b jobs. `Scope harness (Chromium)` installs
Chromium with `playwright install --with-deps`, which has only ever been run
on Windows here, not on the `ubuntu-latest` image the job names. And
`Scope harness (Camoufox)` has only been observed skipping: the one host it has
run on cannot launch Camoufox at all (§2.3), so whether that job can go green
anywhere is itself unproven.

### 2.3 Camoufox launches only by its real path on this host (configured 2026-12-10)

All four rungs exist as of Stage 5b, and three of them are proven against a
real server: `pytest -m "nocrawl and browser"` runs the scope harness with a
real Chromium (20 passed), and httpx and curl_cffi run in the default suite.
Camoufox is the exception.

On this development host Camoufox will not start, and the cause is external
and proven. `camoufox.exe -version` exits with errno `-4094`; through a shell
it reports that the side-by-side configuration is incorrect; the Windows
Application log names it — `Dependent Assembly mozglue, language="*",
type="win32", version="1.0.0.0" could not be found`. Not a corrupt download:
three builds, including one freshly fetched and paired to the installed
Playwright, fail identically. Not the environment block: it fails with a
minimal one. Three manifest repairs failed and every file they added was
removed again.

**Root cause found 2026-12-06** ([review](REVIEW_GATES_6_7_8.md) §1): the Claude desktop app
is MSIX-packaged, so `camoufox fetch` run from inside it wrote the build into the package's
redirected store (`AppData\Local\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\camoufox`).
Windows resolves `camoufox.exe`'s private `mozglue` assembly outside that redirection and finds
nothing at the visible path. The same file launched by its real path starts, and a diagnostic
run pointing the library at that path (scratch-only plugin, no project change) gave `-m browser`
76 passed, 0 skipped. Not an implementation defect; the fix is to fetch and run Camoufox outside
the packaged app's process tree, or in CI. Until that is recorded, the rest of this entry holds.

**And that first real launch found a defect** (review §1.6): with Camoufox actually running,
`test_the_user_agent_on_the_wire_is_ours_not_the_generated_identitys` fails — the fixture server
received `Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0`
instead of our User-Agent. Setting it on the Playwright context does not survive Camoufox. Only
the loopback fixture ever received it. **Do not enable `retrieval.enable_camoufox` for any real
host until this is fixed** (`-m camoufox` with a real launch, before the fix: 27 passed, 1 failed).
**Fixed in commit `11139ca` (2026-12-06, open issue 35):** the shared leash now sends every
intercepted request, on every redirect hop, with the configured User-Agent set explicitly
(`honest_request_headers`, browser adapter 1.1.0); a blank User-Agent is refused before anything
is sent. That is committed implementation. The evidence that it holds with a *real* Camoufox is
diagnostic, not a gate result: Camoufox was launched by its real executable path through a pytest
plugin kept outside the project (scratch only), and the loopback fixture server received our
User-Agent on both hops of a redirect (`-m camoufox` on `11139ca`: 29 passed, 0 failed, 355 s).
Chromium's equivalent redirect-hop test passes in
the normal configuration. **In the normal configuration, inside the Claude desktop app, Camoufox
still does not launch and every Camoufox test still skips** — that environment limitation is not
fixed. Camoufox has never been enabled against a real website, and `retrieval.enable_camoufox`
stays off until a normal-configuration or CI launch is recorded. *(Superseded 2027-01-01: that
launch was recorded on 2026-12-10, below, and every rung is on by default since ADR 0036.)*

**Configured 2026-12-10 ([ADR 0031](adr/0031-camoufox-executable-path.md)).**
`retrieval.camoufox_executable` names the binary's real path, and the engine passes it as
`executable_path`; the identity options are unchanged. From an ordinary PowerShell with that
setting:
- `pytest -m camoufox tests/integration/test_camoufox_adapter.py tests/nocrawl/test_per_adapter_scope.py`
  gave 29 passed, 0 skipped, 0 failed (346 s), including the whole no-crawl scope harness;
- the review dashboard ran Camoufox alone, and first in a four-method order, against the
  loopback fixtures: `/robots.txt` was the only path requested, a challenge stopped at
  Camoufox, and a closed port fell through to the next method (`docs/PROGRESS.md`).

What is still true:
- **Inside the Claude desktop app**, the launch still fails with `spawn UNKNOWN`, and the
  `camoufox` tests skip there with that reason printed.
- **The build lives in the desktop app's package store.** Uninstalling or resetting the app
  deletes it. The durable fix is `uv run camoufox fetch` from an ordinary terminal, which
  downloads about 1.3 GB; that is the operator's decision. Playwright's Chromium is in the same
  store: the review start script sets `PLAYWRIGHT_BROWSERS_PATH` to it.
- **Camoufox has never been run against a real website.** Since ADR 0036 it is allowed to be:
  it is on by default and may try any public host after the earlier methods got no answer
  (§2.48). `retrieval.camoufox_public_hosts=false` keeps it on loopback until hosts are listed.

### 2.4 Playwright is proven on Chromium only

`ChromiumEngine` takes a `browser_name`, and only `chromium` is installed and
exercised here. Firefox and WebKit are a parameter away and are untested, so
nothing should be assumed about their interception behaviour — the
`route.continue_()` redirect leak that shaped this adapter (ADR 0009 §4) was a
Chromium measurement, and the other engines have not been checked for it.

### 2.5 The browser rungs cannot measure what the other two can

Three gaps, all consequences of fetching through Playwright's own network
stack rather than ours (ADR 0009 §5):

- **No DNS pin.** Chromium has no equivalent of `CURLOPT_RESOLVE`. The SSRF
  guard approves the host before the request, and Playwright resolves the name
  again. Since ADR 0036 the address actually reached is checked afterwards, and
  an answer from a non-public one is discarded unread. That is later than on the
  httpx and curl_cffi rungs: the request has already been sent. It is also
  missing when the body was interrupted (Playwright then hands over no response
  to ask) and for the first request to an IP literal, which was checked before.
- **No TLS evidence.** `route.fetch` exposes no handshake detail, so the
  browser rungs report `tls=None` where the other two report a session
  summary.
- **A post-hoc byte cap.** `route.fetch` gives no streaming hook, so the body
  is read whole and then capped, rather than capped while reading. An oversize
  robots.txt is still classified `OVERSIZE`, but the bytes crossed the wire
  first.

Two tests assert these absences rather than let a future reader assume them
away (`tests/integration/test_browser_adapter.py`).

### 2.6 The `ladder` report block has no API counterpart

The JSON report carries a `ladder` block — `escalated`, `stop_reason`, each
attempt with its adapter, profile, status and `aborted_requests`, and the
skipped rungs with their reasons. `interfaces/api/schemas.py` does not project
it, so an API consumer cannot see the escalation trail. Listed with the rest of
that divergence in §2.7 and pinned by `tests/unit/test_json_report.py`.

### 2.7 The API does not project all of the evidence

The JSON report carries the TLS session summary, the raw body's size and
digest, the content validation and the per-hop `policy_checked` /
`ssrf_checked` flags. `interfaces/api/schemas.py` has no fields for them yet,
so a consumer of the API sees less than a consumer of the report file. The
divergence is pinned rather than left to drift:
`tests/unit/test_json_report.py` lists every report field the schema does not
define, with a reason, and fails if a *shared* field name changes on either
side.

### 2.8 Performance is unmeasured

The targets — 1,000 origins in under five minutes, peak RSS under 500 MB — have
not been measured. Stage 5a analyses origins one at a time by design; there is
no concurrency, no job-queue-driven run and no benchmark harness yet. No figure
is claimed.

**Stage 9 (2026-12-07):** the job worker now runs queued origins concurrently (Stage 9a), and
exports are built inside the request (§2.26). The end-to-end test analyses one origin. There is
still no benchmark harness and no measured figure; Stage 10 owns them.

**Stage 10 P1 (2026-12-07, uncommitted, awaiting review):** the benchmark **harness** now exists
(`benchmarks/`, ADR 0026), with a fixture fleet, the fixture-only guard and process-tree memory
measurement. Its smoke run proves the harness, not performance. **The §8 targets are still
unmeasured.** P6 measures them with the approved datasets (`docs/STAGE_10_READINESS_REPORT.md`
§13).

**Stage 10 P6 (2026-12-07, `ed369b1`): measured, and NOT MET.** `python -m benchmarks
performance` (fixture, 1,000 distinct loopback hosts): T1 queued Mix A 307.7, 287.7, 291.5 s;
T2 the synchronous path 686,940,160–762,621,952 bytes. Details in §2.35 and
`docs/reports/PERFORMANCE.md`. The entry stays: the targets are measured but not met.
*Update 2026-12-08:* after Fix 1 and Fix 2, a re-run meets T1 and T2 (§2.35). The gate is
re-assessed by the user, not here.

### 2.9 One known flaky test

`test_concurrent_workers_never_share_a_job` failed once in roughly twenty
full-suite runs before being reworked to claim in rounds. The invariant that
matters — no job handed to two workers — is asserted after every round. Open
issue 13 in `docs/PROGRESS.md`.

### 2.10 No provider or challenge signal has been seen on a live origin

`domain/diagnostics/` is proven against constructed observations only. The
header names, cookie prefixes, body markers and Cloudflare error codes in
`providers.py` and `challenges.py` were read out of the legacy implementation
(`cloudflare-master-agent/src/detector.js`, `src/diagnostics/challenge.js`) and
out of published documentation. Which of them a real Cloudflare origin actually
emits today is unmeasured, so a *non*-detection proves nothing.

The grading is the deliberate part and is not a limitation: a provider is never
`CONFIRMED`, because every signal a client can see is chosen by whoever answers
([ADR 0010](adr/0010-diagnostics-confidence-and-the-managed-robots-block.md)).

Resolved by the Stage 10 validation run, with the signals actually observed
recorded against the table.

### 2.11 The managed-robots.txt markers are unverified

`split_managed_block` detects a Cloudflare-prepended block by comment markers —
`cloudflare-generated robots.txt`, `cloudflare managed robots.txt`,
`managed-robots-txt` — and those exact strings have not been seen on a live
managed origin. No managed block appears anywhere in the legacy capture corpus
either (`cloudflare-master-agent/data/robots/`, searched), so there is no
fixture to check them against.

The failure mode is a missed split, not a wrong one: with no marker the file is
reported whole, and with a start marker but no end marker the module refuses to
guess a boundary. `MARKERS_ARE_UNVERIFIED` states this in the code and
`tests/unit/test_managed_robots_block.py` asserts the statement is there.

Resolved by observing one managed origin and recording what its markers say.

### 2.12 The probe reports DNS resolution, not DNS detail

`DnsDiagnosis` has fields for a CNAME chain, NXDOMAIN and SERVFAIL. The probe
fills none of them: it asks `socket.getaddrinfo` through the SSRF guard, which
answers "here are the addresses" or raises, and does not say which RCODE came
back or what the name was an alias for. A failure is therefore reported as
`dns_failure` with the resolver's own message, which is honest but coarser than
the field names promise.

Doing it properly needs a resolver library (`dnspython`) and so an ADR. Nothing
claims the detail in the meantime, and no report shows those fields.
`dnspython` had been declared as a dependency without any code using it; it was
removed on 2026-12-12 (`docs/reports/CODEBASE_ORGANISATION_AND_CLEANUP_REPORT.md`).
Adding it back is part of that future ADR.

### 2.13 No certificate has been seen on a live origin

The TLS fixture matrix is real — real certificates, real handshakes, real
`ssl` servers — and all of it is generated here and served from 127.0.0.1
([ADR 0011](adr/0011-trustme-for-the-tls-fixture-matrix.md)). Nothing has
verified a publicly issued certificate, read a real chain, or met the
intermediate-certificate problems that the legacy `NODE_USE_SYSTEM_CA`
workaround existed for.

Resolved by the Stage 10 validation run, with the chains actually encountered
recorded.

### 2.14 The limiter's circuit breaker is wired on the queued path only

`TokenBucketRateLimiter` has a per-host breaker — `note_failure`, `note_success`,
`is_tripped` — and `tests/integration/test_rate_limiter.py` proves it trips at
the threshold and recovers after its window. Nothing outside the tests calls
any of the three, so today a host that keeps failing is *not* left alone by the
breaker; it is only spaced by the one-per-second floor and held off by any
`Retry-After` it sends. Stage 6e deferred the wiring to Stage 9: runs are
sequential with one ladder per origin, so no host can accumulate failures, and
wiring it needs an "origin skipped" analysis shape (ADR 0014 §12, open issue 26).

**Stage 9a (`97e2e21`, awaiting review):** the queued path feeds it — `AnalyseQueuedOrigin`
notes a failure for a status in `TRANSIENT_STATUSES` and a success otherwise, and defers a job
with nothing sent while the host's breaker is open (ADR 0021 §4). The synchronous `AnalyseRun`
path (the CLI) still does not feed it. Breaker state lives in one process's memory: several
worker processes would not share it (open issue 39).

### 2.15 Run-level concurrency settings are live on the queued path only

`retrieval.global_concurrency` and `retrieval.browser_concurrency` are validated
by `config.py` and read by nothing: `AnalyseRun` analyses origins one at a time.
The per-host in-flight cap (`RateLimiter.hold`, default 1) holds regardless,
because `AnalyseOrigin` takes it around the ladder. The global and browser caps
become live when the job worker runs origins concurrently (Stage 9, open issue
27).

**Stage 9a (`97e2e21`, awaiting review):** `global_concurrency` sizes the job worker and
`browser_concurrency` sizes one semaphore shared by every browser rung (ADR 0021 §5). The
synchronous path still analyses one origin at a time.

### 2.16 The diagnosis reaches the report and the CLI, not the API

Stage 6e wired the Master Agent: every origin in a run gets a diagnosis (root cause, plan, patch
proposals) in the JSON report's `origins[].diagnosis` and in `robots-intel analyse` output, and
`ReportDiagnosis` recomputes one from storage. The API's diagnosis endpoints are still Stage 9
stubs, so an API consumer sees none of it. The root-cause weights and thresholds (ADR 0014 §1)
were chosen against constructed observations, not measured on live origins (§2.10).

**Stage 9b (ADR 0022, committed as `e2ddcf3`):** `GET /origins/{id}/analysis`
now carries `diagnosis`: the indicated provider and confidence, the challenge class and error
code, the root cause with its score and explanation, and every finding. It is the passive
diagnosis recomputed from the stored attempts (no probe, no IP lookup). The recovery plan and
patch proposals are still in the report and the CLI only; the API schema has no field for them.

### 2.16a IP intelligence has never asked a real provider

The `http` provider is proven through `httpx.MockTransport` only. No real provider's answer
shape has been seen; `normalise_provider_record` accepts the shapes the legacy code handled.
The default is `none`, which reports an explicit unknown.

### 2.16b One intermittent thread-exception warning

One full-suite run on 2026-12-05 failed `test_metrics_serves_the_prometheus_text_format` with
`PytestUnhandledThreadExceptionWarning: Exception in thread … (_connection_worker_thread)` — an
aiosqlite worker thread raising after its test, surfaced in whichever test the collector ran next.
The test passed alone and the next full run was green (2601 passed). Open issue 28.

**Investigated 2026-12-06 (Stage 9a):** the aiosqlite worker thread raises only when it
completes a future whose loop has already closed, i.e. a connection outlived its test. No
leaking test was found in the current suite, so the original culprit is unknown. The autouse
guard `no_aiosqlite_connection_outlives_its_test` in `tests/conftest.py` now fails any test
that leaves a connection open, by name. Mitigated, not resolved.

### 2.16c Discovery's confidence numbers and site roots are judgement

Stage 7a's confidences (redirect 0.95/0.6, `Host:` 0.9/0.5, `Sitemap:` 0.8/0.3, related/unrelated)
and the 0.5 analysis threshold were chosen, not measured. "Related" approximates the registrable
domain without the Public Suffix List, so hosts under a private suffix such as `github.io` look
related to each other and get the higher number. ADR 0015 §3. Resolved only by measuring against
real discovery results, which Stage 10 may do.

### 2.16d Third-party discovery: two sources, proven against one dated snapshot

Certificate Transparency (crt.sh) and the newest Common Crawl index are implemented (Stage 7b,
ADR 0016). What is and is not proven:

- The replay tests use cassettes recorded from the live services **once**, on 2026-12-05, for
  `example.com`. They prove the parsing of those answers, not that the services still answer
  that way. Re-running `uv run pytest -m live tests/live/test_record_discovery_cassettes.py` is
  the check; it is not run by default or in CI.
- Both services were unreliable when measured: crt.sh took ~20 s and sometimes answered 502; the
  Common Crawl index answered 502/504 repeatedly. In a run this shows as `source_unavailable`,
  not as an error and never as `no_evidence`. Recording needed three attempts for each.
- No live run has discovered hosts for a real origin end to end; the end-to-end runs use the
  loopback fixture, where both sources correctly decline to ask about an IP address.
- Switching a source on sends the input's site-root domain name to that third party.
- Only the newest Common Crawl collection is asked, and only for robots.txt captures.
- `site_root` approximates the registrable domain without the Public Suffix List (ADR 0015 §3),
  so for some suffixes the query is wider or narrower than the real site.
- Passive DNS is not implemented: no key and no provider chosen. Its switch is warned about at
  startup and does nothing.

### 2.16f Diffs and the timeline are as fine as the sample, and no finer

Stage 7d (ADR 0018) compares versions and builds per-bot periods from the stored snapshots. A
change and its reversal between two kept snapshots is invisible, and a period's start is a
window ("changed between A and B"), never a date. Snapshots that are not a robots.txt (an
archived HTML page) are skipped rather than read as permission, so a timeline can have gaps the
report does not yet show. Proven with written texts and the live fixture; the recorded archive
bodies are proven readable, but no recorded archive history has a policy change in it (example.com
and www.iana.org each showed one readable version). Reachable from runs, the JSON report, the CLI
and the API since Stage 7e (ADR 0019); the end-to-end run tests use constructed archive answers,
because the fixture origin is an IP address and is never sent to an archive.

### 2.16e History: collected, stored and wired, from one dated recording

The Wayback Machine and Common Crawl history sources, the selection rule and storage exist
(Stage 7c, ADR 0017). What is and is not proven:

- **Wired in Stage 7e (ADR 0019), with constructed archives.** A run collects history for input
  origins only, never for a discovered origin, an IP address or a single-label name. No run with
  history on has been made against a real archive end to end: the archive adapters are proven by
  cassette replay, the run, report, CLI and API paths by constructed archive answers. History is
  collected sequentially inside the run, so an archive's slow or failing answers lengthen the run.
- **One dated recording.** The replay tests use cassettes recorded live once, on 2026-12-05:
  Wayback for `example.com`, Common Crawl for `example.com` (404 captures only) and for
  `www.iana.org`. The `www.iana.org` recording asks only the newest Common Crawl index, because
  with two indexes none of eight attempts across two recording runs completed (the last of each
  failed on one index, with HTTP 502 and 504); the
  multi-collection path with one failing index is proven only with constructed answers.
- **Only one real WARC record** has been read (one version of `www.iana.org/robots.txt`). The
  chunked and gzip payload branches are proven with constructed records; Common Crawl was seen to
  store payloads decoded (`X-Crawler-content-encoding: br`).
- **Captures that do not replay as themselves.** The Wayback Machine folds `www.` into the same
  key and redirects a replay to the capture it considers nearest: 2 of the 3 kept example.com
  captures replayed as `www.example.com`'s 404. They are kept with that reason and no body, so a
  history can list more captures than it has documents.
- **Scheme is not part of the match.** A capture of `http://example.com/robots.txt` counts as
  history for `https://example.com`, because both archives fold the scheme and most sites' older
  robots.txt files were served over http. RFC 9309 scopes a robots.txt to scheme, host and port;
  every snapshot keeps its original URL so the difference can be shown, but nothing shows it yet.
- **Sampling, not completeness.** Only 200 captures are kept, a run of identical digests is one
  version, and more versions than `history.max_snapshots` are sampled evenly; Common Crawl is
  asked only for its newest `history.common_crawl_collections` indexes (default 3), and the
  Wayback CDX listing is cut at 5000 rows, oldest first.

### 2.17 The Camoufox gate is proven without a launch

`check_camoufox_options` and the allow-list requirement are proven by unit tests and by the
engine's real option set passing the gate. Camoufox itself still does not launch on the
development host (§2.3), so no run has shown the gated options producing a working browser.
*Diagnostic only (2026-12-06):* launched by its real path through a scratch-only plugin, the
gated options did produce a working browser and every `-m camoufox` test passed (29/29 on
`11139ca`); that is not a normal-configuration or CI result, so this entry stays.

### 2.18 The JavaScript-shell heuristic is the legacy one, unmeasured

`js_signals` keeps the legacy thresholds (an empty application root or a `<noscript>` asking for
JavaScript under 800 readable characters; any script under 300). They were not re-derived, and no
live application shell answering `/robots.txt` has been observed. The failure mode is a soft 404
reported as `possible` rather than `likely`; a challenge is never affected, because challenge
classification runs first.

### 2.19 The bot catalogue is unverified

`src/robots_intel/domain/bots/bots.yaml` seeds the 20 bots the brief names, with tokens,
operators, purposes, documentation URLs and crawl-delay support written from knowledge. None was
checked against the operator's own page, so every entry is `verified: false` with no
`last_verified` date, and the report lists them as unverified. Verdicts are computed from the
robots.txt and the token and do not depend on that verification; the facts beside them do.
Resolved entry by entry: check the operator's page, set `verified: true` and the date.

### 2.20 Dead-rule detection is sound and incomplete

`covers` (`domain/robots/rules.py`) proves "rule A matches every path rule B matches" only for a
plain-prefix A or identical patterns. A rule beaten only by a covering pattern with a `*` in the
middle, or by a combination of several rules, is reported as live. That is the safe direction (a
rule wrongly called dead invites deleting a rule that matters), and a Hypothesis property checks
that a rule reported dead never decides a path, under every profile. A complete check would need
pattern-language containment; not planned.

### 2.21 Rule analysis speed is measured on generated files only

The Stage 8 index (ADR 0020 §1) replaced a scan of every rule against every other. On this host,
on generated single-group files: 5000 rules (107 KiB) 0.049 s, 20000 rules (438 KiB) 0.23 s; 2500
repeated `Allow: /a` lines plus 2500 longer rules 0.35 s; 5000 identical lines 0.1–0.5 s. Before
the index, 5000 rules took 24.35 s on a different generated file. No large real-world robots.txt
was measured. Output size bounds the cost from below: `conflicts_with` lists every opposite rule
with the identical pattern, so a file of thousands of identical opposite pairs produces a
quadratic amount of output by design. Stage 10 benchmarks it.

### 2.22 Analysis results are stored as a projection; the API serves them since Stage 9b

Per-rule analysis, per-bot policies and extension readings reach the JSON report and the CLI.
They are pure functions of stored bytes, parse and catalogue, recomputed on demand; the
normalised groups/rules/bot-policy/findings tables ADR 0007 §6 planned are deferred to Stage 9,
which also adds the API routes (ADR 0020 §6, §7).

**Stage 9a (`97e2e21`, awaiting review):** the four tables exist (migration `65f9f365e9b2`)
and are written with each origin (ADR 0021 §1); `origins_with_bot_verdict` queries them. They
are a projection, rebuilt from the analysis, never evidence. Origins stored before this
migration have no projection rows until re-analysed. No API route serves them yet (Stage 9b).

**Stage 9b (ADR 0022):** the API serves them. `/origins/{id}/analysis`, `/bots` and
`/warnings` rebuild the analysis from the stored bytes through the same `interpret_execution`
as the live path; `/runs/{id}/origins?bot_verdict=…&bot=…` filters on the projection;
`POST /origins/{id}/reanalyse` rewrites both from the stored bytes without a request. Proven by
`tests/integration/test_api_runs.py`.

### 2.22a Content-Signal `use` is not parsed into a field

Brief §7.5 asks for Content-Signal "parsed into search / ai-input / ai-train / use".
`ContentSignals` has `search`, `ai_input` and `ai_train`; a `use=` value is kept in
`raw_values` and not parsed. Found by the Gates 6–8 review (proposed open issue 34). Resolved
by a small additive domain change with a test.

### 2.22b ~~`GET /api/v1/adapters` still answers 501~~ — resolved in Stage 9b

The route is declared with its schema but its handler is still the Stage 5b placeholder
(`_not_implemented("Stage 5b")` in `interfaces/api/app.py`); adapter availability and health
are served by `robots-intel adapters` and `/readyz` only. Found by the 2026-12-06 pre-Stage 9
review (proposed open issue 36). Brief §7.8 lists adapters (availability/health) as an API
capability, so Stage 9 owns it.

**Resolved in Stage 9b (ADR 0022 §3):** the route lists all four rungs with availability, never
asking one to fetch; `check_health=true` launches a present browser once under a lock and reports
a plain rung's health as "not run". Proven by
`tests/integration/test_api_runs.py::test_adapters_lists_every_rung_without_a_request` and
`::test_adapter_health_for_plain_rungs_is_reported_as_not_run`. The browser launch path of the
route is not exercised by the default suite (no browser test runs by default).

### 2.23 Extension directives are read, never applied

Clean-param, Content-Usage (AIPREF draft, read tolerantly), Request-rate and Visit-time are
parsed and reported; none changes a verdict, which RFC 9309 leaves to Allow/Disallow alone.
Content-Usage follows a draft that may change; unknown keys are kept rather than refused.

### 2.24 ~~The queued run does not run discovery or history~~ (Stage 9a) — resolved 2026-12-10 (ADR 0029)

**Resolved:** a queued run now records its discovery and history options. Its input jobs run
them and queue each additional origin as its own job, one hop only, with no history for it.
Proof: `tests/integration/test_queued_run.py`
(`test_a_queued_run_with_discovery_analyses_the_evidenced_host_one_hop_only`,
`test_a_queued_run_collects_history_for_its_input_only`). What remains is listed after the
original text below.

- A history collection that crashes after the origin was stored is not retried. The retried
  job finds the origin stored and completes, and the origin keeps
  `historical_status=not_requested`.
- `already` for an input's discovery is the input itself. An additional origin that is also a
  later input is never queued twice (jobs are keyed by origin), but the input's discovery
  record may list it as planned.

Original text (Stage 9a/9b):

A run executed through the job queue (ADR 0021 §3) analyses each input origin only. Discovery
of additional origins and history collection stay on the synchronous path (`AnalyseRun`, the
CLI) until Stage 9b decides how a queued run asks for them. An origin's own Sitemap/Host/redirect
evidence is still recorded, never fetched. A request already in flight when a lease is lost can
complete before the handler is cancelled: at most one extra request for that robots.txt, and only
if a single request outlives the heartbeat interval while the lease is reclaimed. Open issue 38.

**Stage 9b (decision 1, ADR 0022 §4):** a run created through the API that asks for discovery,
the http/www variants or history is refused with 422 `option_not_supported_on_queued_run`,
naming each refused option; no run is created. These remain CLI-only until issue 38 is resolved.

### 2.25 What the API can and cannot say about a stored origin (Stage 9b)

- A stored origin is *rebuilt* from its attempts and bytes. The ladder's skipped adapters and its
  stop reason were never stored, so the API cannot show them (the attempts themselves are all
  there). The analysis's `summary_points` say so.
- Verdicts are recomputed with the *current* parser and bot catalogue. A catalogue change since
  the run is stated in `summary_points`; the parser version is in the response.
- `content_validity` is not on the stored origin row: run listings leave it empty and
  `GET /origins/{id}` fills it by rebuilding. `AnalysisOut.content_validity` is empty when no
  body was received.
- With an API key configured, `/api/v1/openapi.json` and `/api/v1/docs` need the key too
  (ADR 0005: all of `/api/v1`). A browser cannot open the Swagger page without a header.
- The worker runs inside the API process, one process only (open issue 39); it does not start
  against a database that is unreachable or not at the migration head.
- The JSON body limit and the upload limit are the same setting (`analysis.max_upload_bytes`).

### 2.26 Exports (Stage 9c)

- An export is built inside the request. Memory holds one origin at a time, but its duration
  grows with the run, and neither has been measured on a large run (§2.8, Stage 10).
- Export files under `analysis.export_dir` are never deleted; there is no retention policy.
- A stored run does not keep collapsed duplicate input rows, so an export's `inputs.duplicates` is
  empty and says why.
- The JSON Schema types the top level, every per-origin field, retrieval, bots, catalogue bots
  and rules field by field; the deeper evidence blocks are typed as objects with their required
  keys only.
- History appears in an export only when `include_history` is asked for and the origin has
  stored snapshots. The queued path collects none (§2.24), so today only CLI-collected history
  can appear.

### 2.27 Dashboard (Stage 9d)

- **HTMX: resolved 2026-12-07, committed as `200de55`.** HTMX 2.0.11 is vendored with the user's approval,
  pinned by SHA-384 `2OatzQy1…YmVjg`, with its 0BSD licence ([ADR 0025](adr/0025-vendored-htmx.md)).
  The Chromium test drives the real library. Review findings M1 (stale tab bar and title after a
  tab swap) and M2 (an expired session put the login page inside a fragment) are fixed and tested
  (ADR 0025 §6–§7). What it still leaves:
  - Progress polls at a fixed 3 s. ADR 0006's back-off as a run ages is not implemented.
  - Only Chromium runs it here. Firefox and WebKit are not tested.
  - Login, Logout, Review and Start, Cancel, Resume and the results filter are plain page loads,
    not swaps.
  - A poll that fails with an error replaces the page's `<main>` with the error. It does not retry.
  - No test serves a file with a wrong `integrity` value to prove the browser refuses it. The
    integrity check is proved only in the passing direction: Chromium loads the file, with no
    integrity error.
  - `pip-audit` was not run, and it would not cover HTMX anyway, because it audits Python packages.
    The GitHub Advisory Database, OSV and htmx's own security page were checked on 2026-12-07, and
    none lists an advisory for `htmx.org` (ADR 0025, "Security advisories"). That is one point in
    time, and nothing re-checks it automatically.
  - htmx 4 is published under the npm `next` tag. 2.x is still `latest` and supported, but its
    support should be watched.
  - Session expiry is tested in the browser on a tab click. On a progress poll and an HTMX POST it
    is tested only at the HTTP level: the 204 with `HX-Redirect`.
- The results table can be filtered (policy status, indicated provider, one bot's verdict) but not
  sorted; it lists origins in input order.
- The login form has no attempt limit or lockout. The key is at least 32 characters, and a weak key
  is refused at startup.
- `Secure` is set on the cookies only when the request arrived over HTTPS. Behind a TLS-terminating
  proxy that rewrites the scheme, the flag is not set.
- Discovery, variants, history and adapter choices are shown but refused on queued runs (open
  issue 38), as the API refuses them.

### 2.28 Stage 9 validation (9e)

- **Resolved 2026-12-07 (issue 40), implemented, validated and committed as `3dc835a`.** The job-worker
  concurrency test was timing-sensitive. Before the fix it failed in 2 of 4 full-suite coverage
  runs, 4/30 times under artificial CPU load, and 1/15 times alone under coverage tracing. The
  worker's bound on concurrency was never exceeded.
  - It now coordinates its jobs with `asyncio.Event`, so the overlap is forced and a third
    concurrent job is still caught. The production job-worker code was not modified.
  - The test fails, as it should, with the worker at `concurrency=1` or `3`.
  - Results: 20/20 stress runs under CPU load and coverage. The full suite: 3315 passed, 0 failed,
    2 skipped.
- The dashboard was tested in Chromium only. Camoufox launches only by its real path (§2.3), so
  its no-crawl tests skip inside the desktop app and pass from an ordinary terminal.
- `pip-audit` was not run for Gate 9: it queries an online vulnerability database. CI runs it.
- The end-to-end run analyses one origin. Behaviour and timing with thousands of origins are
  Stage 10 (§2.8).
- Multi-process deployment stays unsupported: the rate limiter and the circuit breaker are
  process-local (open issue 39).

### 2.29 Brief requirements outside Stage 9 that do not exist yet (found 2026-12-07)

Found by the Stage 9 closing review, by comparing the tree with the brief. None is a Stage 9 gate
item, and none is claimed done anywhere:

- **Provider IP-range lists are not implemented** (brief §7.4: published provider lists,
  periodically refreshed and cached, with the version recorded). This is a **Stage 6** requirement
  (open issue 6). Only the port is declared: `ProviderRange` and `ProviderRangeSource` in
  `application/ports/sources.py`. No adapter implements it and nothing calls it, so provider
  detection uses headers, cookies, the certificate issuer and body text only. Fetching a provider's
  published list is a new kind of outbound request, so it needs an ADR and the user's approval.
  **The user decided on 2026-12-07:** it stays open until a separate design decision and ADR.
- **No `trace <url>` CLI command.** Brief §8 (observability) asks for an audit trail from input to
  report, exposed as `trace <url>`. `robots-intel` has `analyse`, `version` and `adapters` only.
- **No benchmark harness.** `benchmarks/` holds a README only. The four §11 reports (adapter
  benchmark, Cloudflare validation, no-crawl validation, performance) and the security summary are
  Stage 10. *Stage 10 P1 (2026-12-07, uncommitted): the harness exists (§2.30). The five reports
  do not yet.*
- **No `Makefile`.** Brief §12 asks for a `Makefile` and a `tasks.ps1` with the same commands;
  only `tasks.ps1` exists, and it has no `e2e`, `bench`, `run` or `package` target. *Correction
  (Stage 10 planning): `tasks.ps1` also lacked `setup`, `typecheck` and `test-nocrawl` under those
  names (it had `install`, `types`, `nocrawl`). Stage 10 P1 (2026-12-07, uncommitted): all ten §12
  names are now in both `tasks.ps1` and a new `Makefile` (approval A11 option (c)), and the old
  names are kept. Running the `Makefile` is **unverified**: `make` is not installed on this host
  (§2.30).*
- **CI builds no wheel or Docker image** and runs no migration down-and-up check. There is no
  `Dockerfile`. CI has never run at all (§2.2). *Stage 10 P1: `package` (`uv build`) builds the
  wheel and sdist locally; there is still no Docker image and no CI build job.*
- ~~**No `docs/SETUP.md` and no `docs/COMMANDS.md`**~~ (brief §13 items 6 and 18). *Both written,
  uncommitted: `docs/COMMANDS.md` 2026-12-10, `docs/SETUP.md` 2026-12-11. Linux steps are unverified.*
- **`vulture` is a dev dependency but no gate runs it.** "No dead code" (brief §8) is unchecked.

### 2.30 The Stage 10 benchmark harness: what it can and cannot show (P1, 2026-12-07)

Uncommitted, awaiting review. [ADR 0026](adr/0026-benchmark-harness-isolation-and-memory.md).

**Peak RSS:**
- **On Windows, RSS means the process working set.** The harness reads the OS-tracked
  `PeakWorkingSetSize`. Treating that as RSS is an interpretation, and every report states it.
- **A tree peak RSS is stated only for a one-process tree.** One process is shown by a Windows Job
  Object's `TotalProcesses`. Any tree of two or more processes (every browser run) is **NOT
  MEASURED**, and no other measure is substituted.
- **The venv launcher would make every run a two-process tree.** The harness therefore starts the
  base interpreter with `__PYVENV_LAUNCHER__`. That is a CPython implementation detail; if it ever
  stops working, the result becomes NOT MEASURED, never a wrong figure.
- **Linux process-tree accounting is designed, not implemented.** Off Windows the tree peak RSS is
  NOT MEASURED.
- **"500 MB" is not defined in bytes** by the brief. The stricter 500,000,000 bytes will be used,
  with raw bytes reported.

**Other limits:**
- **The 100 ms samples are a timeline only.** They can miss short-lived processes and short
  peaks, which is why they decide nothing.
- **p99 is exploratory and low-confidence** at the approved sample sizes (about 130–260).
- **Fixture latency is near zero.** Throughput from the fleet is an upper bound for real networks.
- **The CLI binary is not benchmarked against the fleet.** It builds its own container, which
  cannot take the fixture-only guard. The synchronous path is `AnalyseRun` in a child process,
  called as the CLI calls it.
- **Running the `Makefile` is unverified.** `make` is not installed on this host; only a static
  parity test checks it.
- **`tasks.ps1` cannot pass every argument through.** PowerShell's `CmdletBinding` takes
  single-dash flags (`-p`, `-k`) and ambiguous prefixes (`--out`) as its own parameters. This
  predates Stage 10. Use `uv run pytest …` directly for such flags.
- **The sdist includes `.import_linter_cache/`.** `package` (`uv build`) builds a wheel and sdist
  offline, and the sdist picks up that cache directory. The hatch build configuration has no
  sdist excludes. That is packaging configuration, not P1 scope, so it is recorded here and not
  changed. Tracked as packaging issue 41 in `docs/PROGRESS.md`.

  **Resolved 2026-12-08 in `776026e` (Stage 11, issue 41).**
  - **Cause:** hatchling reads only the root `.gitignore`, not the nested one Grimp writes.
  - **Fix:** `pyproject.toml` `[tool.hatch.build.targets.sdist]` now excludes
    `/.import_linter_cache`. The sdist no longer contains it, and the wheel is byte-identical to
    the pre-fix build.
  - **Regression test:** `tests/integration/test_sdist_contents.py` guards the fix.

  **What stays true:** a local build reads the working tree. Any file that is untracked and not
  ignored still goes into a local sdist, so release artefacts must be built from a clean clone.
- **The smoke benchmark proves the harness and its safeguards, not performance.** No §8 figure
  is claimed from it.

### 2.31 The no-crawl validation report (§11.3): what it can and cannot show (P2, 2026-12-07)

`docs/reports/NO_CRAWL_VALIDATION.md`, generated by `python -m benchmarks nocrawl` from the
fixture servers' own request logs (`tests/fixtures/request_log.py`, a test-only plugin loaded
by name).
- **Fixture evidence only.** It shows what the platform asked loopback fixture servers for. It is
  not a live run; live validation (P7a–P7c) is NOT EXECUTED.
- **Camoufox has no request-log evidence on this host.** Its 21 rows are skipped ("spawn
  UNKNOWN", open issue 19) and reported as skipped, never as passed.
- **Harness and platform are told apart by User-Agent.** `Python-urllib/…` is the test's own
  client (one listed self-check requests every bait path on purpose). Any other request, with
  or without a User-Agent, counts against the platform, so the split can only overstate the
  platform's figure.
- **Tests without a fixture server** (the TLS/TCP probe's raw socket, archive history over a
  mock transport, static source checks) are counted by outcome, not by request log.
- **The report was generated from an uncommitted working tree** (the P2 tooling itself), on top
  of `6952380`; the report says so ("working tree clean: False").

### 2.32 The security summary (§11.5): what it can and cannot show (P3, 2026-12-07)

`docs/reports/SECURITY_SUMMARY.md`, generated by `python -m benchmarks security`.
- **pip-audit ran once, online (A10), on 2026-12-07** over a pinned export of `uv.lock` with
  `--no-deps --disable-pip`: 133 packages, 0 known vulnerabilities. It is one point in time,
  covers Python packages only (not the vendored HTMX), and is not re-run when the report is
  regenerated. The Gate 9 note in §2.28 ("pip-audit was not run") is superseded by this run.
- **The class-to-test mapping is curated** in `benchmarks/security.py`. A class is as well proven
  as its listed tests; a listed test that is missing or did not run shows as a GAP.
- **bandit over `benchmarks/`** (outside CI's scope) reports 15 low and medium findings:
  subprocess use with fixed argv, `git` from PATH, parsing the harness's own JUnit XML, and a
  `0.0.0.0` string the guard must refuse. Each is a reviewed exception listed in the report; a new
  finding fails the check. `src` has 0 findings.
- The accepted risks (§2.5, §2.27, §3.3) are unchanged; the report points to them.

### 2.33 The Cloudflare validation (§11.2): a self-made corpus, no live signal (P4, 2026-12-07)

`docs/reports/CLOUDFLARE_VALIDATION.md`, generated by `python -m benchmarks cloudflare`.
- **The corpus is synthetic and self-labelled** (A6): 85 samples built from documented markers,
  labels fixed in `benchmarks/corpus/diagnostics/MANIFEST.json` before the first run. The
  accuracy figures (challenge 77/85, detected yes/no 84/85, provider 79/85) measure agreement
  with our own reading of those markers, **not real-world accuracy**.
- **No live observation exists** (P7b not approved): the report's live section says NOT EXECUTED.
- **The provider IP-range signal is absent** (issue 6, OPEN).
- **14 misclassifications are findings, not fixed** (a classifier change is a production change,
  A12): JS challenges that load the challenge-platform script read as managed (3); header-only
  `cf-mitigated: challenge` reads as `unspecified` (4, arguably the honest answer); a 503 with
  `Retry-After` and rate-limit text reads as no challenge (1); `x-fastly-request-id`,
  `via: … (CloudFront)` with `x-cache`, `x-sucuri-block` and DDoS-Guard are not recognised (4);
  a self-hosted Varnish `x-served-by` reads as Fastly at `indicated` (1); a blog page quoting the
  challenge-platform path reads as Cloudflare at `possible` (1).
- **The retrieval status of some challenge pages is not `challenge_detected`**: gate pages served
  with 200 are `invalid_content`, a 403 reCAPTCHA page is `access_denied`, a 503 reCAPTCHA page is
  `server_error`. None of those is escalated, and the diagnosis still names the challenge.
- On this corpus the ladder never escalated except on the positive control (a member that
  closes without answering, which went http, curl_cffi, playwright). Camoufox was not in the
  ladder (issue 19).

### 2.34 The adapter benchmark (§11.1): fixture cost only, value not measured (P5, 2026-12-07)

`docs/reports/ADAPTER_BENCHMARK.md`, generated by `python -m benchmarks adapters`.
- **Browser value is not measured on fixtures.** No genuine local fixture exists for the §7.3.5
  cases (a TLS-stack incompatibility needs a trust anchor the platform deliberately cannot add;
  a JS-only response cannot change the network body the browser adapter reports). The verdict
  for Playwright is therefore "not justified on this evidence", from cost alone; live value is
  NOT EXECUTED (P7 not approved).
- **Browser tree peak RSS is NOT MEASURED** (149 processes in the Playwright tree); per-process
  peaks are listed and never summed. HTTP and curl_cffi trees were one process (measured).
- **Camoufox did not launch** (`spawn UNKNOWN`, issue 19): no figures; its binaries' size is NOT
  MEASURED (three builds on disk, the one in use not determinable without a launch).
- **Cold start varies between runs and with order**: HTTP is measured first and pays for a
  cold OS file cache. Its median was 3.57 s in a first full run and 5.03 s in the reported run,
  so the browser-to-HTTP cold-start ratio is not stable (1.3x and 0.8x). Every raw value is in
  the report.
- **One run per adapter, one host, Windows.** Latency on loopback says nothing about real
  networks. AUDIT R-10 stays in `NOT_YET` (changing the ledger test needs approval, O10).
  *(2026-12-08: R-10 left `NOT_YET` in `b296b77`, approved; issue 44 resolved.)*
- ~~**Finding: curl_cffi reports a small gzipped robots.txt as `oversize`**~~ (issue 42).
  **Resolved 2026-12-11, uncommitted:** both rungs now cap the *decoded* body and compare a
  declared length only when nothing was content-encoded. An undecodable body is
  `invalid_content` rather than `connection_failure`, so it no longer escalates.
  `tests/integration/test_compressed_bodies.py` covers this on both rungs. The adapter
  benchmark's `gzipped` scenario has **not** been re-run.

### 2.35 The §8 performance targets are NOT MET on this host (P6, 2026-12-07)

`docs/reports/PERFORMANCE.md`, generated by `python -m benchmarks performance`; 1,000 origins on
1,000 distinct loopback hosts, fixture only, default politeness, HTTP adapter only.
- **T1 (time) NOT MET.** Queued path, Mix A: 307.7 s, 287.7 s, 291.5 s. One of three runs is over
  300 s (the server's own start-to-finish for that run is 306.7 s, so it is not the 0.25 s poll).
  The margin is small and the first run was the slowest; a re-run to obtain a pass was **not**
  made. Fixture latency is near zero, so on a real network the time would be longer.
- **T2 (memory) NOT MET.** A9 says "in each run": the queued path peaks at 196,579,328 to
  209,276,928 bytes (under target), but the synchronous path (`AnalyseRun`, the CLI's path) peaks
  at 686,940,160 to 762,621,952 bytes in all six runs, each a measured one-process tree. A first
  version of the harness judged T2 on the queued Mix A runs only and printed MET; that scope was
  the harness's, not A9's, and was corrected before anything was committed (issue 43).
- **T6 (concurrency invariants) pass** in all 12 runs. Peak fetches in flight were 1 (Mix A) and
  3 (Mix B), under `global_concurrency` 8: a fixture fetch takes milliseconds and a job about
  0.3 s, so fetch windows rarely overlap. Where the job time goes was **not measured**.
- **Exports (T7, reported only)** of 1,000 origins: JSON 566,180,623 bytes in 119.2 s; CSV (zip)
  12,804,393 bytes in 119.2 s; XLSX 41,802,841 bytes in 219.1 s; TXT 345,653 bytes in 76.2 s.
- SQLite only (PostgreSQL not measured); one Windows host; Linux memory UNVERIFIED.

**Update (2026-12-08): both targets met in a re-run, on the same host and fixtures.** The figures
above are the P6 record and stay as they were.
- **Fix 1 (`c70bee2`, bulk projection insert):** queued Mix A 162.4, 159.6 and 161.2 s.
- **Fix 2 (ADR 0027, committed as `e4c57b9`; a run keeps summaries, not analyses):**
  - queued Mix A 163.7, 163.7 and 165.2 s: **T1 MET**;
  - all 12 runs under 500,000,000 bytes, synchronous 155,484,160–158,871,552: **T2 MET**;
  - T6 pass.

Evidence: `docs/reports/FIX2_SYNC_MEMORY.md`. The official §11.4 verdict is
`docs/reports/PERFORMANCE_ADDENDUM_FIX2.md` (2026-12-08). Its summary is
`docs/reports/evidence/performance_summary_fix2.json`.

The harness recorded the run against `c70bee2` with an unclean tree. The Fix 2 changes were
present in the working tree, and were committed unchanged afterwards. No clean-commit re-run was
made; the addendum's §1 explains why none is required.

What stays unproven:
- one host, one fixture network, so a real network's time is longer;
- memory with discovery and history switched on (NOT MEASURED);
- Linux memory (UNVERIFIED);
- the synchronous runs were 3–9% slower than in the Fix 1 run, cause NOT MEASURED.

### 2.36 The Stage 10 gate is not passed (P8, 2026-12-07)

`docs/reports/STAGE_10_GATE_REVIEW.md`: **BLOCKED**, waiting on the user for T1 and T2 (§2.35,
A9 T3; T2 NOT MET under the applied reading, both paths). Live validation (P7a–P7c) NOT
EXECUTED. Gates 6–8 stay formally unresolved (O1).

*History:* at the review (2026-12-07) issue 44 also blocked the gate: the full suite had one
failing test, the capability ledger's `test_nothing_on_the_not_yet_list_is_actually_covered`.
Resolved 2026-12-08 in `b296b77` (R-10 removed from `NOT_YET`, approved): 3,526 passed, 0
failed, 3 skipped; coverage 94.39%, `domain/robots` 98%.

**Update (2026-12-08, Stage 10 closure): the blockers above are cleared. Stage 10 acceptance
itself is still the user's decision.**

- **T1 and T2 are MET** (§2.35; `docs/reports/PERFORMANCE_ADDENDUM_FIX2.md`).
- **Gates 6, 7 and 8 were accepted by the user** on 2026-12-08, with their limitations recorded,
  not resolved. Each stays open:
  - Issue 6: provider IP ranges, §2.29;
  - Issue 29: live archive, §2.16e;
  - Issue 31: bot catalogue, §2.19;
  - Issue 34: Content-Signal `use`, §2.22a.
- **Live validation (P7a, P7b, P7c) is accepted as "Not executed".** No live test was run. Every
  live figure stays NOT MEASURED.
- **The `Makefile` stays UNVERIFIED** (A11 option (c)). `make` is not installed on this host. The
  evidence is `tests/benchmarks/test_task_parity.py` and a verified `tasks.ps1`.
- **The final check results** are in `docs/PROGRESS.md` under "Stage 10 closure".

### 2.37 The redesigned dashboard and its cross-run pages (2026-12-08, uncommitted)

The dashboard was redesigned with new cross-run pages: Overview, Results with a slide-over panel,
Bot policies, Retrieval diagnostics, Reports and Settings. Their figures come from a read-only
query object ([ADR 0028](adr/0028-dashboard-read-model-and-cross-run-pages.md)). What they cannot
show:

- **Bot policies counts only origins whose robots.txt body was parsed.** This is intentional.
  Per-bot rows are a projection that exists only when a file was read (ADR 0021 §1: "no rows"
  means "nothing was read"). Origins that answered 404 (`full_allow`), a 5xx (`full_disallow`)
  or a challenge (`unknown`) are therefore not counted on that page, and the page says so. Their
  own verdicts are still shown on each origin's page and panel, recomputed from storage.
- **A run's "failed" tally includes a 404.** This is intentional. The queued run's
  `FinishRunWhenDone` (`application/use_cases/queued_run.py`) counts as completed only
  `success` and `redirected_success`, and marks a run `completed` only when every origin's rules
  were read. A run with a 404 is therefore `completed_with_failures`, although the origin's
  policy (`full_allow`) is right. The dashboard keeps these semantics and explains the tally on
  the run page. Whether a 404 should count as completed is open issue 45.
- **Bots cannot be chosen per analysis.** Every catalogued bot (20) is evaluated for every origin.
  The New analysis page says so.
- **The summary queries are not benchmarked.** They are aggregate scans of `origins`,
  `retrieval_attempts` and `origin_bot_policies`, run on every page view. The Overview makes
  about twenty queries (readiness included), and the sidebar's status lights poll every 15
  seconds per open page. They were checked only on the test database (fewer than 20 origins). Their cost on a large database is
  NOT MEASURED. "Needs you" is bounded (one count per status, plus at most five named hosts per
  status by a window function). The 14-day activity chart reads every attempt in its window.
- **Not built, because the platform must not do them:**
  - a home-page access check (login, CAPTCHA, "really open");
  - fetching sitemap pages;
  - a browser retry after a refusal, which `may_escalate` forbids;
  - A/B/C/H letter grades and "scraping allowed", which would collapse the status axes.
- **Not built, because no backend supports them:**
  - users and admin pages, environment switches, spend, folder watching;
  - a "try any other page" rule test (possible as a rule-matching-only route, but not approved);
  - a light/dark toggle.
- **The Results "Retrieved" time is the latest attempt's finish time.** Results lists origins
  newest first. Neither the Results page nor the Bot policies page can be sorted.
- **Visual checks were made in Chromium only**, by Playwright full-page screenshots at
  1440 × 900 and 820 × 1000. A full-page capture shows the sticky sidebar only as tall as the
  viewport; in a browser it stays fixed while the page scrolls. Firefox, WebKit and assistive
  technologies were not tested.

### 2.38 The loopback-only rule and the real socket (open issue 46, resolved 2026-12-10)

Until 2026-12-10 the ADR 0005 rule was validated on the `server.host` setting only, while uvicorn's
own `--host` chose the socket; `--host 0.0.0.0` with no key served the API to the network. It is
now enforced on every request's peer address and by `robots-intel serve` (ADR 0005 addendum).
What is still not covered:

- **A reverse proxy on the same machine looks local.** The application sees only the TCP peer and
  deliberately ignores forwarding headers. Configure the API key whenever a proxy fronts it.
- **Uvicorn run by hand can still bind any address,** and keeps uvicorn's own proxy-header
  handling on unless `--no-proxy-headers` is passed. Nothing in the application can stop a socket
  it is never told about; it refuses every remote request on it (403, before the body is read).
  But if such a hand-run server also trusts every proxy (`FORWARDED_ALLOW_IPS=*` or
  `--forwarded-allow-ips '*'`), uvicorn rewrites the client from `X-Forwarded-For` before the
  application sees it, and a remote caller claiming `127.0.0.1` is treated as local. Use
  `robots-intel serve`, which turns proxy headers off.
- **Not tested against a real non-loopback interface.** The remote cases are driven in process
  with chosen peer addresses; the one real-socket test binds loopback only, by design.

---

### 2.39 Per-run retrieval methods (ADR 0029, 2026-12-10, uncommitted)

- **Proven** (`test_queued_run.py`, `test_dashboard.py`, `test_api_runs.py`):
  - a run may choose its methods and their order;
  - the method actually used is the one recorded;
  - a challenge stops at the first chosen method;
  - a method skipped for an origin is stored with its reason (`origins.skipped_adapters`)
    and never shown as an attempt.
- **Not implemented:**
  - per-method timeouts: one `retrieval.timeout_seconds` applies to every method;
  - retries per method: only the queue retries a crash, and a refusal is never retried.
- **Not recorded:** an origin stored before migration `b7e3c1d9a2f4` has `skipped_adapters`
  `NULL`, shown as none.
- **Camoufox** launches from an ordinary terminal through `retrieval.camoufox_executable`
  (§2.3, ADR 0031). Inside the desktop app it still fails with `spawn UNKNOWN`.
- **When every chosen method is skipped for an origin**, nothing is sent and no retrieval
  status is invented. The job fails once, not three times, and the run page lists the origin
  under "Origins with no stored result" with each method's reason. Example: Camoufox alone for
  a real host that is not on a non-empty `browser_allowed_hosts`. Such an origin has no row in the results or exports; it
  appears only in that list and in the run's failed count.

### 2.40 The egress-region check (ADR 0030, 2026-12-10, uncommitted)

- **Off by default.** It detects and reports only. Nothing connects, switches or configures a
  VPN.
- **The country check asks about the configured `diagnostics.egress_ip`, not the live path**
  (ADR 0014 forbids discovering it). If the VPN reconnects through another country with the
  tunnel adapter still up, the check still reports the configured address's country.
- **Tunnel detection reads Windows `Get-NetAdapter` only.** Elsewhere a required tunnel is never
  verified. It works from adapter names and descriptions (TAP, Wintun, WireGuard, OpenVPN, VPN).
  An unusual VPN adapter name would not be recognised.
- **Proven with fakes only** (`tests/unit/test_egress.py`, `tests/unit/test_cli_egress.py`,
  `tests/integration/test_api_runs.py`). The real adapter list of this host was read once:
  Turbo VPN's `TAP-Windows Adapter V9` was reported `down`. No VPN was connected for a test, and
  no live run was made through one.

### 2.41 What the 2026-12-10 live validation could not show (uncommitted)

- **http/www variants were not shown live.** By design, the scheme variant applies only to an
  input on the default port, and an IP address or `localhost` has no www counterpart. Every
  loopback fixture has a port, so no fixture can produce a variant. Binding ports 80 or 443, or
  editing the hosts file, would be network changes, and none was made. The queued path is
  proven with a no-network fake (`test_variants_on_a_queued_run_become_their_own_origins_and_jobs`).
- **Archived history was not run live.** It asks the Internet Archive and Common Crawl, which
  are real websites. It is proven with the labelled fakes (`CannedHistory`, `FakeArchive`) only.
- **US egress was not verified live.** The Turbo VPN tunnel was down, and no egress IP or
  IP-intelligence key is configured. The check refused correctly (`disconnected`, exit 1). A
  verified US result has only been produced with fakes (§2.40).
- **A Playwright DNS lookup happens for a reserved name.** `https://shop.example`, chosen with
  Playwright, ended `dns_failure`: the name was looked up, and nothing was sent.

### 2.42 Automatic retrieval, and the challenge-escalation that was refused (ADR 0032, uncommitted)

- **The dashboard is automatic; the API override is legacy.** Method selection left the UI
  (ADR 0032). The application/API `adapters` override remains for programmatic use and for
  reading historical runs, but nothing in the dashboard reaches it. A caller using the API can
  still pin a subset/order.
- **A detected Cloudflare challenge is NOT escalated to the browsers.** The master prompt's
  PART 4A asked for exactly that; it was refused as challenge circumvention (PART 9, `CLAUDE.md`,
  `tests/unit/test_escalation.py`). A challenge stops the origin and is reported. On a protected
  real origin this platform will look *less* successful than a bypassing tool — correct, not a
  regression. This is a permanent design position, not a limitation to be lifted.
- **The live automatic matrix (2026-12-10) covered five classes, not all.** Proven live on
  loopback fixtures: success, Cloudflare challenge (stops), 404, 500, and a four-rung no-answer
  escalation on a closed port (real Playwright + Camoufox launches). **Not shown live:** a 429
  (no rate-limit fixture was stood up; its handling is unit-tested), a successful browser
  *fallback* that returns a file (the no-answer fixtures connection-fail at every rung by design,
  and a challenge is never escalated, so no live run ends with a browser returning robots.txt),
  discovery/variants/history on the automatic path (discovery was not toggled in the matrix; see
  §2.41), and anything against a real website.

### 2.43 Cloudflare compatibility (ADR 0033, 2026-12-11, uncommitted)

- **Not a verified bot.** The honest User-Agent does not make this bot Cloudflare-verified.
  Verification needs Web Bot Auth (a signing key and a hosted key directory on an owned domain) or
  IP validation (a static published egress or reverse DNS), plus owner registration. None of it
  exists or was built; it needs the owner's approval. The default UA's contact URL is
  `example.invalid` and must be replaced before any real deployment.
- **No proxy at all.** Ambient proxy variables are now ignored by every client. A deployment that
  can reach the internet only through a proxy will fail to connect. That is deliberate.
- **Body markers at 200/404 still do not confirm.** Without `cf-mitigated: challenge`, a 200 HTML
  challenge is `invalid_content` (never a success) and a 404 themed page stays `not_found`.
- **Not shown against real websites.** Every check above is on loopback fixtures. The invocation
  reason is derived from the attempt order and is not stored.

### 2.44 Browser-rung capabilities (ADR 0034, 2026-12-11, uncommitted)

- **Camoufox still needs its real path inside the desktop app.** The hint now names the path,
  but nothing sets it automatically: it is configuration, not something to guess at runtime.
  Outside the app, with no `camoufox_executable`, Camoufox reports *not installed*. It no longer
  downloads a build.
- **Diagnostics are files, not evidence.** They are not referenced from the database (no schema
  change), are joined by correlation id, and are never rotated or deleted by the platform.
  Headed mode was not exercised by an automated test (there is no display in CI); only its
  options are asserted.
- **The launch-failure wait is per adapter instance**, so it resets on restart. A failure inside
  `health()` does not start it; only a failed attempt does.
- **JavaScript rendering is the target document only.** Every subresource is aborted, so the
  rendered text is what the response itself produced. Nothing is rendered beyond robots.txt.

### 2.45 Final completion pass (2026-12-11, uncommitted)

- **The contact URL is still the placeholder `example.invalid`.** No approved, project-owned
  contact URL exists anywhere in the repository or its documentation, so none was invented. It
  is a deployment configuration item: set `ROBOTS_INTEL__RETRIEVAL__USER_AGENT`. `/readyz` and
  the System page warn while the placeholder is in use.
- **Not Cloudflare-verified.** Verification needs Web Bot Auth (an Ed25519 key and a hosted key
  directory) or a published static egress, plus registration by an organisation account. All of
  that is owner infrastructure; none of it was created or simulated. The System page says so.
- **API path redaction is a pattern, not a proof.** `GET /api/v1/adapters` replaces Windows
  drive, UNC and common POSIX absolute paths with `<local path>`. A path in an unusual form, such
  as a relative path or an uncommon POSIX root, would pass through. The dashboard keeps the
  paths on purpose: it is the operator's own loopback console.
- **The review launch script finds browsers by file layout.** It picks the newest Camoufox build
  with a `version.json`, under the first `Packages\Claude_*` store that holds one, then under
  `%LOCALAPPDATA%`. A different layout means the rung reports itself unusable. It never guesses
  further, and it never downloads.
- **A browser-marker run regenerates `var/screenshots`.** `pytest -m "nocrawl and browser"`
  includes the dashboard E2E test. That test rewrites the 12 PNGs `01`–`07` in place.
  On 2026-12-11 that replaced the 2026-12-10 20:58 UTC generation, of which no copy exists.
  The 05:27 UTC generation is kept in the review folder. **Fixed 2026-12-11** (preservation
  task): each E2E session now writes its own `var/screenshots/e2e-<time>-<id>/` and refuses
  to overwrite. *Verified 2026-12-11 (final completion):* one `pytest -m browser` run of the E2E
  test, with all 254 existing PNGs hashed before and after. None changed, and the run wrote 12
  new files to `var/screenshots/e2e-20261211T070447Z-27040-df1949/`. The helper has 15 unit
  tests (`tests/unit/test_e2e_screenshots.py`).

### 2.46 Final end-to-end completion (2026-12-11, uncommitted)

- **Issue 42 fixed, but not re-benchmarked.** The fixture tests prove the decoded-size rule on
  the http and curl_cffi rungs. The Playwright and Camoufox rungs read the browser's own decoded
  body and were not changed. `docs/reports/ADAPTER_BENCHMARK.md` still shows the old `oversize`
  rows and was not regenerated (that takes about 17 minutes).
- **A cut-off multipart upload is refused by its missing closing boundary.** A client that sends
  a complete-looking body with a forged closing boundary but truncated data inside a part cannot
  be detected. The parsed rows are reviewed before anything starts, so the user sees them.
- **The non-loopback socket test needs a LAN address.** `tests/integration/test_serve_socket.py`
  checks every IPv4 address the host name resolves to. On a host with no non-loopback address,
  that part checks nothing beyond loopback.
- **Release artefacts were not built.** The final ZIP (brief §13 item 16) needs an approved commit,
  a clean clone and the owner's decision on which documents ship (issue 48,
  `docs/RELEASE_DOCUMENT_INVENTORY.md`). None of that was available, so no ZIP exists.

### 2.47 Our crawler's User-Agent match (ADR 0035, 2026-12-11, uncommitted)

- **Origins stored before migration `c4d2e8f1a6b3` show "not recorded"** in the User-Agent
  match, Allow, Disallow and Sitemaps columns. Nothing is backfilled automatically.
  `POST /api/v1/origins/{id}/reanalyse` records the summary from the stored bytes, without
  refetching. The protected databases were not migrated or reanalysed.
- **The match uses the identity the run recorded.** A run created under another User-Agent is
  judged against that one, which is correct for evidence but can surprise someone who has since
  changed `retrieval.user_agent`.
- **Exports and the CLI report do not carry the summary yet.** Changing the versioned
  `report.schema.json` is a separate decision. The API and the dashboard carry it.
- **"N/A" covers several situations:** no usable file (404, refusal, challenge, failure,
  unreadable content), an empty body, a file of only comments and blank lines, and a configured
  User-Agent with no product token. The retrieval column and the explanation tell them apart.
- **Profiles with fallbacks** (Google, Bing, Yandex) can match our token only through their
  documented fallback lists, and none of those lists names our token. So, in practice, a
  match is our own name, `*`, or nothing.

### 2.48 Four methods by default, and interrupted answers (ADR 0036, 2027-01-01, uncommitted)

- **No real website was contacted.** Everything is proven on loopback fixtures and stubs. How often
  a real origin cuts a refusal short, and how often a later method then succeeds, is unmeasured.
- **Camoufox needs its real path on this host.** With `retrieval.camoufox_executable` set,
  `pytest -m camoufox` gave 77 passed, 0 skipped (2027-01-01), run from inside the Claude desktop
  app. Without it the launch fails with `spawn UNKNOWN` and the method is skipped with that reason.
- **Camoufox's own network identity is probably not what an origin sees.** Both browser methods
  fetch through `route.fetch`, which is Playwright's own HTTP client, not the browser's. So the
  fourth method may succeed no more often than the third. Seen in the code path, not measured.
- **An interrupted answer on the browser rungs is read from Playwright's call log**, which is not a
  stable interface. A future Playwright could change it; the tests would fail, and the effect would
  be a technical failure instead of the real status.
- **On those rungs the partial body is lost.** An interrupted challenge that is recognisable only
  from its page text, with no `cf-mitigated` header, is then recorded by its status alone: a 403 is
  still `access_denied` and stops, but a 200 is a technical failure and may escalate.
- **A redirect to another host is checked by the address guard, not by any list,** unless
  `browser_allowed_hosts` is filled in.
- **An unreachable origin takes longer.** Four methods may each use `retrieval.timeout_seconds`.

### 2.49 A temporary fork stands in for orjson (ADR 0037, 2027-01-01)

- **`meteorjson` is maintained until 31 May 2027 only.** It replaces orjson, which has four unfixed
  vulnerabilities. Before that date, move to a fixed orjson or to a Camoufox that does not need it.
- **The fork has three medium advisories of its own without a release yet** (dataclasses, time zone
  objects that raise, NumPy datetimes). Camoufox was not found to serialise any of them. Take
  the next `meteorjson` release when it appears.
- **Installing with plain pip brings orjson back.** Only uv reads the exclusion in `pyproject.toml`.

## 3. Known narrow behaviours worth knowing about

### 3.1 Encoding detection prefers the bytes over the declaration

Strict UTF-8 is tried before the declared charset, because a single-byte
charset decodes anything and so can never report a mismatch. A genuine
iso-8859-1 file whose bytes are also valid UTF-8 would be decoded as UTF-8;
such a file is almost always pure ASCII, where the two agree. See
[ADR 0008](adr/0008-robots-slice-decisions.md) §4.

### 3.2 Duplicate groups are not merged by the parser

`ParseResult.groups` may contain more than one group for the same token. The
parse is lossless, and RFC 9309 §2.2.1's union is applied by `select_group` at
match time. Code that reads groups directly instead of through `select_group`
will get this wrong. See [ADR 0008](adr/0008-robots-slice-decisions.md) §3.

### 3.3 A high-port redirect is reachable only in a test environment

The SSRF guard allows ports at or above 1024 only while
`retrieval.allow_private_addresses` is set, which `Settings` refuses outside a
test environment and warns about at startup. In production the allowed ports
are 80, 443, 8080 and 8443. See
[ADR 0008](adr/0008-robots-slice-decisions.md) §6.

### 3.4 A rendered challenge interstitial is not escalated to a browser

The ladder escalates only on `TIMEOUT`, `CONNECTION_FAILURE` and
`TLS_FAILURE`. `INVALID_CONTENT` is deliberately not in that set, and unlike
the other exclusions this one is a gap rather than a principle: a
JavaScript-rendered interstitial served with status 200 classifies as
`HTML_SOFT_404`, and a browser rung could in principle render it into
something readable. It is not escalated because the browser adapter classifies
the bytes it fetched, before any render, so the escalation would spend a
browser launch to reach the same classification. Closing it properly means
rendering and re-classifying, which is Stage 7 work. ADR 0009 §1.

### 3.5 Two deadlines guard one curl_cffi hop

`curl_cffi`'s own `timeout=` does not bound a streaming request in 0.17.0, so
each hop is wrapped in `asyncio.timeout` as well. Both are passed on purpose:
curl's still bounds the connect phase, and ours bounds the hop. The practical
consequence is that a `TimeoutError` from that rung may come from either, and
only the elapsed time distinguishes them. ADR 0009 §9.

*Changed 2027-01-01 (ADR 0036):* `CurlOpt.TIMEOUT_MS` is now set as well and does bound the whole
transfer, and curl reports the answer it had when time ran out. Ours fires two seconds later, as a
backstop only.

### 3.6 A redirect chain can take up to five times the configured timeout

The timeout is per hop on every rung, matching what `httpx` does for a single
request, and the adapters drive redirects by hand. A five-hop chain of slow
responses can therefore spend five deadlines. Bounding the whole attempt
instead would be a different and defensible choice; it is not what is
implemented, and a per-origin wall-clock budget belongs with the Stage 9 job
queue rather than inside an adapter.

*Changed 2027-01-01 (ADR 0036):* this holds for http and curl_cffi only. The browser rungs now give
the whole chain one timeout.

### 3.7 Discovery and history are off by default

crt.sh, passive DNS, Wayback CDX and the Common Crawl index are rate-limited,
flaky, or need keys. They are disabled by default, are never called in CI, and
nothing in a report depends on them unless a run asks for them.

### 3.8 Two documented disagreements with protego

The differential test against protego 0.7.0 (`tests/unit/test_protego_differential.py`) allows
exactly two kinds of disagreement, pinned by count (12 and 0 in a seeded 7500-decision corpus)
and by example:

- an empty query (`/page?`): this matcher compares `/page`, protego `/page?`;
- `:` or `/` in a query: this matcher percent-encodes them as RFC 9309 Figure 4 does, protego
  does not.

Any other disagreement fails the test. Real-world robots.txt bodies were limited to those held in
this repository (the sample fixture and the recorded archive captures).

### 3.9 Parser 1.1.0 changes some verdicts on literal `*`, `$` and query `:`/`/`

Stage 8 fixed two RFC 9309 encoding defects (ADR 0020 §3). A URL containing a literal `*` or `$`,
or `:`/`/` in its query, can now get a different verdict from a parse stored at 1.0.0. Stored
parses are reparsed from stored bytes, without a request, when `documents_needing_reparse` finds
them.
