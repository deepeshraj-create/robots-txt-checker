# ADR 0016 — Certificate Transparency and the Common Crawl index as evidence sources

- **Status:** accepted (Stage 7b, 2026-12-05)
- **Builds on:** [ADR 0015](0015-discovery-from-evidence-and-the-stage-7-plan.md) (discovery from
  evidence, one hop, threshold), ADR 0003 (honest User-Agent), AUDIT R-13 (one rate limiter)

## Context

Brief §7.2 allows subdomains to be *evidenced* from Certificate Transparency, passive DNS and the
Common Crawl URL index, and never brute-forced. Stage 7a built discovery from evidence the run
already holds. Stage 7b adds the first third-party sources. Three things make this the riskiest
step of Stage 7:

1. It is the first time the system talks to a host that is neither an origin nor an archive
   replay of the origin's robots.txt.
2. Both services were measured on 2026-12-05 to be slow and unreliable: crt.sh took ~20 s and
   sometimes answered 502; the Common Crawl index answered 502 and 504 repeatedly.
3. The Common Crawl index can enumerate every captured URL of a site — exactly the crawl-like
   list this system must never build.

## Decision

### 1. A separate client with its own allow-list

`infrastructure/discovery/client.py` `EvidenceClient` is not a `RetrievalPort` and does not go
through `RobotsOnlyPolicy`, which is about origins. It has its own allow-list,
`check_evidence_request`, checked before every request (`OutOfScopeUrlError` otherwise):

- `https://crt.sh/` with only `q=%.<domain>`, `output=json` and optionally `exclude`;
- `https://index.commoncrawl.org/collinfo.json`, no query;
- `https://index.commoncrawl.org/CC-MAIN-YYYY-WW-index` with `matchType=domain`, `output=json`,
  `fl=url,status` and `filter=~url:.*/robots\.txt$`, nothing else but `url` and `limit`.

https only, no credentials, no port, no fragment. Redirects are not followed. Answers are capped
(4 MiB) and cached by URL (`discovery.evidence_cache_seconds`, default one day). Every request
takes the container's one `RateLimiter` (R-13); a 429 records its `Retry-After` there and is
reported as `rate_limited`, which makes `discovery_status` `rate_limited` rather than
`no_evidence`.

### 2. The Common Crawl query is robots.txt-only by construction

The allow-list *requires* the index's own robots.txt filter and `fl=url,status`. The source
therefore sees only URLs of robots.txt captures, and turns each into a host. No other page URL of
the site is requested, received, stored or reported. Only the newest collection is asked (read
from `collinfo.json`); history across collections is Stage 7c.

### 3. Ask about the site root, only for input origins, only when switched on

Both sources ask about `site_root(origin.host)` (`www.example.com` is asked as `example.com`,
the same approximation as ADR 0015 §3). An IP address or a single label is not asked at all:
the source answers "<root> is not a domain name, so this source was not asked". Only
authoritative inputs are asked (one hop). `discovery.certificate_transparency` and
`discovery.common_crawl_index` are off by default, and switching one on sends the input's domain
name to that third party — documented in `.env.example` and `docs/LIMITATIONS.md`.

### 4. What a name becomes

`hosts_from_names` drops wildcards, the origin itself, anything outside the site root, and
anything that does not normalise to a host. The recorded crt.sh answer proved this matters:
`name_value` carried an e-mail address and a CA's descriptive name. Confidences:
Common Crawl 0.75 (a robots.txt was actually served there), Certificate Transparency 0.7 (a
certificate names it; it may never have served anything). Both are above the 0.5 threshold, so
the hosts are analysed — one root `/robots.txt` each, capped by `max_hosts_per_origin`.

### 5. A failing source is reported, not raised

Every failure — HTTP error, timeout, oversize, not JSON, wrong shape — becomes
`DiscoveryResult.unavailable_reason`. A Common Crawl 404 ("No Captures found") is an answer,
not a failure. `discovery_status` is `source_unavailable` only when nothing was found and a
source failed: "no evidence" is never claimed for a source that did not answer.

### 6. Cassettes recorded live, once; failures kept too

The user chose to record from the live services ("Record live once"). The recorder,
`tests/live/test_record_discovery_cassettes.py` (`live` marker, never default or CI), asks about
`example.com` — a reserved documentation domain, so no real party's name is sent — through the
real `EvidenceClient`. It retries up to four times with 20 s pauses, saving only a fully
successful attempt. Only `content-type` and `retry-after` response headers are kept; the
cassettes were scanned for cookies and bearer tokens and hold none. The real 502 and 504 answers
seen that day are kept as `crt_sh_502.json` and `common_crawl_504.json`. The cases no service
would produce on demand (429, redirect, oversize) use `httpx.MockTransport` and their tests say
so.

### 7. Passive DNS is deferred

There is no key and no chosen provider. Writing an adapter against a guessed API shape would be
a fabrication. `discovery.passive_dns` keeps its startup warning.

## Consequences

- The CT and CC switches now do something; the startup warning covers only passive DNS and
  history.
- The cassettes are one dated snapshot (2026-12-05). If either provider changes its JSON shape,
  the replay tests keep passing while the live service breaks; the recorder is the check.
- `CommonCrawlIndexSource` contains "crawl", so the no-crawl name scan exempts the proper name
  `commoncrawl` explicitly, with this ADR as the reason.
