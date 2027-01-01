# ARCHITECTURE

Stage 3 deliverable. How the Robots.txt Intelligence Platform is put together, what each layer may
depend on, how data flows through it, and the status taxonomy that every result is expressed in.

Companion documents: [AUDIT.md](AUDIT.md) (what is being replaced), the
[ADRs](adr/) (why each choice was made), [PROGRESS.md](PROGRESS.md) (where the build stands).

## 1. What this system is, and what it refuses to be

It retrieves the **root `/robots.txt` of an origin, and nothing else**, analyses it exhaustively, and
when retrieval fails it diagnoses why. It is not a crawler and contains no crawling code.

Three rules shape every design decision below:

1. **Scope.** The only URLs ever requested are `scheme://host[:port]/robots.txt`, validated redirect
   targets of such a URL, and approved archive endpoints. `Sitemap:` declarations are parsed and
   **never fetched**.
2. **No circumvention.** No CAPTCHA solving, no challenge bypass, no proxy rotation, no cookie
   replay, no fingerprint randomisation. One fixed, documented client profile with an honest
   identifying User-Agent. A challenge or an explicit refusal **ends** work on that origin.
3. **Honesty of result.** An unreadable robots.txt is never reported as permission to crawl. Every
   claim carries its evidence; when nothing wins, the answer is `unknown`.

## 2. C4 level 1 — system context

```mermaid
graph TB
    operator["Operator<br/><i>person</i><br/>submits origins, reads analyses,<br/>downloads reports"]

    subgraph platform["Robots.txt Intelligence Platform"]
        sys["<b>robots-intel</b><br/>modular monolith<br/>FastAPI + HTMX dashboard + CLI<br/>retrieves robots.txt only"]
    end

    origins["Target origins<br/><i>external</i><br/>ONLY GET /robots.txt"]
    archives["Web archives<br/><i>external, opt-in</i><br/>Wayback CDX + id_ replay,<br/>Common Crawl index"]
    discovery["Evidence sources<br/><i>external, opt-in</i><br/>Certificate Transparency,<br/>passive DNS, CC URL index"]
    dns["DNS resolvers<br/><i>external</i><br/>A/AAAA/CNAME, SSRF pinning"]

    operator -->|"HTTPS: dashboard, /api/v1"| sys
    sys -->|"1 req/s per host max<br/>honest UA, no cookies kept"| origins
    sys -->|"archived copies of the<br/>exact robots.txt URL"| archives
    sys -->|"additional hosts, with<br/>evidence and confidence"| discovery
    sys -->|"resolve once, pin the IP,<br/>re-check every hop"| dns

    classDef ext fill:#f6f6f6,stroke:#999,color:#333
    classDef core fill:#e8f0fe,stroke:#3b6cb7,color:#12294d
    class origins,archives,discovery,dns ext
    class sys core
```

Deliberately absent: there is no arrow to a target origin for anything but `/robots.txt`. No
homepage, product page, login page, sitemap XML or sub-resource is ever requested. A static test
fails the build if link-extraction or crawl-job code appears anywhere in the tree.

## 3. C4 level 2 — containers and modules

One deployable process (a modular monolith). "Containers" here are the layers inside it.

