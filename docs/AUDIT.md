# AUDIT — the legacy system

Stage 2 deliverable. A read-only audit of the two Node.js applications being replaced, written to
serve three purposes: a map of what exists, the **capability inventory that becomes the Stage 6
regression checklist**, and an explicit list of what must *not* be carried forward.

- **Date:** 2026-12-04
- **Audited trees:** `<workspace>\cloudflare-master-agent` (v4.0.0) and
  `<workspace>\robots_checker_web` (v1.0.0)
- **Method:** static reading plus one baseline test run. No legacy file was edited.

## 0. Read-only proof

| Check | Result |
|---|---|
| Fingerprint (size + SHA-256) of all 211 legacy files before Stage 2 | recorded |
| Fingerprint after the baseline test run | 211 → 213: **two `__pycache__/*.pyc` files added**, 0 files changed, 0 removed |
| Those two directories removed (they were created by my test command and did not exist before) | `cloudflare-master-agent/clients/python/__pycache__`, `cloudflare-master-agent/py/__pycache__` |
| Final fingerprint vs the pre-Stage-2 fingerprint | **211 files, 0 differing paths, 0 changed content** — byte-for-byte identical |

Tests were run with `STORAGE_PATH`, `ROBOTS_RESULTS_DIR` and `ENV_FILE` redirected into the scratch
directory so nothing could be written into `data/`. The legacy test helpers already use
`fs.mkdtempSync(os.tmpdir())` for their data directories.

## 1. Baseline test run — the behaviour the Python port must reproduce

Command (one run, this session):

```powershell
$env:NODE_USE_SYSTEM_CA=1; node --test --test-timeout=240000 "test/*.test.js"
```

| App | Tests | Suites | Pass | Fail | Skipped | Duration | Exit |
|---|---:|---:|---:|---:|---:|---:|---:|
| `cloudflare-master-agent` | 417 | 59 | **417** | 0 | 0 | 134.5 s | 0 |
| `robots_checker_web` | 82 | 3 | **82** | 0 | 0 | 3.7 s | 0 |
| **Total** | **499** | 62 | **499** | **0** | **0** | 138.2 s | 0 |

`NODE_USE_SYSTEM_CA=1` is set by this environment and breaks Let's Encrypt chains; the legacy
`src/net/tls_store.js` compensates. The new Python tree must not inherit this workaround — see §12.

Nothing was skipped, including the Camoufox and real-Edge browser tests. This is a genuine
all-green baseline, so any behavioural difference found later is a real regression and not
pre-existing breakage.

## 2. Size of the thing being replaced

| Area | Files | Lines |
|---|---:|---:|
| `cloudflare-master-agent/src` | 56 | 6,579 |
| `cloudflare-master-agent/test` | 25 | 4,657 |
| `cloudflare-master-agent/scripts` | 5 | 474 |
| `cloudflare-master-agent/public` (dashboard JS) | 2 | 734 |
| `cloudflare-master-agent/py/camoufox_helper.py` | 1 | 733 |
| `robots_checker_web/lib` | 24 | 2,521 |
| `robots_checker_web/test` | 15 | 1,194 |
| `robots_checker_web/public/app.js` | 1 | 1,084 |
| `robots_checker_web/py/probe_helper.py` | 1 | 179 |

Both apps are ES modules on Node ≥ 20 with only three runtime dependencies each (`express`,
`exceljs`, `yaml`; plus `multer` and optional `playwright-core`). Everything else is Node built-ins.
That is unusually lean and it means there is little hidden framework behaviour to reverse-engineer.

## 3. Module map — `cloudflare-master-agent` (v4.0.0)

Entry points: `src/server.js` (process), `src/app.js` (`createApp`, side-effect-free so tests can
mount it), `scripts/robots.js` (CLI), `clients/{node,python}` (API clients).

### 3.1 Composition and transport

| Module | Purpose | Exports | Covered by |
|---|---|---|---|
| `src/server.js` | Load `.env`, validate config, open store, listen, graceful shutdown | — | `server.test.js` |
| `src/app.js` | Express API, `createApp()` pure | `VERSION`, `createApp` | `api.test.js`, `server.test.js` |
| `src/config.js` | Env → config, v1 name fallbacks, clamping, `configProblems` | `loadConfig`, `configError`, `configProblems` | `unit.test.js`, `diagnostics.test.js` |
| `src/env.js` | Dependency-free `.env` loader; real env wins | `parseEnv`, `loadEnvFile` | `unit.test.js` |
| `src/logger.js` | JSON-per-line logger with redaction | `redact`, `createLogger` | `diagnostics.test.js` |
| `src/store.js` | JSON-file persistence, serialised queue, atomic temp+rename, event-id index | `JsonStore` | `api.test.js`, `unit.test.js` |
| `src/validate.js` | Request validation for challenge events and diagnostic requests | `validateEvent`, `safeUrl`, `validateDiagnosticRequest` | `diagnostics.test.js`, `camoufox.test.js` |

### 3.2 Network layer

| Module | Purpose | Exports | Covered by |
|---|---|---|---|
| `src/net/fetch_http.js` | Plain HTTP(S) fetcher shared by robots retrieval, Wayback and the pinned document fetch; cookie jar, per-host pacer, charset decode | `DEFAULT_USER_AGENT`, `robotsToken`, `CookieJar`, `HostPacer`, `decode`, `fetchDocument`, `fetchPage` | `net_fetch.test.js`, `browser_guard.test.js` |
| `src/net/netguard.js` | SSRF guard at DNS-lookup time, every redirect hop; sub-resource checker | `isPrivateAddress`, `BlockedTargetError`, `checkHostname`, `guardedLookup`, `subresourceChecker` | `browser_guard.test.js`, `net_fetch.test.js` |
| `src/net/tls_store.js` | Trust-store normalisation (verification never disabled), `NODE_USE_SYSTEM_CA` workaround, child TLS env | `systemCaInUse`, `normalizeTrustStore`, `childTlsEnv` | `tls_store.test.js` |

