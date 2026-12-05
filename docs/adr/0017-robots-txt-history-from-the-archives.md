# ADR 0017 — robots.txt history from the Wayback Machine and Common Crawl

- **Status:** accepted (Stage 7c, 2026-12-05)
- **Builds on:** [ADR 0015](0015-discovery-from-evidence-and-the-stage-7-plan.md) (the Stage 7 plan),
  [ADR 0016](0016-certificate-transparency-and-the-common-crawl-index.md) (the evidence client, live-recorded
  cassettes), ADR 0003 (honest User-Agent), AUDIT R-13 (one rate limiter)

## Context

Brief §7.6 asks for archived copies of each origin's robots.txt, from the archives' own servers,
as dated evidence beside the live result. This is the second time the system talks to a third
party, and the riskier one: an archive holds every page of every site, so a client that can ask an
archive for "a capture" is a crawler with a delay. What was measured live on 2026-12-05, before
any code was written, shaped the design:

- Both archives key captures by a canonical form that folds `www.` and the scheme:
  a Wayback CDX query for `example.com/robots.txt` returned `www.example.com` captures; a Common
  Crawl index query returned `http`, `https`, `www` and bare captures together.
- A Wayback `id_` replay at the exact CDX timestamp still answers 302 to the capture the archive
  considers nearest. For example.com it redirected 2004 and 2006 captures of `example.com` to
  `www.example.com` captures that are 404s.
- Common Crawl stores robots.txt fetches apart from page captures, in
  `crawl-data/CC-MAIN-…/segments/<id>/robotstxt/*.warc.gz`, one gzip member per record, addressed
  by `offset` and `length` from the index.
- The Common Crawl index answered 502/504 repeatedly; the Wayback CDX answered first time.

## Decision

### 1. One allow-list for archive requests, on top of the scope guard

`infrastructure/history/requests.py` `check_archive_request(url, byte_range)` first asks
`RobotsOnlyPolicy(allow_archives=True)` — an archive URL must *name* a robots.txt — and then pins
each endpoint to exactly what this system sends:

- Wayback CDX `/cdx/search/cdx` with `fl=timestamp,original,statuscode,digest,length`,
  `output=json`, optionally `filter=statuscode:200` and `collapse=digest`, no `matchType`;
- Wayback raw replay `/web/<14 digits>id_/<…>/robots.txt`;
- Common Crawl `/CC-MAIN-YYYY-WW-index` for one robots.txt URL with
  `fl=timestamp,url,status,digest,length,offset,filename`, no `matchType`;
- one record of a `robotstxt` WARC file on `data.commoncrawl.org`, **only** by a byte range of at
  most 1 MiB. Without the range the request would be for a whole file of other sites' robots.txt.
- the Common Crawl collection list `https://index.commoncrawl.org/collinfo.json`, matched as one
  exact URL before the policy. It names no robots.txt, but it is the archive's own fixed list of
  its indexes, so it is an exact exception here rather than a widening of the policy.

The scope guard gains one shape: on `data.commoncrawl.org`, a path matching the `robotstxt` WARC
pattern is accepted as naming robots.txt files; a page WARC (`/warc/`) is refused.

### 2. The evidence client is shared and generalised

`EvidenceClient` (ADR 0016) now takes the check as a parameter, reads with a streamed byte cap,
accepts a byte range (expecting 206), returns bytes, and can follow up to `max_redirects`
redirects, each target checked again. Discovery keeps `max_redirects=0` and refuses any range. The
history client is built by the container with `check_archive_request` and `max_redirects=3`, and
waits on the one `RateLimiter`.

### 3. Which captures are kept is a pure domain rule

`domain/history/snapshots.py`:

- a capture belongs to the origin when its host and port match exactly. **The scheme may differ**:
  both archives fold it, robots.txt files of most sites predate their https move, and every
  snapshot keeps its original URL, so a report can say which it was;
- only 200 captures are kept (`status_filter`), and a run of identical digests is one version;
  both archives' digest is the base32 SHA-1 of the payload, so they compare across archives;
- more changes than `history.max_snapshots` are sampled evenly by position, always keeping the
  oldest and the newest.

`historical_status` says `no_snapshots` only when every archive asked answered.

### 4. A capture that does not replay as itself is named

A Wayback replay that lands on another URL's capture is reported as "landed on another URL's
capture: …", not as that capture's status. A Common Crawl record is read with a bounded gzip
inflate, must be a WARC `response` for exactly the indexed URL with HTTP 200, and its body is
capped at 512 KiB with a `truncated` flag. Common Crawl stores payloads decoded (it renames the
original encodings `X-Crawler-…`); an unprefixed chunked or gzip encoding is still decoded, within
the cap.

### 5. Stored beside the origin, never over the live result

Fetched bytes are content-addressed raw documents (so a parser fix re-applies to history without
asking the archive again); a new `history_snapshots` table (migration `a1887e87c5b6`) records each
kept capture, its archive, date, original URL, digest, raw document or error. The origin's
`historical_status` is its own axis. Attempts are never touched. A capture that could not be
fetched is still stored, with its reason: the index said it exists.

### 6. Common Crawl is bounded by collection count

Only the newest `history.common_crawl_collections` indexes (default 3) are asked, one request
each. A collection that fails is named in `unavailable_reason`; snapshots from the others are kept.

### 7. Cassettes recorded live, once

As in ADR 0016, under the user's "Record live once". `tests/live/test_record_history_cassettes.py`
(`live` marker, never default or CI) records:

- Wayback for `example.com` (reserved documentation domain): the CDX listing and the replays,
  including the two that land on `www.example.com`'s 404;
- Common Crawl for `example.com`, whose recent captures are all 404 (the "no snapshots" case);
- Common Crawl for `www.iana.org`, because a real 200 WARC record was needed and example.com has
  none in Common Crawl. IANA administers the reserved example domains; only its public robots.txt
  was asked about. This recording asks the newest index only: with two, none of eight attempts
  completed, and the last attempt of each run failed on one index (HTTP 502, then 504). All 51 of its 200 captures shared one digest, so one record was
  read.

Only `content-type`, `retry-after`, `location` and `content-range` response headers are kept;
a binary body (a WARC record) is stored base64. A test asserts no cookie, credential or network
identification header is in any history cassette.

### 8. Not wired yet

Runs, the report, the CLI and the API do not call `CollectHistory` until Stage 7e; `history.enabled`
keeps its startup warning until then. Diffs and the policy timeline are Stage 7d.

*Update, Stage 7e:* wired, for input origins only, and never for an IP address or a single-label
name; the warning is lifted ([ADR 0019](0019-history-in-runs-the-report-the-cli-and-the-api.md)).

## Consequences

- An archive host is reachable only through these shapes, and the origin never through this
  client (`tests/nocrawl/test_history_scope.py`, including two Hypothesis properties).
- The Wayback behaviour of redirecting to `www.` captures means some listed captures cannot be
  fetched as themselves; they are kept with the reason, and the report will show fewer bodies than
  captures.
- The cassettes are one dated snapshot (2026-12-05); a provider format change keeps the replay
  tests green. Re-recording is the check.
