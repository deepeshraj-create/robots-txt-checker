# REUSED COMPONENTS

Stage 2 deliverable, companion to [AUDIT.md](AUDIT.md).

## The reuse question, answered honestly

The brief says to reuse only components that have a clear interface, fit the new architecture, and
get independent tests in the new tree. The legacy system is JavaScript; the new tree is Python
([ADR 0001](adr/0001-python-stack-and-legacy-node-as-reference.md)). **No legacy module is reused as
code.** There is no shared runtime, no import, no subprocess call, no vendored file.

So "reuse" here means one of three things:

- **REIMPLEMENT** — the legacy module is a read specification. Its behaviour is reproduced in Python,
  its test cases become Python tests, and where fixtures exist the two implementations are compared
  on identical input. This is the overwhelming majority.
- **REFERENCE** — read for engineering guidance (a protocol, a wording, a data table) without
  reproducing behaviour one-to-one.
- **DROP** — not carried forward at all.

Every row below is a deliberate decision. Nothing in the Cloudflare Master Agent capability
inventory (AUDIT.md §5) is dropped.

## Legend

**Interface quality** — how cleanly the legacy unit can be lifted into a port.
`clear` = pure function or well-bounded class, explicit inputs/outputs.
`mixed` = clean core with transport or I/O woven in.
`entangled` = only meaningful inside its host app.

**Test status** — the legacy coverage that becomes the port's starting test set.

## Robots.txt engine

| Component | Interface | Legacy tests | Decision | Target in the new tree | Notes |
|---|---|---|---|---|---|
| `src/robots/parser.js` — `parse`, `rulesFor`, `agentMatches`, `checkPath`, `normalisePath`, `aiBotsBlocked` | clear (pure) | `robots_analysis.test.js`, `robots_parity.test.js` | **REIMPLEMENT** | `domain/robots/parser.py`, `domain/robots/matcher.py` | Group semantics and longest-match/Allow-wins kept exactly. Parse becomes **lossless** (R-03) and matching becomes **linear-time** (R-01), both deliberate improvements. Drop the global pattern cache (R-02). |
| `src/robots/analyze.js` — `analyzeRobotsText` and friends | clear (pure, 540 lines) | `robots_analysis.test.js` (23) | **REIMPLEMENT** | `domain/robots/analysis/` | The single richest specification in the legacy tree. Per-rule explanation, override/conflict detection, per-bot verdicts, warning catalogue, summary. |
| `analyze.js` `EXTENSIONS` table | clear (data) | covered indirectly | **REIMPLEMENT as data** | `domain/robots/extensions.yaml` | 12 directives with category and support notes. Becomes the brief's declarative extension registry. |
| `analyze.js` `MISSPELLINGS` map | clear (data) | covered indirectly | **REFERENCE** | test corpus for the edit-distance detector | The brief wants edit distance, not a fixed map; the 25 entries become the cases it must catch. |
| `analyze.js` `COMMON_BOTS` (25) + `robots_checker_web/lib/config.js` `AI_BOTS` | clear (data) | covered indirectly | **REIMPLEMENT as data** | `domain/bots/bots.yaml` | Merge both lists. The brief's required 20 seed bots are a near-superset; legacy adds `anthropic-ai`, `Google-CloudVertexBot`, `Diffbot`, `cohere-ai`, `MistralAI-User`, `Meta-ExternalAgent`. Every entry needs `last_verified`; unverifiable ones marked `unverified`. |
| `analyze.js` `pctNormalize` | clear (pure) | covered indirectly | **REIMPLEMENT** | `domain/urls/percent_encoding.py` | RFC 9309 §2.2.2. Correct as written; now applied in matching too (R-05). |
| `src/robots/fetch.js` `robotsOnly` | clear (pure) | `robots_retrieval.test.js` | **REIMPLEMENT** | `infrastructure/retrieval/policy.py` `RetrievalPolicy` | The legacy guard is already the brief's design: http(s) only, no userinfo, path exactly `/robots.txt`, no query, applied per redirect hop. |
| `src/robots/fetch.js` `edgeEligibility` + `EDGE_ELIGIBLE` | clear | `robots_retrieval.test.js` | **REIMPLEMENT** | `application/orchestrator/escalation.py` | The error-code allow-list is the escalation rule the brief asks for, already excluding refusals and challenges. Extend from one browser to curl_cffi → Playwright → Camoufox. |
| `src/robots/fetch.js` `classifyRobotsAnswer`, `failureKind`, `POLICY` | clear | `robots_retrieval.test.js`, `agent_diagnosis.test.js` | **REIMPLEMENT, widened** | `domain/robots/status.py` | Legacy 3-value policy expands to the brief's four axes. 4xx-except-429 → `full_allow` and 5xx → `full_disallow` are **new**; legacy collapsed both to `UNKNOWN`. |
| `src/robots/fetch.js` `protectionIndicators` | clear | `robots_retrieval.test.js` | **REIMPLEMENT** | `domain/diagnostics/providers.py` | Feeds CF-06. |
| `src/robots/archive.js` | clear | `robots_intelligence.test.js` | **REIMPLEMENT** | `infrastructure/history/wayback.py` | CDX + `id_` raw replay of the exact robots.txt URL; opt-in, off by default, never overrides a live result. |
| `src/robots/inputs.js` + `robots_checker_web/lib/inputs.js` | clear | `robots_inputs.test.js` (9), `inputs.test.js` (10) | **REIMPLEMENT** | `application/inputs/` | Two legacy implementations of the same thing → one Python implementation. Add the brief's MIME/extension checks and macro/formula refusal. |
| `src/robots/export.js` | mixed (exceljs) | `robots_analysis.test.js`, `robots_retrieval.test.js` | **REIMPLEMENT** | `infrastructure/reporting/` | Column sets and sheet layout are a useful starting spec; openpyxl replaces exceljs and large reports must stream. |
| `src/robots/jobs.js` | mixed | `robots_retrieval.test.js` | **REIMPLEMENT** | `application/jobs/` | Concurrency/progress/cancellation semantics kept; file results replaced by DB-backed, idempotent, resumable jobs. |
| `robots_checker_web/lib/classify.js` (A/B/C/H) | clear | `deadsite.test.js`, `reason.test.js` | **REFERENCE** | — | Status letters superseded by the multi-axis taxonomy. The plain-English reason strings are good wording to carry into the dashboard. |
| `robots_checker_web/lib/summary.js` (path → site feature) | clear | `summary.test.js` | **REFERENCE** | optional dashboard copy | Not required by the brief; pleasant explanation layer. |