### 3.3 Browser adapters

| Module | Purpose | Exports | Covered by |
|---|---|---|---|
| `src/browser/manager.js` | Adapter selection, operator allow-list, availability fallback, concurrency, cleanup | `browserConfig`, `browserConfigProblems`, `BrowserAdapterManager` | `browser.test.js`, `camoufox.test.js`, `recovery_flow.test.js` |
| `src/browser/edge_adapter.js` | Playwright-core driving installed Edge; request interception, pinned main document, throwaway context | `watchErrors`, `pinnedDocument`, `EdgeAdapter` | `browser.test.js`, `robots_retrieval.test.js` |
| `src/browser/camoufox_adapter.js` | Camoufox via Python helper; fingerprint modes, forbidden options, host allow-list policy | `FINGERPRINT_MODES`, `LAB_KEYS`, `FORBIDDEN_OPTIONS`, `hostInList`, `checkCamoufoxPolicy`, `CamoufoxAdapter` | `camoufox.test.js` |
| `src/browser/outcome.js` | Shared stop rules: what a load means, challenge detection, when to STOP | `OUTCOMES`, `safeHeaders`, `hasChallengeHeader`, `challengeSignal`, `outcomeForStatus`, `isLoopbackHost`, `result` | `browser.test.js` |
| `src/browser/interface.js` | Common adapter interface / session wrapper | `INTERFACE_METHODS`, `BrowserSession` | `diagnostics.test.js` |
| `src/browser/edge.js` | Locate the installed Edge executable | `edgeCandidates`, `findEdge` | `browser.test.js` |

### 3.4 Diagnostics, generation 1 — `src/diagnostics/*` ("modules 1–13")

| Module | Legacy module # | Exports |
|---|---|---|
| `orchestrator.js` | 1 (orchestrator) | `DIAGNOSTIC_VERSION`, `hostListed`, `runDiagnostics` |
| `ip.js` | 1 (IP intelligence) | `ipBasics`, `ipConfig`, `normalizeProvider`, `IpIntelligence` |
| `headers.js` | 2 | `analyzeHeaders` |
| `browser.js` | 3 + 5 | `startProbeSite`, `JS_CATEGORIES`, `analyzeJavaScript`, `runBrowserDiagnostics`, `analyzeVisit` |
| `network.js` | 4 | `classifyNetworkError`, `analyzeReportedNetworkError`, `certificateFindings`, `diagnoseNetwork` |
| `behaviour.js` | 6 | `BEHAVIOUR_LIMITS`, `analyzeBehaviour` |
| `challenge.js` | 7 | `CLASSES`, `gatePage`, `classifyAccess` |
| `ratelimit.js` | 8 | `DEFAULT_RETRY`, `computeBackoff`, `nextDelayMs`, `analyzeRateLimit`, `DomainScheduler` |
| `rootcause.js` | 9 | `CAUSES`, `MIN_CONFIDENCE`, `analyzeRootCause` |
| `planner.js` | 11 | `ACTIONS`, `planRecoveryV2` |
| `findings.js` | common | `SEVERITY`, `CONFIDENCE`, `BASIS`, `finding`, `lowerHeaders` |
| `../reports.js` | 13 | `diagnosticReport`, `jobReport`, `summaryStats` |

All covered by `diagnostics.test.js` (651 lines, 66 tests) plus `agent.test.js`, `unit.test.js`.

### 3.5 Diagnostics, generation 2 — `src/diagnose/*` (nine categories, the current path)

`src/diagnose/index.js` runs all nine over one **observation** and is pure: it reads only what was
observed and makes no request. `diagnoseWithProbes` adds an active DNS/TCP/TLS probe.

| # | Category | Module | Export |
|---|---|---|---|
| 1 | IP / network | `ip_network.js` | `diagnoseIpNetwork` |
| 2 | HTTP request | `http_request.js` | `diagnoseHttpRequest` |
| 3 | TLS | `tls.js` | `diagnoseTls` |
| 4 | Browser | `browser.js` | `diagnoseBrowser` |
| 5 | JavaScript | `javascript.js` | `jsSignals`, `diagnoseJavaScript` |
| 6 | Behaviour / request management | `behaviour.js` | `diagnoseBehaviour` |
| 7 | Bot detection | `bot_detection.js` | `diagnoseBotDetection` |
| 8 | WAF / access restriction | `waf_access.js` | `diagnoseWafAccess` |
| 9 | Challenge | `challenge.js` | `diagnoseChallenge` |
| — | shared result shape | `common.js` | `STATUS`, `STATUS_RANK`, `CATEGORY`, `collector`, `notChecked`, `cookieNames`, `visibleText`, `hostOf` |
| — | shared classifier | `access_classes.js` | `classifyObservation` |
| — | input validation | `observation.js` | `validateObservation` |

Covered by `diagnose.test.js` (26 tests) and `agent_diagnosis.test.js` (16 tests).

### 3.6 Robots.txt intelligence — `src/robots/*`