```mermaid
graph TB
    subgraph interfaces["interfaces — the outside edge"]
        api["api/<br/>FastAPI /api/v1<br/>problem+json, cursor paging"]
        cli["cli/<br/>analyse, trace, report"]
        dash["dashboard/<br/>Jinja2 + HTMX<br/>escaped output, CSP"]
    end

    subgraph application["application — use cases and ports"]
        uc["use cases<br/>AnalyseOrigins, ReAnalyse,<br/>DiscoverHosts, FetchHistory"]
        orch["orchestrator<br/>cache → policy → adapter ladder<br/>→ validate → classify"]
        jobs["jobs<br/>DB-backed queue, leases,<br/>idempotent, resumable"]
        ports["ports (Protocol)<br/>RetrievalAdapter, repositories,<br/>Discovery, History, Reporter, Clock"]
    end

    subgraph domain["domain — pure, no I/O"]
        urls["urls/<br/>normalisation, IDN,<br/>percent-encoding"]
        orig["origins/<br/>Origin, variants"]
        rob["robots/<br/>decoder, lossless parser,<br/>matcher, profiles, analysis"]
        bots["bots/<br/>catalogue, verdicts"]
        diag["diagnostics/<br/>providers, challenge classes,<br/>findings, root cause"]
        status["status taxonomy + errors"]
    end

    subgraph infrastructure["infrastructure — adapters"]
        ret["retrieval/<br/>http · curl_cffi · playwright · camoufox<br/>registry + RetrievalPolicy"]
        net["network/<br/>dns, tls, ssrf"]
        disc["discovery/<br/>ct_logs, passive_dns, cc_index"]
        hist["history/<br/>wayback, commoncrawl"]
        per["persistence/<br/>SQLAlchemy 2.x async, Alembic"]
        rep["reporting/<br/>json, csv, xlsx, txt"]
        obs["observability/<br/>structlog, metrics, trace ids"]
    end

    interfaces --> application
    application --> domain
    infrastructure --> application
    infrastructure --> domain
    ret -.implements.-> ports
    per -.implements.-> ports
    disc -.implements.-> ports
    hist -.implements.-> ports
    rep -.implements.-> ports

    classDef dom fill:#eaf7ee,stroke:#2f7a44,color:#123
    classDef app fill:#fff6e5,stroke:#b5812a,color:#123
    classDef inf fill:#f0ecfb,stroke:#6a4fb3,color:#123
    classDef iface fill:#e8f0fe,stroke:#3b6cb7,color:#123
    class urls,orig,rob,bots,diag,status dom
    class uc,orch,jobs,ports app
    class ret,net,disc,hist,per,rep,obs inf
    class api,cli,dash iface
```

### 3.1 Dependency rule, enforced in CI

`interfaces → infrastructure → application → domain`. Dependencies point **inward only**. Enforced
by four `import-linter` contracts in `pyproject.toml`, run by `lint-imports` in CI:

| Contract | What it forbids |
|---|---|
| Layers point inward only | any outward import between the four layers |
| Domain is pure | domain importing application, infrastructure, interfaces, config, or `httpx`, `fastapi`, `sqlalchemy`, `jinja2`, `curl_cffi`, `playwright`, `camoufox`, `openpyxl`, `socket`, `ssl`, `asyncio`, `pathlib`, `subprocess`, `urllib.request` |
| Application depends on ports | application importing infrastructure, interfaces or any concrete client library |
| No crawling libraries | anything importing `scrapy`, `bs4`, `lxml.html`, `selenium`, `requests_html` |

The domain ban on `asyncio` and `pathlib` is deliberate and stronger than "no I/O": it keeps the
parser, matcher and analysis synchronous, pure and trivially testable with `hypothesis`.

### 3.2 Composition root

`interfaces/` builds everything. Adapters, repositories, the clock and the ID generator are
constructed there and injected. No module-level mutable state anywhere else — a direct response to
the legacy `patternCache` global (AUDIT.md R-02).

## 4. Data flow

### 4.1 One origin, end to end

```mermaid
sequenceDiagram
    autonumber
    participant U as Operator
    participant API as interfaces/api
    participant UC as application/use case
    participant J as application/jobs
    participant O as application/orchestrator
    participant P as RetrievalPolicy
    participant G as network/ssrf
    participant A as retrieval adapter
    participant D as domain/robots
    participant R as persistence

    U->>API: POST /api/v1/runs {inputs}
    API->>UC: AnalyseOrigins(validated)
    UC->>D: normalise + resolve origins
    UC->>R: create AnalysisRun, Origins
    UC->>J: enqueue one job per (run, origin, resource)
    J->>O: lease job
    O->>R: cache lookup (fresh within max-age?)
    O->>P: is this URL exactly /robots.txt ?
    P-->>O: allow / blocked_by_policy
    O->>G: resolve once, pin IP, reject non-public
    O->>A: fetch(RobotsFetchRequest)
    A-->>O: AdapterExecution (+ raw bytes, timings, TLS, chain)
    Note over O,A: every redirect hop re-checked by P and G
    O->>D: validate + classify content
    alt challenge / access_denied / rate_limited
        O->>O: STOP for this origin — no escalation
        O->>R: record attempt + ProviderDiagnosis
    else technical failure a different client could fix
        O->>A: next adapter in the ladder
    else valid robots.txt
        O->>D: decode → parse (lossless) → match → analyse
        O->>R: RawDocument + ParseResult + directives + bot policies
    end
    O->>R: complete job (idempotent)
    U->>API: GET /api/v1/origins/{id}/analysis
```