## Cloudflare Master Agent

All 46 inventory entries are **REIMPLEMENT**. Grouped here rather than repeated per module.

| Component group | Interface | Legacy tests | Target in the new tree |
|---|---|---|---|
| `src/diagnose/*` — nine categories, `common.js` result shape, `observation.js` validation | clear (pure; `diagnose()` makes no request) | `diagnose.test.js` (26), `agent_diagnosis.test.js` (16) | `domain/diagnostics/` — stays pure, which is exactly the brief's domain layer |
| `src/diagnostics/{challenge,headers,rootcause,ratelimit,behaviour,findings}.js` | clear | `diagnostics.test.js` (66) | `domain/diagnostics/` |
| `src/diagnostics/{network,ip}.js` | mixed (dns/net/tls, HTTP provider) | `diagnostics.test.js` | `infrastructure/network/` + `domain/diagnostics/` split along the I/O boundary |
| `src/diagnostics/browser.js` (local probe site + JS categories) | mixed | `diagnostics.test.js` | `infrastructure/retrieval/` probe + `domain/diagnostics/javascript.py` |
| `src/diagnostics/{orchestrator,planner}.js`, `src/policy.js`, `src/patches.js`, `src/orchestrator.js` | mixed | `diagnostics.test.js`, `agent.test.js`, `unit.test.js` | `application/diagnostics/` |
| `src/detector.js` (`CATEGORIES`, `KNOWN_DEFECTS`, `parseRetryAfter`) | clear | `agent.test.js`, `unit.test.js` | `domain/diagnostics/detector.py` |
| `src/reports.js` | clear | `diagnostics.test.js` | `infrastructure/reporting/diagnostics.py` |
| `src/robots/diagnosis.js` | clear | `agent_diagnosis.test.js` | `application/diagnostics/retrieval_diagnosis.py` |

