# Limitations

What this system does not do, cannot do, or does differently from what a reader
might reasonably assume. Kept here so that nothing in this repository has to be
read optimistically.

Every entry says what the limitation is, why it exists, and how it would be
resolved. An entry is removed only when the thing is actually proven, with the
command that proved it recorded in `docs/PROGRESS.md`.

Last updated: Stage 8, 2026-12-05.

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

### 2.3 Camoufox is implemented and has never launched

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

So the Camoufox rung's evidence is unit-level only. It is never reported as
working: `availability()` says installed, `health()` prints the launch error
verbatim, `robots-intel adapters` prints `WILL NOT LAUNCH` with that error,
and all 27 `-m camoufox` tests skip with it. The CI job may skip and runs with
`-rs`, so a run where Camoufox did nothing says so rather than showing a green
tick that means nothing. This entry leaves the file when a real Camoufox
launch is recorded in `docs/PROGRESS.md`.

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
  guard approves the host before the request and cannot verify afterwards
  which address was reached, so a DNS answer that changes in between is not
  caught on this rung. The httpx and curl_cffi rungs verify the peer address
  after the fact and do catch it.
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

### 2.13 No certificate has been seen on a live origin

The TLS fixture matrix is real — real certificates, real handshakes, real
`ssl` servers — and all of it is generated here and served from 127.0.0.1
([ADR 0011](adr/0011-trustme-for-the-tls-fixture-matrix.md)). Nothing has
verified a publicly issued certificate, read a real chain, or met the
intermediate-certificate problems that the legacy `NODE_USE_SYSTEM_CA`
workaround existed for.

Resolved by the Stage 10 validation run, with the chains actually encountered
recorded.

### 2.14 The limiter's circuit breaker is tested but not wired

`TokenBucketRateLimiter` has a per-host breaker — `note_failure`, `note_success`,
`is_tripped` — and `tests/integration/test_rate_limiter.py` proves it trips at
the threshold and recovers after its window. Nothing outside the tests calls
any of the three, so today a host that keeps failing is *not* left alone by the
breaker; it is only spaced by the one-per-second floor and held off by any
`Retry-After` it sends. Stage 6e deferred the wiring to Stage 9: runs are
sequential with one ladder per origin, so no host can accumulate failures, and
wiring it needs an "origin skipped" analysis shape (ADR 0014 §12, open issue 26).

### 2.15 Run-level concurrency settings are inert

`retrieval.global_concurrency` and `retrieval.browser_concurrency` are validated
by `config.py` and read by nothing: `AnalyseRun` analyses origins one at a time.
The per-host in-flight cap (`RateLimiter.hold`, default 1) holds regardless,
because `AnalyseOrigin` takes it around the ladder. The global and browser caps
become live when the job worker runs origins concurrently (Stage 9, open issue
27).

### 2.16 The diagnosis reaches the report and the CLI, not the API

Stage 6e wired the Master Agent: every origin in a run gets a diagnosis (root cause, plan, patch
proposals) in the JSON report's `origins[].diagnosis` and in `robots-intel analyse` output, and
`ReportDiagnosis` recomputes one from storage. The API's diagnosis endpoints are still Stage 9
stubs, so an API consumer sees none of it. The root-cause weights and thresholds (ADR 0014 §1)
were chosen against constructed observations, not measured on live origins (§2.10).

### 2.16a IP intelligence has never asked a real provider

The `http` provider is proven through `httpx.MockTransport` only. No real provider's answer
shape has been seen; `normalise_provider_record` accepts the shapes the legacy code handled.
The default is `none`, which reports an explicit unknown.

### 2.16b One intermittent thread-exception warning

One full-suite run on 2026-12-05 failed `test_metrics_serves_the_prometheus_text_format` with
`PytestUnhandledThreadExceptionWarning: Exception in thread … (_connection_worker_thread)` — an
aiosqlite worker thread raising after its test, surfaced in whichever test the collector ran next.
The test passed alone and the next full run was green (2601 passed). Open issue 28.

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

### 2.22 Analysis results are recomputed, not stored, and no API route serves them yet

Per-rule analysis, per-bot policies and extension readings reach the JSON report and the CLI.
They are pure functions of stored bytes, parse and catalogue, recomputed on demand; the
normalised groups/rules/bot-policy/findings tables ADR 0007 §6 planned are deferred to Stage 9,
which also adds the API routes (ADR 0020 §6, §7).

### 2.23 Extension directives are read, never applied

Clean-param, Content-Usage (AIPREF draft, read tolerantly), Request-rate and Visit-time are
parsed and reported; none changes a verdict, which RFC 9309 leaves to Allow/Disallow alone.
Content-Usage follows a draft that may change; unknown keys are kept rather than refused.

---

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

### 3.6 A redirect chain can take up to five times the configured timeout

The timeout is per hop on every rung, matching what `httpx` does for a single
request, and the adapters drive redirects by hand. A five-hop chain of slow
responses can therefore spend five deadlines. Bounding the whole attempt
instead would be a different and defensible choice; it is not what is
implemented, and a per-origin wall-clock budget belongs with the Stage 9 job
queue rather than inside an adapter.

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