### 4.2 The adapter ladder, and when it stops

```mermaid
stateDiagram-v2
    [*] --> Cache
    Cache --> Done: fresh result within max-age
    Cache --> Policy
    Policy --> Blocked: path is not exactly /robots.txt
    Policy --> Ssrf
    Ssrf --> Blocked: non-public address, any hop
    Ssrf --> Http

    Http --> Classify
    Classify --> Done: valid robots.txt
    Classify --> Stop: challenge_detected
    Classify --> Stop: access_denied
    Classify --> Stop: rate_limited
    Classify --> Curl: technical failure only
    Curl --> Classify2
    Classify2 --> Done: valid
    Classify2 --> Stop: refusal of any kind
    Classify2 --> Playwright: technical failure only
    Playwright --> Classify3
    Classify3 --> Done: valid
    Classify3 --> Stop: refusal of any kind
    Classify3 --> Camoufox: technical failure only
    Camoufox --> Done
    Camoufox --> Stop

    Stop --> [*]: classification recorded, origin abandoned
    Done --> [*]
    Blocked --> [*]
```

"Technical failure only" means a failure a *different client* could legitimately fix: a TLS or
protocol stack incompatibility, or a JS-only response that is **not** a challenge. The legacy system
already encoded exactly this list (`EDGE_ELIGIBLE` in `src/robots/fetch.js`, AUDIT.md §6.7) and
excluded DNS failures, private addresses, redirect limits and cancellations; that list carries over.

Escalating past a refusal would be circumvention, so it is structurally impossible: the orchestrator
reads the `RetrievalStatus` and the three refusal values have no outgoing edge to another adapter.

**As implemented (Stage 5b).** `may_escalate` in `domain/status.py` is the whole rule, a pure
predicate over two disjoint frozen sets:

| | Statuses | Why |
|---|---|---|
| Escalates | `TIMEOUT`, `CONNECTION_FAILURE`, `TLS_FAILURE` | the server gave no answer at all |
| Stops | `CHALLENGE_DETECTED`, `ACCESS_DENIED`, `RATE_LIMITED` | a refusal; escalating past it is circumvention |
| Neither | everything else | nothing a different client would change |

Three statuses in that last row deserve naming, because the diagram above implies two of them
escalate. `DNS_FAILURE` does not: every rung uses the same resolver, so the second attempt asks the
same question of the same server. `SERVER_ERROR` does not: a 500 is an answer, and a different
client gets the same reply from the same application. And `INVALID_CONTENT` does not, which is the
one place this narrows the design above — a JS-rendered interstitial served as 200 is a
"JS-only response that is not a challenge", and the diagram would escalate it. It is not escalated
because the browser adapter classifies the bytes it *fetched*, before any render, so the escalation
would spend a browser launch to arrive at the same classification. Closing that properly means
rendering and re-classifying, which is Stage 7's. Recorded as a gap in `docs/LIMITATIONS.md` §3.4
and [ADR 0009](adr/0009-adapter-ladder-and-browser-leash.md) §1, not as a decision to live with
forever.

### 4.3 Re-analysis without refetching

`RawDocument` is immutable and content-addressed by SHA-256. `ParseResult` records the parser
version. Re-analysis loads the stored bytes, bumps the parser version and reparses — no network
access at all. This is what makes a parser fix safely re-appliable to historical data.

### 4.4 Audit trail

Every record carries `run_id`, `origin_id`, `attempt_id` and a `correlation_id`, so one URL can be
traced input → discovery → retrieval → diagnostics → parse → report. The CLI is to expose this as
`robots-intel trace <url>`; as of Stage 5b it does not — the subcommands are `analyse`, `version`
and `adapters`. The ids are all recorded, so the command is a projection away, and it belongs with
the Stage 9 application work.