### Departures recorded at Stage 6a

Two of these are reimplemented *against* the legacy behaviour rather than
matching it, so a diff of the outputs will differ on purpose
([ADR 0010](adr/0010-diagnostics-confidence-and-the-managed-robots-block.md)):

| Legacy behaviour | New behaviour | Where |
|---|---|---|
| `server: cloudflare` is a positive provider identification (AUDIT CF-04, CF-07) | the ceiling for any provider is `Confidence.INDICATED`; `WHY_NEVER_CONFIRMED` states why in the code | `domain/diagnostics/providers.py` |
| a 403 or challenge-looking HTML reaches `challenge_detected` alongside `cf-mitigated` (AUDIT CF-01) | `cf-mitigated: challenge` is the only confirming signal; a bare 403 is `ACCESS_DENIED` at `INDICATED` | `domain/diagnostics/challenges.py` |

And one has no legacy counterpart at all: `domain/diagnostics/managed_robots.py`
splits a Cloudflare-prepended managed block from the origin's own file. There is
nothing to regress against, and its marker strings are unverified
(`docs/LIMITATIONS.md` §2.11).

### Departures recorded at Stage 6b

| Legacy behaviour | New behaviour | Where |
|---|---|---|
| `classifyNetworkError` matches bare substrings, so `/dns/` caught "the DNS server's proxy" in a reset and `/cert\|tls/` caught "uncertain" | bounded patterns; the misread sentences are test cases | `domain/diagnostics/network.py` |
| `diagnoseNetwork` reads the certificate from Node's `getPeerCertificate()` after a `rejectUnauthorized: false` handshake, with no record that verification was off | the verifying handshake is the real one and its verdict is `verified`; a second non-verifying handshake reads the certificate *only* to explain the failure and sets `read_without_verifying` | `infrastructure/network/probe.py` |
| any verification failure yields the untrusted-chain finding, alongside whatever else was found | the generic finding fires only when nothing specific explains the refusal | `domain/diagnostics/certificates.py` |
| `net/tls_store.js` rebuilds the trust store to work around `NODE_USE_SYSTEM_CA` | not ported. Python has no such defect; `ssl.create_default_context()` as it comes (AUDIT §12.1) | — |

`tls.checkServerIdentity` has no Python counterpart — `ssl.match_hostname` was
removed in 3.12 — so `name_matches` is new code against RFC 6125 §6.4.3 rather
than a port.

### Departures recorded at Stage 6c

All listed with their tests in [ADR 0012](adr/0012-http-headers-rate-limiting-and-our-own-behaviour.md).

| Legacy behaviour | New behaviour | Where |
|---|---|---|
| `headers.js` grades *other* crawlers' request headers | a self-check on our own request configuration, every finding `OUR_OWN_BEHAVIOUR` at `CONFIRMED` | `domain/diagnostics/http_headers.py` |
| `server`, `cf-ray`, `cf-mitigated` reported by three modules | provider identity only from `providers.py`, challenge class only from `challenges.py` | `domain/diagnostics/http_headers.py` |
| one finding per header checked, fine or not | only problems are reported; a clean request gives an empty tuple | `domain/diagnostics/http_headers.py` |
| `parseRetryAfter` accepts IMF-fixdate only | all three RFC 9110 date forms and delta-seconds; used by every adapter | `http_headers.parse_retry_after`, `infrastructure/retrieval/evidence.py` |
| `analyzeRateLimit` can say "not retryable, no delay, not stopped" | `stop` is derived from the delay | `domain/diagnostics/rate_limit.py` |
| `nextDelayMs` jitters with `Math.random()` | jitter is a parameter in `[-1, 1]` | `domain/diagnostics/rate_limit.py` |
| `DomainScheduler`: 2 in flight per host, no start spacing, library only | one start per second per host (an unjittered floor), 1 in flight per host, bounded `Retry-After`, breaker; one instance, constructed only in the composition root (R-13) | `infrastructure/system.py` `TokenBucketRateLimiter` |
| `behavior.js` limits: 60/min, 4 concurrent, 250 ms floor; flags endpoint concentration; parses URLs | our own limits (1/s, one at a time); concentration dropped (all our traffic is `/robots.txt`); host and path arrive split | `domain/diagnostics/behaviour.py` |
| `x-forwarded-for` on a response is a proxy signal | not a signal; origins echo it from their own load balancer | `domain/diagnostics/http_headers.py` |