| Module | Purpose | Key exports |
|---|---|---|
| `parser.js` | RFC 9309 parse / group selection / path matching. Declared a **parity port** of `robots_checker_web/lib/robots.js` | `parse`, `agentMatches`, `rulesFor`, `normalisePath`, `checkPath`, `aiBotsBlocked` |
| `analyze.js` | The explanation engine: line-by-line analysis, extensions registry, misspelling detection, per-bot verdicts, warnings, summary | `MAX_ROBOTS_BYTES`, `COMMON_BOTS`, `pctNormalize`, `matchPath`, `explainPath`, `matchingOf`, `explainRule`, `metadataOf`, `analyzeRobotsText` |
| `fetch.js` | Retrieval: robots-only guard, redirect policy, Edge escalation rules, answer classification, protection indicators | `POLICY`, `siteOf`, `robotsOnly`, `edgeEligibility`, `protectionIndicators`, `failureKind`, `classifyRobotsAnswer`, `fetchRobots`, `analyzeSites` |
| `diagnosis.js` | Runs the nine-category agent on a failed retrieval | `PROBE_KINDS`, `diagnoseRetrieval` |
| `archive.js` | Optional Wayback CDX + raw replay for the exact robots.txt URL | `ARCHIVE_LABEL`, `snapshotDate`, `archiveHosts`, `archivedRobots` |
| `inputs.js` | Single URL / text / TXT / CSV / XLSX / YAML / JSON input parsing | `SUPPORTED`, `MAX_INPUT_BYTES`, `looksLikeUrl`, `toUrl`, `splitText`, `parseCsv`, `urlColumns`, `loadInput` |
| `export.js` | XLSX / CSV / JSON / TXT reports | `robotsCsv`, `robotsExcel`, `robotsJson`, `robotsTextReport`, `OVERVIEW_COLUMNS` |
| `jobs.js` | Background jobs, bounded concurrency, progress, cancellation, results to disk | `RobotsJobs` |
| `routes.js` | `/api/v1/robots*` routes, dashboard routes, input route | `validateRobotsRequest`, `registerRobotsRoutes`, … |
| `config.js` | `ROBOTS_*` settings with `CRAWL_*` fallbacks; rejects browser-like user agents | `robotsConfig`, `robotsConfigProblems` |
| `index.js` | Service composition | `ROBOTS_VERSION`, `createRobots` |

Covered by `robots_analysis.test.js` (23), `robots_retrieval.test.js` (19), `robots_intelligence.test.js`
(21), `robots_inputs.test.js` (9), `robots_parity.test.js` (2), `dashboard_landing.test.js` (4).

### 3.7 First-generation core, still wired in

| Module | Purpose | Exports |
|---|---|---|
| `detector.js` | Deterministic classification of a *reported* access outcome; known-defect catalogue | `CATEGORIES`, `KNOWN_DEFECTS`, `normalizeHeaders`, `hasChallengeHeader`, `analyzeChallenge`, `parseRetryAfter` |
| `policy.js` | Allowed recovery methods, retry policy, `planRecovery` | `ALLOWED_METHODS`, `RETRY_POLICY`, `checkRequestedMethods`, `backoffSeconds`, `planRecovery` |
| `patches.js` | Configuration-patch proposals and their validation | `TEMPLATES`, `proposePatch`, `validatePatchProposal` |
| `orchestrator.js` | Event → job lifecycle, human task, redaction | `jobStatus`, `humanTask`, `processEvent`, `runBrowserAttempt`, `redactEvent` |

## 4. Module map — `robots_checker_web` (v1.0.0)

Entry points: `server.js` (web + share mode), `cli.js`, `lib/inbox.js` (folder automation).