## 5. The status taxonomy

Separate axes, never merged into one field. Collapsing them is what made the legacy system's
three-valued `policy` lossy (AUDIT.md §6.7).

### 5.1 `RetrievalStatus` — what happened on the wire

`success` · `redirected_success` · `not_found` · `client_error` · `rate_limited` · `server_error` ·
`timeout` · `dns_failure` · `tls_failure` · `connection_failure` · `blocked_by_policy` (SSRF or
scope) · `challenge_detected` · `access_denied` · `invalid_content` · `too_many_redirects` ·
`oversize`

The three that end work on an origin: `challenge_detected`, `access_denied`, `rate_limited`.

### 5.2 `EffectivePolicyStatus` — what a compliant crawler must assume

Per RFC 9309 §2.3.1:

| Value | When |
|---|---|
| `rules_apply` | robots.txt retrieved and parsed |
| `full_allow` | "unavailable" — 4xx **other than 429** |
| `full_disallow` | "unreachable" — 5xx, or no answer at all |
| `unknown` | nothing justifies any of the above, e.g. a challenge or an explicit refusal |

`full_allow` and `full_disallow` are **new**: the legacy system reported both as `UNKNOWN`. A
challenge stays `unknown` — never permission to crawl.

### 5.3 `ContentValidity` — what the bytes actually were

`valid_robots` · `empty` · `html_soft_404` · `wrong_content_type_but_parseable` · `binary` ·
`not_robots`

### 5.4 `ProviderName`

Named `ProviderName` in code; `ProviderDiagnosis` carries it with its findings and a confidence.
Cloudflare · Cloudflare Bot Management · Akamai · Fastly · Imperva · DataDome · PerimeterX ·
AWS WAF · AWS CloudFront · Sucuri · Kasada · other · none. Evidence sources: response headers and
header families, `server` tokens, cookie *names*, body signatures, and — Stage 6e — published
provider IP ranges (versioned and cached) and the TLS certificate issuer.

The confidence never reaches `confirmed`. A client cannot confirm who is in front of an origin,
because every signal it can see is chosen by whoever answers; `INDICATED` is the ceiling, stated in
the code as `WHY_NEVER_CONFIRMED`
([ADR 0010](adr/0010-diagnostics-confidence-and-the-managed-robots-block.md)).

### 5.5 `ChallengeClass`

`managed_challenge` · `js_challenge` · `turnstile` · `interactive_captcha` · `block_page` (with the
provider error code, e.g. Cloudflare 1020) · `rate_limit_page` · `access_denied` · `unspecified` ·
`none`.

`unspecified` is the honest answer when a challenge is *confirmed* by `cf-mitigated: challenge` but
the body carries no marker saying which kind it is. Guessing a kind would put a specific claim on
general evidence; `none` would deny the challenge outright.

Confirmation discipline, inherited from the legacy agent (AUDIT.md CF-01): a confirming **header**
such as `cf-mitigated: challenge` confirms; `server: cloudflare`, a bare 403 or challenge-looking
HTML produce an *indicator*, never a confirmation.

### 5.6 `DiscoveryStatus` and `HistoricalStatus`

Discovery: `not_requested` · `no_evidence` · `found` · `source_unavailable` · `rate_limited`.
History: `not_requested` · `no_snapshots` · `snapshots_found` · `source_unavailable`.

### 5.7 How the axes combine

```mermaid
graph LR
    A["AdapterExecution<br/>wire facts"] --> B["RetrievalStatus"]
    A --> C["ContentValidity"]
    B --> D["EffectivePolicyStatus<br/>RFC 9309 §2.3.1"]
    C --> D
    B --> E["ProviderDiagnosis<br/>ProviderName + ChallengeClass"]
    C --> E
    D --> F["BotPolicy per bot<br/>allowed / partially_blocked / fully_blocked"]
    C --> G["ParseResult<br/>directives, groups, rules, warnings"]
    G --> F
```