### Departures recorded at Stage 6d

All listed with their tests in [ADR 0013](adr/0013-browser-and-javascript-diagnostics.md).

| Legacy behaviour | New behaviour | Where |
|---|---|---|
| a browser crash or launch failure is an outcome of the *visit*, and the manager falls back to the other adapter | a crash or an unapproved host is a per-request skipped rung, never an attempt with a status and never a reason to escalate | `domain/diagnostics/browser.py`, `domain/errors.py`, `application/use_cases/retrieve_robots.py` |
| `BROWSER_ALLOWED_HOSTS` empty refuses every non-loopback host for every adapter, with an authorization reference per visit | empty: both any public host (Camoufox loopback only with `camoufox_public_hosts=false`, ADR 0036); non-empty: both only listed hosts; no per-visit reference, because a robots.txt fetch is not a handoff | `config.py`, `infrastructure/retrieval/browser.py` |
| `FORBIDDEN_OPTIONS` deny-list, including `fingerprint` and `i_know_what_im_doing` | an allow-list of launch options; both of those are required, because one identity is pinned | `infrastructure/retrieval/camoufox.py` |
| probe page reads `navigator.userAgent` and `navigator.platform` | reads no fingerprint surface | `infrastructure/retrieval/browser_selftest.py` |
| a JavaScript-only page is answered with "render it in a browser for extraction" | `NOTHING_TO_RENDER`: rendered output would be site content, never a robots.txt | `domain/diagnostics/javascript.py` |
| markup stripped by a lazy regex, quadratic on unclosed tags | linear `readable_text` | `domain/diagnostics/markup.py` |

### Departures recorded at Stage 6e

All listed with their tests in [ADR 0014](adr/0014-root-cause-recovery-and-the-wired-master-agent.md).
The planned targets in the table above (`application/diagnostics/`, `domain/diagnostics/detector.py`,
`infrastructure/reporting/diagnostics.py`) were placed as the ADR's table records.

| Legacy behaviour | New behaviour | Where |
|---|---|---|
| any non-zero score names a cause, so a bare 403 is "WAF" (R-08) | weighted evidence with contradictions; `UNKNOWN` with a reason below 2.5 points, on a 90% tie or under 0.6 confidence; a bare 403 is `UNKNOWN` with WAF as an alternative | `domain/diagnostics/rootcause.py` |
| Cloudflare error codes are text in an explanation | 1009 names `GEOGRAPHIC_RESTRICTION`, 1015 names `RATE_LIMITED`, and either discounts the generic WAF reading | `domain/diagnostics/rootcause.py` |
| recovery methods include `approved_api`, `approved_feed`, `authorized_browser` | refused as unrecognised: each fetched page content through another channel. Allowed: owner-supplied copy, owner allow-listing, human verification (each with a reference), backoff, stop | `domain/diagnostics/recovery.py`, `config.py` |
| the refused technique list is checked where a plan is executed | every plan text is checked against one refused vocabulary, in tests, for every cause | `domain/diagnostics/safety.py` |
| IP intelligence may look up the local egress address through a discovery service | the operator configures `diagnostics.egress_ip`; nothing discovers it; private addresses are never looked up | `domain/diagnostics/ip.py`, `infrastructure/network/ip_intel.py` |
| `patternCache`, a module-level map cleared at 20,000 entries (R-02) | no module-level mutable state in `domain/robots` or `domain/diagnostics`, asserted by an AST scan | `tests/unit/test_no_global_state.py` |
| patch proposals may target any path | only this tree's `src/robots_intel/`, `tests/`, `docs/`, `alembic/`; never the legacy repository; a human approves | `domain/diagnostics/defects.py` |