| Module | Purpose | Status for the rebuild |
|---|---|---|
| `lib/robots.js` | The original RFC 9309 parser (`cma/src/robots/parser.js` is its parity copy) | reference |
| `lib/classify.js` | Evidence → status letter A/B/C/H + plain-English reasons | reference (see §6.6) |
| `lib/summary.js` | Maps Allow/Disallow paths onto site features (search, cart, login…) | reference |
| `lib/inputs.js` | Input normalisation and table reading | reference |
| `lib/report.js` | Table rows, XLSX/CSV | reference |
| `lib/fetch.js`, `lib/netguard.js` | Polite HTTP, SSRF guard | reference (superseded by the agent's richer versions) |
| `lib/config.js` | `DEFAULT_USER_AGENT`, `PROVIDER_PATHS`, `AI_BOTS`, settings | reference — bot list source |
| `lib/jobs.js`, `lib/prepare.js`, `lib/inbox.js` | Job queue, input preparation, folder automation | reference |
| `lib/auth.js` | Share-mode users, password hashing, session cookies | reference for the API-auth ADR |
| `lib/sites.js`, `lib/location.js` | Host helpers, connection country | reference |
| `lib/cloudflare/detect.js`, `integration.js`, `master_client.js` | Challenge evidence, optional bridge to the agent | reference |
| `lib/access.js` | **Opens the home page** to look for login walls / CAPTCHA | **DROP — crawler** |
| `lib/homepage.js` | **Home-page analysis** | **DROP — crawler** |
| `lib/deadsite.js` | Parked / default / "unknown domain" **landing-page** detection | **DROP — crawler** |
| `lib/sitemap.js` | **Downloads sitemap XML** and tests every listed page | **DROP — crawler** |
| `lib/probe.js` | curl_cffi **Chrome-impersonating** retry of robots.txt | **DROP as-is** — see §9.2 |
| `lib/pipeline.js` | Orchestrates all of the above per site | partial — robots path only |

## 5. Cloudflare Master Agent capability inventory — the Stage 6 regression checklist

Every row must have at least one passing Python regression test before Stage 6 closes. Nothing here
may be silently dropped. "Diagnoses, never bypasses" holds throughout: each row reports evidence and
classification only.

### 5.1 Provider and protection detection

| ID | Capability | Legacy location | The regression test must assert |
|---|---|---|---|
| CF-01 | Challenge confirmation is **header-only**: `cf-mitigated: challenge` is the sole confirming signal | `diagnostics/challenge.js` `classifyAccess`; `detector.js` `hasChallengeHeader` | `server: cloudflare` + 403 + challenge-looking HTML yields at most an *indicator*, never `confirmed` |
| CF-02 | Challenge classification taxonomy | `diagnostics/challenge.js` `CLASSES`, `gatePage` | managed challenge, JS challenge, Turnstile, interactive CAPTCHA, block page, rate-limit page each classified from its fixture |
| CF-03 | Cloudflare error-code pages (1020 block, 1009 geo) recognised | `diagnose/waf_access.js` | code extracted and reported with its meaning |
| CF-04 | Provider identification from response headers | `diagnostics/headers.js` `analyzeHeaders`; `diagnose/bot_detection.js` | `cf-ray`, `cf-cache-status`, `server: cloudflare`, Akamai `x-akamai-*`/`akamai-grn`, PerimeterX/HUMAN, DataDome, Imperva, Sucuri, Fastly |
| CF-05 | Bot-management product detection from cookie **names** and script URLs, never values | `diagnose/bot_detection.js`; `diagnose/common.js` `cookieNames` | `__cf_bm` detected by name; no cookie value appears in any finding |
| CF-06 | Protection indicators attached to each robots retrieval attempt | `robots/fetch.js` `protectionIndicators` | a retrieval against a challenge fixture records the provider indicators |
| CF-07 | `server: cloudflare` alone is reported as "served via Cloudflare", never as a challenge | `diagnostics/headers.js` | wording and classification asserted |

### 5.2 Network, DNS and TLS diagnostics

| ID | Capability | Legacy location | The regression test must assert |
|---|---|---|---|
| CF-08 | Active probe: DNS → TCP → TLS handshake with ALPN, certificate **summary** only | `diagnostics/network.js` `diagnoseNetwork` | names/issuer/dates returned; no raw certificate |
| CF-09 | Network error classification | `diagnostics/network.js` `classifyNetworkError` | ECONNREFUSED, ETIMEDOUT, ECONNRESET, EPROTO, DNS NXDOMAIN/SERVFAIL each mapped to a stable code |
| CF-10 | Classification of a network error **reported by a caller** (no request made) | `diagnostics/network.js` `analyzeReportedNetworkError` | same codes from a described error |
| CF-11 | Certificate findings: validity window, hostname mismatch, issuer | `diagnostics/network.js` `certificateFindings` | each condition produces its finding from a fixture |
| CF-12 | TLS category reporting with no impersonation and verification never disabled | `diagnose/tls.js` | handshake/protocol/ALPN reported; a test asserts no "disable verification" path exists |
| CF-13 | Trust-store normalisation for the `NODE_USE_SYSTEM_CA` class of problem | `net/tls_store.js` | Python equivalent documented; see §12 |
| CF-14 | SSRF guard at DNS-lookup time on every hop | `net/netguard.js` `guardedLookup`, `checkHostname` | private, loopback, link-local, CGNAT, multicast, reserved, IPv6 ULA, metadata IPs all refused; refusal survives redirect (DNS rebinding) |
| CF-15 | Sub-resource guard | `net/netguard.js` `subresourceChecker` | non-target sub-resources refused |

### 5.3 HTTP, headers and behaviour

| ID | Capability | Legacy location | The regression test must assert |
|---|---|---|---|
| CF-16 | Request/response header analysis into findings; cookie and auth values never copied | `diagnostics/headers.js` | presence and count only |
| CF-17 | HTTP category: status, timing, size, content type, redirect chain | `diagnose/http_request.js` | full chain with per-hop detail |
| CF-18 | `Retry-After` parsing, both seconds and HTTP-date forms | `detector.js` `parseRetryAfter` | both forms, and a malformed value |
| CF-19 | Rate-limit analysis incl. `RateLimit-*` headers | `diagnostics/ratelimit.js` `analyzeRateLimit` | 429 + headers classified |
| CF-20 | Bounded backoff with jitter; never unbounded, never faster while restricted | `diagnostics/ratelimit.js` `computeBackoff`, `nextDelayMs`, `DEFAULT_RETRY` | monotonic growth, cap honoured, `Retry-After` wins |
| CF-21 | Per-domain polite scheduler with concurrency, jitter, cancellation, stop conditions | `diagnostics/ratelimit.js` `DomainScheduler` | concurrency cap and cancellation observed |
| CF-22 | The crawler's **own** behaviour analysed and flagged (rate, bursts, concurrency, repeats, retries) | `diagnostics/behaviour.js` `analyzeBehaviour`, `BEHAVIOUR_LIMITS`; `diagnose/behaviour.js` | advice only ever makes the client slower and more polite |

### 5.4 Browser and JavaScript diagnostics

| ID | Capability | Legacy location | The regression test must assert |
|---|---|---|---|
| CF-23 | Browser diagnostics run **only against a controlled local probe site** on 127.0.0.1 | `diagnostics/browser.js` `startProbeSite`, `runBrowserDiagnostics` | no external host contacted |
| CF-24 | JavaScript capability categories | `diagnostics/browser.js` `JS_CATEGORIES`, `analyzeJavaScript` | each category from its probe page |
| CF-25 | Does the page *require* JS, did JS run, did it throw | `diagnose/javascript.js` `jsSignals`, `diagnoseJavaScript` | JS-only page distinguished from a challenge |
| CF-26 | `navigator.webdriver` is **read, never altered** | `diagnose/browser.js` | a test asserts no override is injected |
| CF-27 | Browser launch / load / crash / timeout / redirect reporting with adapter name and version | `diagnose/browser.js`; `browser/outcome.js` | each outcome classified |
| CF-28 | Adapter availability fallback and operator allow-list | `browser/manager.js` `browserConfigProblems`, `BrowserAdapterManager` | unavailable adapter falls back; host not on the list is refused |
| CF-29 | Camoufox policy gates: forbidden options rejected, host allow-list required | `browser/camoufox_adapter.js` `FORBIDDEN_OPTIONS`, `checkCamoufoxPolicy`, `hostInList` | each forbidden option rejected |
| CF-30 | Throwaway browser context per visit, no cookies kept, no stealth plugins | `browser/edge_adapter.js` | asserted by inspection test + request log |
| CF-31 | Any challenge sign **stops** automated access at once; adapters never click, type or wait it out | `browser/outcome.js` `challengeSignal`, `OUTCOMES` | escalation after a challenge is impossible |

### 5.5 Correlation, root cause and recovery

| ID | Capability | Legacy location | The regression test must assert |
|---|---|---|---|
| CF-32 | Orchestration of every module for one failure, then correlation | `diagnostics/orchestrator.js` `runDiagnostics`, `DIAGNOSTIC_VERSION` | ordered pipeline, version recorded |
| CF-33 | Root-cause scoring with supporting **and contradicting** evidence; `UNKNOWN` when nothing wins | `diagnostics/rootcause.js` `CAUSES`, `MIN_CONFIDENCE`, `analyzeRootCause` | ties yield UNKNOWN; alternatives listed |
| CF-34 | Common finding shape (severity, confidence, basis) so modules can be correlated | `diagnostics/findings.js` | schema enforced at the boundary |
| CF-35 | Authorized recovery planning only | `diagnostics/planner.js` `planRecoveryV2`, `ACTIONS`; `policy.js` | **never** proposes CAPTCHA solving, access-control circumvention, bot-management evasion, proxy/IP rotation or fingerprint spoofing |
| CF-36 | Allowed-method checking against the caller's authorization reference | `policy.js` `checkRequestedMethods`, `ALLOWED_METHODS` | unauthorized method refused |
| CF-37 | Human-verification handoff as a task, not an automated action | `orchestrator.js` `humanTask` | task produced, nothing automated |
| CF-38 | Configuration-patch proposals, validated | `patches.js` `TEMPLATES`, `proposePatch`, `validatePatchProposal` | invalid proposal refused |
| CF-39 | Nine-category diagnosis is **pure** — reads only the observation, makes no request | `diagnose/index.js` `diagnose` | a network-less test proves no I/O |
| CF-40 | Observation validation; cookie values never enter a diagnosis | `diagnose/observation.js` `validateObservation` | a `cookie` value in the input is rejected or stripped |
| CF-41 | Per-failure human-readable explanation **and** machine-readable code | `diagnose/common.js` `collector`; `reports.js` | both present for every failure class |
| CF-42 | Known-defect catalogue for reported outcomes | `detector.js` `KNOWN_DEFECTS`, `analyzeChallenge` | each defect recognised |
| CF-43 | Reporting engine: per-job report and cross-record summary statistics, built on demand | `reports.js` `diagnosticReport`, `jobReport`, `summaryStats` | deleting the record removes its report |
| CF-44 | IP intelligence with pluggable provider (`none` / `mock` / `http`) and honest "don't know" | `diagnostics/ip.js` `IpIntelligence`, `ipConfig`, `normalizeProvider` | `none` yields an explicit unknown |
| CF-45 | Diagnosis of a failed robots.txt retrieval, with an active probe only after a network failure | `robots/diagnosis.js` `diagnoseRetrieval`, `PROBE_KINDS` | no probe after an HTTP answer |
| CF-46 | robots.txt never claimed to reveal bot-management internals | `robots/analyze.js` summary `limits`/`note` | the disclaimer text is present in output |

**New in the rebuild, not in the legacy inventory (brief §7.4):** provider IP-range lists with
versioned refresh and caching, and detection of the **Cloudflare-managed prepended robots.txt
block** with the analysis split into managed vs origin-authored sections. Neither exists in the
legacy code — confirmed by searching `src/` for range lists and managed-block markers.

## 6. Robots.txt semantics the port must preserve

### 6.1 Parsing (`src/robots/parser.js`)

- Lines split on `\r\n | \r | \n`. Everything after `#` is stripped. A line without `:` is skipped.
- Keys lower-cased; `user-agent` and `useragent` both accepted.
- Consecutive `User-agent` lines share one group (`readingAgents` latch). Any other directive closes
  the agent list, so a later `User-agent` starts a new group.
- Recognised: `user-agent`, `allow`, `disallow`, `crawl-delay`, `sitemap`, `content-signal`.
  `Sitemap` is file-scoped, not group-scoped.
- Group selection (`rulesFor`): groups naming the token (`source: 'named'`, all such groups merged) →
  else `*` groups (`'star'`) → else `'none'`, where nothing is disallowed.
- Agent matching (`agentMatches`): the value is split on `/` so `Googlebot/2.1` matches token
  `googlebot`; comparison is exact and case-insensitive; `*` never matches as a name.
- Matching (`checkPath`): longest matching rule wins; **on a tie Allow wins**; no match = allowed.
  `*` → any characters, trailing `$` → end anchor, paths compared case-sensitively.
- `normalisePath` prepends `/` when missing.

### 6.2 Percent-encoding (`analyze.js` `pctNormalize`, `matchPath`)

RFC 9309 §2.2.2 normalisation — percent-encoded unreserved characters decoded, hex upper-cased,
non-ASCII and control/space octets percent-encoded as UTF-8 — is applied **in the analysis only**.
The enforcement parser deliberately compares paths as written, to stay byte-identical to
`robots_checker_web`. This split is documented as a known limit in the legacy validation report and
**must be unified in the Python port**: one normalisation, used everywhere.

### 6.3 Extension directive registry (`analyze.js` `EXTENSIONS`)

`Sitemap`, `Crawl-delay`, `Request-rate`, `Visit-time`, `Host`, `Clean-param`, `Content-Signal`,
`Noindex`, `Nofollow`, `Noarchive`, `Cache-delay`, `Content-Usage` — each with a category and a
support note (who honours it). `standingOf` classifies every key as `record` / `extension` /
`unsupported` / `unknown`. This table is directly portable to the brief's declarative extension
registry; `Content-Usage` is already described as an IETF AIPREF draft.

### 6.4 Misspelling detection (`analyze.js` `MISSPELLINGS`)

A fixed map of 25 typos (`disalow`, `dissallow`, `diasllow`, `user agent`, `crawldelay`, `sitemaps`…)
→ the intended directive, reported as a warning and **never auto-corrected**. The brief asks for
edit-distance suggestions; the legacy map becomes the test corpus for that.

### 6.5 Warning / anomaly catalogue (the `issue()` calls)

Line is not `name: value` · `User-agent` with no value · `User-agent` value that is not a plain bot
name · rule before any `User-agent` · path not starting with `/` · misspelled directive · `Sitemap`
value not an absolute http(s) URL · `Crawl-delay` before any group · `Crawl-delay` not numeric ·
invalid UTF-8 bytes · file larger than 500 KiB · same path both allowed and disallowed in one group ·
more than one `Host` · empty `Disallow:` counted separately.

### 6.6 Per-bot verdicts

`COMMON_BOTS` holds 25 entries with operator/purpose text and is always reported, named in the file
or not. Each bot gets: `source` (`named`/`star`/`none`), the human explanation `how`, access label,
`rootAllowed`, group lines, `multipleGroups`, allow/disallow lists with line numbers, crawl-delay,
content signals, override/conflict list, and `engineRuleCount`. `aiBotsBlocked` reports AI crawlers
whose own group disallows the whole site. `robots_checker_web/lib/classify.js` adds the A/B/C/H
status-letter model and `lib/summary.js` maps paths onto site features — both useful, neither
required by the brief.

### 6.7 Retrieval policy (`src/robots/fetch.js`)

- `robotsOnly(url)` — the legacy `RetrievalPolicy`: http(s) only, no embedded credentials,
  `pathname` must be exactly `/robots.txt`, **and no query string**. Applied to every redirect hop.
- Redirects followed up to 5 (RFC 9309 §2.3.1.2); a redirect to a home page is not followed.
- Browser escalation is allowed **once**, and only after a network-level failure where the server
  gave no answer at all. `EDGE_ELIGIBLE` lists exactly those error codes
  (`ETIMEDOUT`, `ECONNRESET`, `EPROTO`, `ERR_SSL_*`, `UNABLE_TO_VERIFY_LEAF_SIGNATURE`, …) and
  deliberately **excludes** DNS failures, private addresses, redirect limits and cancellations.
- Never escalated after any HTTP answer: 401/403/429/451, a challenge or any other status is final.
- The Edge path requests `/robots.txt` directly with `subresourceGuard: () => false` and a blank
  placeholder page, so nothing else loads, "not even `/favicon.ico`".
- Body capped at `MAX_ROBOTS_BYTES` = 500 KiB. Camoufox is not part of robots retrieval at all.
- Three-valued policy outcome: `RULES` / `NO_RULES` / `UNKNOWN`. An unreadable robots.txt is
  **`UNKNOWN`, never permission to crawl**. States seen in the stored data: `READ`, `REFUSED`,
  `CHALLENGE`, `UNREACHABLE`.

This maps onto the brief's richer taxonomy: legacy `policy` ≈ `EffectivePolicyStatus`, legacy
`state` ≈ `RetrievalStatus`. The brief additionally requires `full_allow` for 4xx-other-than-429 and
`full_disallow` for 5xx, which the legacy code collapses into `UNKNOWN` — a deliberate difference to
record, not a regression.

### 6.8 Archive (`src/robots/archive.js`)

Wayback CDX + raw (`id_`) replay of the exact robots.txt URL. Opt-in, off by default, used **only**
when the live retrieval produced `UNKNOWN`, and it never changes the live result.

## 7. Input formats (`src/robots/inputs.js`, `robots_checker_web/lib/inputs.js`)

Single URL; pasted text split on newlines, commas and spaces; `.txt`; `.csv` (own parser, with
URL-column detection via `urlColumns` / `websiteColumns`); `.xlsx`; `.yaml`; `.json`. Scheme added
when missing, host lower-cased, duplicates removed by origin, `MAX_INPUT_BYTES` and
`MAX_SITES_PER_JOB` enforced, invalid rows reported rather than aborting the batch. The legacy code
already keeps whole URLs as given and reduces to the origin only at retrieval time.

## 8. Known bugs and risks found → Python regression tests

| ID | Finding | Evidence | Test the port needs |
|---|---|---|---|
| R-01 | **ReDoS risk in the matcher.** `parser.js` `pattern()` compiles each rule into a regex with `.*` per `*`. A pathological rule (`/*a*b*c*…`) can backtrack catastrophically. | `src/robots/parser.js` | The Python matcher must be linear-time with no backtracking; a property/fuzz test with adversarial patterns must stay inside a time bound. |
| R-02 | **Global mutable state.** `patternCache` is a module-level `Map` cleared at 20,000 entries. | same file | Forbidden by the brief outside the composition root; the port's matcher must be stateless or own an injected cache. |
| R-03 | **Lossy parse.** Lines without `:` are dropped, comments discarded, unknown directives discarded, empty `Disallow:` not kept as a directive (`if (current && value)`). | `parser.js` | The port's parser is lossless: every line becomes a `RobotsDirective` with number, raw text, inline comment and classification. |
| R-04 | **Only the first `Crawl-delay` per group is kept**, and it is stored as an unvalidated string. | `parser.js` | Record every occurrence, validate numeric/fractional, warn on duplicates. |
| R-05 | **Two normalisation regimes.** Percent-encoding is applied in `analyze.js` but not in `parser.js` `checkPath`, by design, for parity. | legacy validation report §8 | One normalisation everywhere; a differential test proves analysis and matching agree. |
| R-06 | `matchPath` re-finds the deciding rule by value, so two rules that normalise identically report the first. | `analyze.js` `matchPath` | Carry the rule's identity (line number), not its text. |
| R-07 | **No crawler-specific fallbacks modelled** (e.g. Google's specialised crawlers falling back to the `Googlebot` group) — described in prose only. | legacy validation report §8 | The brief's parser profiles (`rfc9309`, `google`, `bing`, `yandex`, `legacy_1994`) must implement and test this. |
| R-08 | **Root-cause weights are hand-tuned on mock scenarios**; unreliable below confidence 0.6. | legacy test report §8 | Port the weights, keep `alternatives` and `contradictingEvidence`, and assert UNKNOWN below the threshold. |
| R-09 | **TLS diagnostics verified against a self-signed certificate only.** | legacy test report §8 | Broaden the TLS fixture matrix (expired, wrong host, chain gap). |
| R-10 | **Camoufox never run against a real site**; always presents a generated identity; canvas pixels vary per visit even in `stable` mode; launches only from a relocated build; much slower than Edge. | legacy test report §8 | Honest reporting in LIMITATIONS.md; the adapter benchmark must not assume browsers are better. |
| R-11 | **JSON store is single-instance**, no DB/queue. | legacy test report §8 ("Production gap") | Resolved by the brief's SQLAlchemy + Alembic + DB-backed job queue. |
| R-12 | A live e2e run left records in `cloudflare-master-agent/data/`. | legacy test report §8 | The port must never write run output into the source tree; `data/` is gitignored in the new tree. |
| R-13 | `DomainScheduler` exists as a library but `robots_checker_web` still uses its own request logic — two rate-limiters. | legacy test report §8 | One per-origin limiter in the port, used by every adapter. |

## 9. Crawler-only components — DO NOT PORT

### 9.1 Confirmed crawler code

| Component | What it does |
|---|---|
| `robots_checker_web/lib/sitemap.js` | Downloads sitemap XML (`readSitemap`), enumerates every listed page, tests them (`checkAllPages`), writes `pagesCsv` |
| `robots_checker_web/lib/homepage.js` | Fetches and analyses the home page |
| `robots_checker_web/lib/access.js` | Opens the home page once to look for login walls, CAPTCHA, firewalls (`mayOpenHome`, `checkAccess`) |
| `robots_checker_web/lib/deadsite.js` | Fetches landing HTML to detect parked / default / "unknown domain" pages |
| `robots_checker_web/lib/pipeline.js` | The per-site orchestrator that calls all of the above |
| `robots_checker_web/test/{sitemap,access,probe,deadsite}.test.js` | Their tests |
| `cloudflare-master-agent/data/crawls/*.json` | 7 stored V3 crawl results (page content) — fixture source for **bait pages only**, never for crawling logic |
| `cloudflare-master-agent/test/mock_pages_site.js` | Mock site serving home/product/sitemap pages — **port this as no-crawl bait**, not as crawler support |
| `dist/cloudflare-master-agent-v3-with-crawler-BACKUP.zip` | The removed V3 crawler. Reference only; never extracted into the new tree |

The current `cloudflare-master-agent/src` tree contains **no crawler**: the V3 engine was removed in
v4.0.0. I verified by searching `src/` for page fetching — the only outbound requests are
`robots/fetch.js` (robots.txt, via `robotsOnly`), `robots/archive.js` (Wayback for the robots.txt
URL), `diagnostics/browser.js` (127.0.0.1 probe pages) and `net/fetch_http.js` as their transport.
The remaining `crawl`/`sitemap` string matches in `src/` are the `Crawl-delay` directive, the word
"crawler" in prose, and `Sitemap:` **declaration parsing** — which extracts and never fetches.

### 9.2 Scope conflict: the curl_cffi Chrome-impersonating probe

`robots_checker_web/lib/probe.js` + `py/probe_helper.py` retry robots.txt "as Chrome (curl_cffi:
Chrome's TLS fingerprint, headers and user agent)" after a 403 or network error, and report
`passes_as_browser`. It is off by default, labelled diagnostic, never changes the verdict, and opens
no other page — but it is **impersonation used after an explicit refusal**, which the new brief
forbids outright (§4: no circumvention; single fixed documented profile; honest identifying UA; stop
on `access_denied`).

**Decision: do not port this behaviour.** The new curl_cffi adapter exists, but it runs one fixed
documented profile with an identifying User-Agent, is never used to retry an explicit refusal, and
the orchestrator stops on `challenge_detected` / `access_denied` / `rate_limited`. The legacy
helper's process protocol (line-delimited JSON over stdin/stdout, timeouts, clean shutdown) is still
worth reading as engineering reference. `lib/config.js` `tokenFromUserAgent` and the agent's
`robotsConfigProblems` check — which **rejects a browser-like `ROBOTS_USER_AGENT`** — are directly
aligned with the brief and should be carried forward.

### 9.3 Precedent worth reusing: the legacy no-crawl test

The legacy suite already proves robots-only behaviour by **request logging**:
`test/dashboard_landing.test.js` asserts that analysing a site sends exactly one request, to
`/robots.txt`, with zero crawl-engine calls; `test/robots_intelligence.test.js` runs a whole job over
HTTP, Edge and the archive against mock sites that *also* serve `/`, product pages and a sitemap, and
asserts only `/robots.txt` was requested. This is the model for `tests/nocrawl/`.

## 10. Reuse candidates

Decisions are recorded in [REUSED_COMPONENTS.md](REUSED_COMPONENTS.md). Because the new tree is
Python and the legacy is JavaScript, **no module is reused as code**; the realistic options are
*reimplement from a read specification* or *drop*. The table there records interface quality and test
status per component so the reimplementation has a known starting point.

## 11. Reference datasets and fixtures

| Asset | Content | Use |
|---|---|---|
| `data/robots/robots_*.json` (4 files, 28 MB) | 4 completed runs over the **same 12 real origins** (bestbuy, dell, hp, lenovo, newegg, officedepot, staples, target, walmart, homedepot, terryhoproducts, janetandjanet). 8 `RULES`/`READ`, 4 `UNKNOWN` (2 `REFUSED`, 1 `CHALLENGE`, 1 `UNREACHABLE`). Each site carries the legacy engine's **full analysis**: `lines`, `groups`, `rules`, `bots`, `directives`, `sitemaps`, `comments`, `issues`, `metadata`, `policy`, `counts`. | **Differential-test corpus.** The raw robots.txt is reconstructable line-for-line from `analysis.lines` (445, 1256, 751, 122, 116, 51, 123 and 6 lines). Run the Python engine on the reconstructed text and diff against the stored analysis. The `text` field itself is a 20-character placeholder for READ sites and is *not* the file. |
| One run's summary | `protection: {Akamai Bot Manager 6, Cloudflare (CDN/WAF) 2, Cloudflare Bot Management 1, HUMAN (PerimeterX) 1}`, `rootCauses: {Unknown 2, Cloudflare challenge 1, Network connectivity 1}`, plus `groups 35, allow 743, disallow 1296, sitemaps 149` | Expected aggregate values for the provider-detection and root-cause regression tests |
| `data/diagnostics.json` | 21 diagnostic records: `classification`, `findings`, `modules`, `root_cause`, `recovery`, `version`, `duration_ms` | Fixtures for CF-32 … CF-35 and CF-43 |
| `data/audit.json`, `events.json`, `jobs.json`, `domains.json` | Runtime history | Job-lifecycle and API-contract fixtures |
| `data/adapter-comparison-*.json`, `camoufox-fingerprint-lab-*.json`, `camoufox-fingerprint.json` | Prior adapter comparison and fingerprint lab output | Prior art for the Stage 10 adapter benchmark — **labelled legacy, not re-reported as new results** |
| `test/mock_site.js`, `mock_site_v2.js`, `mock_pages_site.js`, `fixtures/mock_cloudflare_site.js` | Mock servers incl. challenge pages and bait pages | Model for the Python fixture server |
| `test/fixtures/selfsigned-test.{crt,key}` | Self-signed TLS test fixture | TLS diagnostics tests |
| `docs/ROBOTS_INTELLIGENCE_VALIDATION_REPORT.md`, `CLOUDFLARE_MASTER_AGENT_TEST_REPORT.md` | Prior validation evidence and known limits | Source of R-07 … R-13; prior art for Stage 10 reports |
| `evidence/*.png`, `evidence/v4/*.png` | 8 dashboard screenshots | Reference for the dashboard rebuild; the brief requires **new** Playwright-captured screenshots |

No scraped page content from `data/crawls/` enters the new tree.

## 12. Things the port must deliberately *not* inherit

1. **`NODE_USE_SYSTEM_CA` workaround** (`net/tls_store.js`) — a Node-specific defect of this
   environment. Python's TLS stack does not have it. Keep the *test* (a self-signed and a
   Let's-Encrypt-chain fixture must both behave correctly); drop the workaround.
2. **Chrome impersonation after a refusal** (§9.2).
3. **Dual normalisation regimes** (R-05) — unify.
4. **The parity constraint** that froze `parser.js` to match `robots_checker_web`. Both legacy
   copies are inputs to one Python implementation; the parity test becomes a one-off migration
   check, not a permanent shackle.
5. **JSON file store and two separate rate limiters** (R-11, R-13).
6. **The A/B/C/H status letter** (`robots_checker_web/lib/classify.js`) — superseded by the brief's
   multi-axis taxonomy. Keep the plain-English reason strings as wording reference.

## 13. Gate 2 status

| Exit criterion | Status |
|---|---|
| `AUDIT.md` complete | ✅ this document |
| Capability inventory has at least one entry per agent feature found in code | ✅ **46 entries (CF-01 … CF-46)** covering all 12 first-generation diagnostics modules, all 9 second-generation categories, the network/TLS/SSRF layer, the three browser adapters, correlation/root-cause/recovery, and reporting |
| Module map with purpose, entry points, dependencies, test coverage | ✅ §3, §4 |
| Business logic, input formats, edge cases, known bugs → regression tests | ✅ §6, §7, §8 (R-01 … R-13) |
| Crawler-only components listed explicitly | ✅ §9 |
| Reuse candidates table with decisions | ✅ `REUSED_COMPONENTS.md` |
| Reference datasets and historical validation results identified as fixtures | ✅ §11 |
| Behavioural baseline captured | ✅ §1 — 499/499 passing |
| Original project untouched | ✅ §0 — byte-for-byte identical |