A `BotPolicy` is only meaningful alongside its `EffectivePolicyStatus`: "allowed" under
`full_allow` (a 404) means something very different from "allowed" under `rules_apply`. The API and
the dashboard always present them together.

## 6. Module boundaries

| Layer | May import | Holds | Must not |
|---|---|---|---|
| `domain/` | stdlib (pure parts), `pydantic` | models, value objects, status enums, decoder, parser, matcher, profiles, analysis, bot verdicts, provider/challenge classification, root-cause scoring | touch the network, disk, clock or DB; import any other layer; use `asyncio`, `pathlib`, `socket`, `ssl` |
| `application/` | `domain`, ports | use cases, the orchestrator, the escalation ladder, job definitions, cache policy, per-origin rate limiting | import a concrete adapter or client library |
| `infrastructure/` | `domain`, `application` ports, client libraries | HTTP/curl_cffi/Playwright/Camoufox adapters, `RetrievalPolicy`, SSRF/DNS/TLS, discovery, history, SQLAlchemy repositories, report writers, logging and metrics | contain business rules; be imported by `application` |
| `interfaces/` | everything | FastAPI app, CLI, dashboard templates, the composition root | hold business rules |

`config.py` is the **only** place environment variables are read, via `pydantic-settings`. The
domain may not import it.

## 7. Ports

Defined as `typing.Protocol` in `application/ports/`, so adapters are structurally typed and the
application never names a concrete class.

```python
class RetrievalAdapter(Protocol):
    name: str

    async def availability(self) -> AdapterAvailability: ...  # installed? browsers present? version
    async def health(self) -> AdapterHealth: ...  # live self-test against a local fixture server
    async def fetch(self, request: RobotsFetchRequest) -> AdapterExecution: ...
    async def aclose(self) -> None: ...
```

Also: `RunRepository`, `OriginRepository`, `AttemptRepository`, `RawDocumentRepository`,
`AnalysisRepository`, `JobQueue`, `DiscoverySource`, `HistorySource`, `ReportWriter`,
`ProviderRangeSource`, `Clock`, `IdGenerator`, `UnitOfWork`.

### 7.1 Evidence captured by every adapter

`AdapterExecution` is the single evidence record, identical in shape whichever adapter produced it:
adapter name and version, requested URL, final URL, the full redirect chain (per hop: URL, status,
headers, resolved IP, timing), status code, response headers with **cookie values redacted**, raw
body bytes capped at **512 KiB** with a `truncated` flag, content type, declared and detected
charset, a timing breakdown (DNS, connect, TLS, TTFB, total), resolved IPs, TLS details (version,
cipher, certificate subject/issuer/SAN/expiry), an error class, and a validation result.

The cap applies to the **decoded** body. A declared `Content-Length` is compared with the bytes
read only when the response carries no `Content-Encoding`, because the declared length then
counts the encoded bytes. A body that cannot be decoded (bad gzip, a coding header on plain
bytes) is `INVALID_CONTENT`, not `CONNECTION_FAILURE`, so it never escalates the ladder: the
server did answer. `evidence.undecodable` holds the rule for the http and curl_cffi rungs
(issue 42, 2026-12-11).

Raw evidence is immutable and content-addressed. A browser adapter must route every request through
interception and **abort** anything that is not the target robots.txt — favicons, sub-resources and
preconnects included. The legacy Edge adapter already did this (`subresourceGuard: () => false` plus
a blank placeholder page, AUDIT.md §6.7); the pattern carries over to Playwright and Camoufox.

**As implemented (Stage 5b).** One `BrowserRetrievalAdapter` serves both browser rungs behind a
`BrowserEngine` port, so the interception has exactly one implementation.
`context.route("**/*", …)` is installed before any page exists; everything that is not the target
is aborted and recorded in `aborted_requests`. Interception alone was measured to be insufficient:
`route.continue_()` let Chromium follow a 302 from `/robots.txt` to `/` **without calling the
handler**, and the bait homepage was served. So the handler runs the redirect hop loop itself with
`route.fetch(max_redirects=0)`, SSRF-checking each `Location`. Fetching that way costs the peer
address, the TLS detail and the streaming cap, and Chromium cannot be DNS-pinned at all — all four
limitations are stated in `docs/LIMITATIONS.md` §2.5 rather than worked around. ADR 0009 §3–§5.
Since ADR 0036 the peer address is recovered from Playwright and checked after the request.