### Departures recorded at Stage 7a

[ADR 0015](adr/0015-discovery-from-evidence-and-the-stage-7-plan.md). The legacy tree has no
discovery module; its only host evidence is `archive.js` `archiveHosts`.

| Legacy behaviour | New behaviour | Where |
|---|---|---|
| `archiveHosts` takes the site's host and a redirect target whose path is a robots.txt, at most two, for an archive lookup | redirect targets are one of three evidence sources (with `Sitemap:` and `Host:` lines); every host keeps its evidence line and a confidence; capped and one hop | `domain/origins/discovery.py` |
| no variants | scheme, www and default-port variants, each a configured switch, never combined | `domain/origins/discovery.py` `variants_for` |
| no record of robots.txt files below the root | recorded as `non_standard_candidate` resources when evidence mentions them; never fetched | `domain/origins/discovery.py` `non_standard_candidates` |

### Departures recorded at Stage 7b

[ADR 0016](adr/0016-certificate-transparency-and-the-common-crawl-index.md). The legacy tree has
no third-party host source (Stage 7a: its only host evidence is `archive.js` `archiveHosts`).

| Legacy behaviour | New behaviour | Where |
|---|---|---|
| no Certificate Transparency | crt.sh asked about the site root, unexpired certificates, names filtered to related hosts (confidence 0.7) | `infrastructure/discovery/sources.py` `CertificateTransparencySource` |
| no Common Crawl index query | the newest collection, restricted to robots.txt captures by the index's own filter and `fl=url,status` (confidence 0.75) | `infrastructure/discovery/sources.py` `CommonCrawlIndexSource` |
| — | a separate `EvidenceClient` with its own exact allow-list, no redirects, a byte cap, a TTL cache and the one shared rate limiter | `infrastructure/discovery/client.py` |

### Departures recorded at Stage 7c

[ADR 0017](adr/0017-robots-txt-history-from-the-archives.md). The legacy `archive.js` (AUDIT §6.8)
queries the Wayback CDX and raw replay for the exact robots.txt URL, only when the live result was
`UNKNOWN`.

| Legacy behaviour | New behaviour | Where |
|---|---|---|
| Wayback only | Wayback and Common Crawl (one WARC record by byte range, from the `robotstxt` subset) | `infrastructure/history/sources.py` |
| asked only when the live result was `UNKNOWN` | asked when history is switched on, whatever the live result (wired in Stage 7e); never alters it | `application/use_cases/collect_history.py` |
| captures as the CDX lists them | filtered to the origin's exact host and port (both archives fold `www.`), collapsed to changes by digest, sampled evenly, oldest and newest kept | `domain/history/snapshots.py` |
| replay redirects followed by the shared fetcher | each redirect checked against the archive allow-list; a replay that lands on another URL's capture is reported as such | `infrastructure/discovery/client.py`, `infrastructure/history/sources.py` |
| snapshot held in the report only | bytes stored as content-addressed raw documents, a `history_snapshots` row per kept capture | `infrastructure/persistence/` |

### Departures recorded at Stage 7d

[ADR 0018](adr/0018-snapshot-diffs-and-the-policy-timeline.md). The legacy tree shows one archived
copy and has no diff or timeline; both are new. The verdict-across-probe-paths rule moved from
`analyse_origin` into `domain/robots/matcher.py` (`verdict_across`, `first_crawl_delay`) so live
analysis and history share it; behaviour unchanged (the existing analysis tests pass unchanged).

### Departures recorded at Stage 7e

[ADR 0019](adr/0019-history-in-runs-the-report-the-cli-and-the-api.md). The legacy tree asks the
Wayback Machine from inside the retrieval of one URL when the live result is `UNKNOWN`, for any
host. Here a run asks the archives for **input** origins only, when history is switched on,
whatever the live result, and never about an IP address or a single-label name. The archive
answer is a report block, CLI lines and two API routes that read storage only.

### Departures recorded at Stage 8

