# Limitations

What this system does not do, cannot do, or does differently from what a reader
might reasonably assume. Kept here so that nothing in this repository has to be
read optimistically.

Every entry says what the limitation is, why it exists, and how it would be
resolved. An entry is removed only when the thing is actually proven, with the
command that proved it recorded in `docs/PROGRESS.md`.

Last updated: Stage 5a, 2026-12-05.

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

## 2. Not yet proven (Stage 5a)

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
locally on a clean clone. There is no git remote, so GitHub Actions has run
nothing. Open issue 12 in `docs/PROGRESS.md`.

### 2.3 Only the HTTP adapter exists

`curl_cffi`, Playwright and Camoufox are specified, have ports and config
switches, and are not implemented. Any statement about what a browser adapter
achieves is currently a specification, not a result. The no-crawl requirement
for browsers — intercept every request and `abort()` anything that is not the
target — is asserted today only at the policy level
(`tests/nocrawl/test_retrieval_policy.py::test_a_browser_may_not_load_any_sub_resource`),
because there is no browser to assert it against.

### 2.4 The API does not project all of the evidence

The JSON report carries the TLS session summary, the raw body's size and
digest, the content validation and the per-hop `policy_checked` /
`ssrf_checked` flags. `interfaces/api/schemas.py` has no fields for them yet,
so a consumer of the API sees less than a consumer of the report file. The
divergence is pinned rather than left to drift:
`tests/unit/test_json_report.py` lists every report field the schema does not
define, with a reason, and fails if a *shared* field name changes on either
side.

### 2.5 Performance is unmeasured

The targets — 1,000 origins in under five minutes, peak RSS under 500 MB — have
not been measured. Stage 5a analyses origins one at a time by design; there is
no concurrency, no job-queue-driven run and no benchmark harness yet. No figure
is claimed.

### 2.6 One known flaky test

`test_concurrent_workers_never_share_a_job` failed once in roughly twenty
full-suite runs before being reworked to claim in rounds. The invariant that
matters — no job handed to two workers — is asserted after every round. Open
issue 13 in `docs/PROGRESS.md`.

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

### 3.4 Discovery and history are off by default

crt.sh, passive DNS, Wayback CDX and the Common Crawl index are rate-limited,
flaky, or need keys. They are disabled by default, are never called in CI, and
nothing in a report depends on them unless a run asks for them.