**Interrupted answers (ADR 0036).** When the body is cut off, stalls or times out, the status line
and headers that arrived still decide the result, so a refusal is never read as a connection
failure and escalated past. Only a 2xx needs its whole body: interrupted, it is a technical failure,
and its partial text is not stored. `evidence.needs_whole_body` holds the rule for every rung.

## 8. Persistence model

SQLite by default in WAL mode; Postgres supported through config and tested in CI. SQLAlchemy 2.x
typed async models, Alembic migrations, typed repositories.

```mermaid
erDiagram
    AnalysisRun ||--o{ InputSource : "fed by"
    AnalysisRun ||--o{ Origin : covers
    AnalysisRun ||--o{ Job : schedules
    AnalysisRun ||--o{ ExportRecord : produced
    Origin ||--o{ DiscoveredHost : "evidence for"
    Origin ||--o{ RobotsResource : has
    Origin ||--o{ ProviderDiagnosis : diagnosed
    RobotsResource ||--o{ RetrievalAttempt : attempted
    RobotsResource ||--o{ HistoricalSnapshot : "archived as"
    RetrievalAttempt ||--|| AdapterExecution : recorded
    AdapterExecution ||--o{ RedirectHop : chain
    AdapterExecution ||--o| RawDocument : stored
    RawDocument ||--o{ ParseResult : "parsed (by version)"
    ParseResult ||--o{ UserAgentGroup : groups
    ParseResult ||--o{ RobotsDirective : "every line"
    ParseResult ||--o{ AnalysisWarning : warns
    UserAgentGroup ||--o{ RobotsRule : rules
    ParseResult ||--o{ BotPolicy : "verdict per bot"
```

`RobotsResource` is typed `authoritative` / `additional` / `historical` / `non_standard_candidate`.
A non-standard candidate (such as `/shop/robots.txt`) is recorded only when evidence mentions it, is
never fetched by default, and is never treated as authoritative.

`RobotsDirective` holds **every** line — standard, extension, unknown and invalid alike — with its
line number, raw text, normalised key, value and inline comment. Nothing is discarded, which is the
direct fix for the legacy lossy parse (AUDIT.md R-03).

## 9. Jobs

A DB-backed asyncio queue inside the monolith; no Celery, no Redis ([ADR 0004](adr/0004-db-backed-asyncio-job-queue.md)).
Jobs are idempotent, keyed by `(run_id, origin_id, resource_id)`, taken under a lease with a
heartbeat so a crashed worker's work is reclaimed, retried with jittered exponential backoff for
transient errors only, and resumable after a restart. A partial batch failure never aborts the run.
Per-origin circuit breakers and global plus per-adapter concurrency limits apply; browser
concurrency defaults to 2. Every I/O has a timeout, and shutdown drains or releases leases.

## 10. Politeness and safety

| Control | Default |
|---|---|
| Per-origin rate limit | ≤ 1 request/second per host |
| `Retry-After` | always honoured, bounded |
| Redirects | max 5 hops, each re-checked by policy **and** the SSRF guard |
| Response cap | 512 KiB stored; parser reads at least the first 500 KiB per RFC 9309 §2.5 |
| Cache freshness | `Cache-Control: max-age`, default 24 h |
| In-flight dedup | one fetch per origin, shared by concurrent callers |
| User-Agent | honest and identifying, configurable but validated as non-browser-like ([ADR 0003](adr/0003-user-agent-and-adapter-profile-policy.md)) |
| Cookies | never kept, never replayed |
| Proxy | none: ambient `HTTP(S)_PROXY`/`ALL_PROXY` ignored by every client ([ADR 0033](adr/0033-cloudflare-compatibility-own-defects-only.md)) |
| Challenge | `cf-mitigated: challenge` is `challenge_detected` at any status, and stops ([ADR 0033](adr/0033-cloudflare-compatibility-own-defects-only.md)) |
| Browser builds | never downloaded or deleted; explicit `executable_path`; launch timeout and post-failure wait; opt-in diagnostics files, never rotated ([ADR 0034](adr/0034-browser-rung-capabilities.md)) |
| Local paths | redacted from `GET /api/v1/adapters` reasons; shown only on the loopback dashboard |
| Test evidence | dashboard E2E screenshots go to a new `var/screenshots/e2e-<time>-<id>/` per session, never over an earlier capture |