[ADR 0020](adr/0020-the-analysis-engine-rules-bots-and-rfc-conformance.md). The legacy tree
judges every bot with one matcher and a hard-coded list of AI crawler tokens. Here the catalogue
is a data file (`domain/bots/bots.yaml`), loaded strictly, with every entry marked unverified;
each bot is judged under its own parser profile, and a profile that disagrees is listed beside
the answer. The legacy tree has no per-rule analysis; shadowed, redundant and unreachable rules
are new, decided by a sound and incomplete containment check. Two RFC 9309 encoding fixes
(literal `*`/`$` in a URL, `:`/`/` in a query) were found by the official example fixtures,
not taken from the legacy matcher, and bumped the parser to 1.1.0.

## Network and transport

| Component | Interface | Legacy tests | Decision | Target | Notes |
|---|---|---|---|---|---|
| `src/net/netguard.js` | clear | `browser_guard.test.js` (5), `net_fetch.test.js` (7) | **REIMPLEMENT** | `infrastructure/network/ssrf.py` | Guarding at DNS-lookup time on every hop is the right design. The brief adds CGNAT, multicast, reserved, IPv6 ULA, cloud-metadata ranges, IPv4-mapped IPv6, and decimal/octal IP forms. |
| `src/net/fetch_http.js` — `decode`, `HostPacer`, `CookieJar`, `robotsToken`, `fetchDocument` | mixed | `net_fetch.test.js` | **REIMPLEMENT** | `infrastructure/retrieval/http_adapter.py`, `domain/robots/decoding.py` | `decode` is the seed of the brief's decoding pipeline (BOM → Content-Type charset → UTF-8 strict → charset-normalizer fallback + EncodingReport). `HostPacer` becomes the single per-origin limiter (R-13). |
| `src/net/tls_store.js` | clear | `tls_store.test.js` (3) | **DROP (keep the tests)** | — | Node-specific `NODE_USE_SYSTEM_CA` defect; no Python equivalent. The fixtures survive as TLS tests. |
| `robots_checker_web/lib/{fetch,netguard}.js` | clear | `share.test.js` | **DROP** | — | Superseded by the agent's richer versions. |

## Browser adapters

| Component | Interface | Legacy tests | Decision | Target | Notes |
|---|---|---|---|---|---|
| `src/browser/outcome.js` | clear (pure) | `browser.test.js` (40) | **REIMPLEMENT** | `domain/retrieval/outcome.py` | "Any challenge sign stops automated access at once" is CF-31 and a hard brief requirement. |
| `src/browser/manager.js` | mixed | `browser.test.js`, `camoufox.test.js` (23), `recovery_flow.test.js` (15) | **REIMPLEMENT** | `infrastructure/retrieval/registry.py` | Availability/health, allow-list, concurrency cap, cleanup → the brief's adapter registry with `availability()`/`health()`. |
| `src/browser/edge_adapter.js` (`pinnedDocument`, interception, `subresourceGuard`) | mixed | `browser.test.js`, `robots_retrieval.test.js` | **REIMPLEMENT** | `infrastructure/retrieval/playwright_adapter.py` | Edge → Chromium. The interception-and-abort pattern, blank placeholder page and "not even `/favicon.ico`" guarantee are exactly what `tests/nocrawl/` must prove. |
| `src/browser/camoufox_adapter.js` + `py/camoufox_helper.py` | mixed | `camoufox.test.js` | **REIMPLEMENT, policy changed** | `infrastructure/retrieval/camoufox_adapter.py` | Camoufox is a Python library, so the Node→Python helper bridge disappears. `FORBIDDEN_OPTIONS` / `checkCamoufoxPolicy` carry over. **Per-launch fingerprint modes are dropped**: one fixed documented profile, no rotation. |
| `src/browser/{edge,interface}.js` | clear | `browser.test.js` | **DROP** | — | Edge discovery is Windows/Edge-specific; Playwright manages its own Chromium. |

## Application, API, dashboard, platform