SSRF: resolve DNS once, connect to the resolved IP (pinning), re-check at every redirect hop against
private, loopback, link-local, CGNAT, multicast, reserved, IPv6 ULA and cloud-metadata ranges,
including IPv4-mapped IPv6 and decimal/octal literal forms.

## 11. Observability

structlog JSON lines carrying `run_id`, `origin_id`, `attempt_id`, `correlation_id`. Prometheus-format
`/metrics`: per adapter — attempts, successes, latency histogram, failure classes; per provider —
detections. `/healthz` is liveness; `/readyz` checks the database, that migrations are at head, and
that the job worker is alive. Each attempt logs `retrieval_answered` or `retrieval_failed` with the
adapter **and** the User-Agent; an answer adds its HTTP status, content type, `cf-ray` and
`cf-mitigated` (ADR 0033).

## 12. Testing topology

```mermaid
graph TB
    fx["Local fixture server<br/>encodings · BOM · EOL styles · oversize<br/>soft-404 · redirect chains and loops<br/>4xx/429/5xx · slow · challenge pages<br/>Cloudflare-managed robots.txt<br/><b>+ bait: homepages, products, logins, sitemaps</b>"]
    nc["tests/nocrawl/<br/>asserts ONLY /robots.txt was requested,<br/>zero hits on bait, zero browser sub-resources,<br/>+ a static test that fails if crawl code exists"]
    u["tests/unit/<br/>normalisation · SSRF · classification<br/>parser · matcher · bots · reporting"]
    i["tests/integration/<br/>each adapter vs the fixture server<br/>DB + re-analysis · cassettes · API contracts"]
    e["tests/e2e/<br/>Playwright drives the dashboard<br/>and downloads every export"]
    r["CF-01..CF-46 capability tests and R-01..R-13 legacy-bug tests<br/>live beside the code they cover, mostly in<br/>tests/unit/ and tests/integration/ (each names its CF/R id)<br/>protego differential: tests/unit/test_protego_differential.py"]
    fx --> nc
    fx --> i
    fx --> e
```

The fixture server logs every request, which is what makes the no-crawl assertions real rather than
aspirational. Live tests are a separate opt-in marker (`-m live`), never in CI, and their results
must be labelled live and dated.

## 13. Deliberate differences from the legacy system

| Legacy | New | Why |
|---|---|---|
| 3-valued `policy` (`RULES`/`NO_RULES`/`UNKNOWN`) | four separate status axes | 4xx→`full_allow` and 5xx→`full_disallow` are required by RFC 9309 §2.3.1 and were previously collapsed |
| Lossy parse: no-colon lines, comments and unknown directives dropped | lossless `RobotsDirective` per line | AUDIT.md R-03 |
| Regex per rule, global pattern cache | linear-time matcher, no backtracking, no global state | AUDIT.md R-01, R-02 |
| Percent-encoding normalised in analysis but not in matching | one normalisation everywhere | AUDIT.md R-05 |
| One parser behaviour | parser profiles `rfc9309`, `google`, `bing`, `yandex`, `legacy_1994`, with disagreement reporting | AUDIT.md R-07 |
| curl_cffi impersonating Chrome after a refusal | fixed documented profile, honest UA, never used to retry a refusal | AUDIT.md §9.2, ADR 0003 |
| JSON file store, single instance | SQLAlchemy + Alembic, SQLite WAL or Postgres | AUDIT.md R-11 |
| Two rate limiters | one per-origin limiter used by every adapter | AUDIT.md R-13 |
| Bot list in code | `bots.yaml` data file with `last_verified` | brief §7.5 |
| `NODE_USE_SYSTEM_CA` workaround | dropped; the TLS fixtures survive as tests | AUDIT.md §12 |