| Component | Interface | Legacy tests | Decision | Target | Notes |
|---|---|---|---|---|---|
| `src/app.js`, `src/robots/routes.js` | entangled (Express) | `api.test.js` (40), `server.test.js` (4) | **REIMPLEMENT** | `interfaces/api/` | Route shapes and status codes are a useful contract sketch; FastAPI + Pydantic v2 + RFC 9457 problem+json replace the hand-rolled validation. |
| `src/validate.js`, `src/diagnose/observation.js` | clear | `diagnostics.test.js`, `camoufox.test.js` | **REIMPLEMENT** | Pydantic v2 models | Hand-written validators become schema. The rule that **cookie values never enter a diagnosis** (CF-40) must survive the translation. |
| `src/config.js`, `src/robots/config.js`, `src/env.js` | clear | `unit.test.js`, `diagnostics.test.js` | **REIMPLEMENT** | `config.py` (pydantic-settings) | Keep `configProblems`-style startup validation and especially `robotsConfigProblems`' refusal of a browser-like User-Agent — it already enforces the brief's honest-UA rule. Drop the `CRAWL_*` legacy aliases. |
| `src/store.js` (`JsonStore`) | clear | `api.test.js`, `unit.test.js` | **DROP** | — | Replaced by SQLAlchemy 2.x + Alembic (R-11). |
| `src/logger.js` (`redact`) | clear | `diagnostics.test.js` | **REIMPLEMENT** | `infrastructure/observability/logging.py` | structlog JSON + correlation ids; the redaction list carries over. |
| `public/dashboard.{html,css,js}`, `public/robots.js` (40 KB) | entangled | `dashboard_landing.test.js` | **REFERENCE** | `interfaces/dashboard/` | Information architecture and wording are a strong starting point for the brief's 15 per-origin tabs; the code is replaced by Jinja2 + HTMX with escaping and a CSP. |
| `robots_checker_web/public/app.js` (1,084 lines) | entangled | — | **DROP** | — | Older UI, superseded. |
| `robots_checker_web/lib/auth.js` | clear | `share.test.js` | **REFERENCE** | API-auth ADR | Informs the simple API-key / local-only choice the brief asks for. |
| `robots_checker_web/lib/{jobs,prepare,inbox}.js` | mixed | `pipeline.test.js`, `recheck.test.js` | **REFERENCE** | — | Folder automation is not in the brief's scope; worth remembering as a possible later feature. |
| `clients/{node,python}/master_agent_client.js|py` | clear | `client.test.js` (6) | **REFERENCE** | — | Shows the external API contract consumers rely on. |
| `src/net/fetch_http.js` `CookieJar` | clear | `net_fetch.test.js` | **DROP** | — | The new system keeps no cookies: no cookie replay, by policy. |

## Dropped outright — crawler and circumvention

Listed in full in AUDIT.md §9. Summary:

| Component | Reason |
|---|---|
| `robots_checker_web/lib/sitemap.js` | Downloads sitemap XML and tests every listed page |
| `robots_checker_web/lib/homepage.js` | Fetches the home page |
| `robots_checker_web/lib/access.js` | Opens the home page to probe for login walls / CAPTCHA |
| `robots_checker_web/lib/deadsite.js` | Fetches landing HTML for parked-domain detection |
| `robots_checker_web/lib/pipeline.js` | Orchestrates the above |
| `robots_checker_web/lib/probe.js` + `py/probe_helper.py` | Chrome impersonation retried **after an explicit refusal** — forbidden by the brief (AUDIT.md §9.2). Process protocol kept as engineering reference only. |
| `data/crawls/*.json` | Scraped page content; never enters the new tree |

`cloudflare-master-agent/test/mock_pages_site.js` is the one exception worth porting from this
group: it serves home, product and sitemap pages and becomes **bait** for `tests/nocrawl/`.

## Independent-test commitment

Per the brief, anything carried forward gets its own tests in the new tree — it does not inherit
credit from the legacy suite. Concretely:

- The 499 passing legacy tests (AUDIT.md §1) are the behavioural baseline, not coverage for the port.
- Each **REIMPLEMENT** row needs Python unit tests before its stage gate closes.
- Each of CF-01 … CF-46 needs at least one passing regression test before Stage 6 closes.
- Each of R-01 … R-13 needs a regression test written **before** the fix.
- Where a legacy fixture exists (AUDIT.md §11), the Python implementation is diffed against the
  stored legacy output on identical input, and disagreements are recorded rather than assumed to be
  the port's fault.
