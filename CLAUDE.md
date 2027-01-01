# CLAUDE.md — Robots.txt Intelligence Platform

Read `docs/PROGRESS.md` first. It is the source of truth for what is done, what
is in flight and which command verified each completed task. Update it at the
end of every task.

## What this system is

It retrieves and analyses **robots.txt only**, and diagnoses *why* a retrieval
failed. It is not a crawler, and it must never become one.

Two deliverables in one codebase:

1. a robots.txt intelligence engine — lossless parser, RFC 9309 matcher, bot
   catalogue, anomaly detection, history;
2. a Cloudflare Master Agent that classifies and explains access failures
   (provider, challenge class, root cause) with evidence.

The legacy Node.js tree (`../cloudflare-master-agent`, `../robots_checker_web`)
is **read-only reference material**. Never edit, move, reformat or delete
anything in it. `docs/AUDIT.md` is the audit of it; `docs/REUSED_COMPONENTS.md`
records what is reimplemented, referenced or dropped. No legacy module is reused
as code.

## Hard scope rules (non-negotiable, enforced by tests)

The system may request:

- the root `/robots.txt` of an origin — `scheme://host[:port]/robots.txt`;
- redirect targets reached while fetching that URL (max 5 hops, SSRF-checked at
  **every** hop);
- archival records of that exact URL from the archive's own servers (Wayback
  CDX/replay, Common Crawl index).

It must **never** request homepages, product pages, login pages, internal links,
sitemap XML, directory listings or any other site content. `Sitemap:`
declarations are parsed and reported; they are never downloaded. There is no
crawl, extraction or link-following code anywhere in this tree.

**Discovery** (`domain/origins/discovery.py`, ADR 0015) adds hosts only from
evidence that names them — a `Sitemap:` or `Host:` line, or a redirect — and
records the line. Only hosts at or above `discovery.analyse_threshold` are
analysed, only their root `/robots.txt`, and only **one hop**: an additional
origin's own evidence is never followed. A robots.txt below the root is
recorded as a `non_standard_candidate` and never fetched. No subdomain is ever
guessed or brute-forced; every host comes from a named line of evidence.

Third-party evidence (ADR 0016) — crt.sh and the newest Common Crawl index —
goes through `infrastructure/discovery/client.py` `EvidenceClient` and its
exact allow-list `check_evidence_request`; the Common Crawl query must carry the
robots.txt-only filter. Both are off by default, asked only about input origins'
site roots, never about an IP. Their tests replay `tests/cassettes/discovery/`,
recorded live once; `tests/live/test_record_discovery_cassettes.py` re-records.

**History** (ADR 0017) asks only the archives' own servers about the origin's
root robots.txt, through `infrastructure/history/requests.py`
`check_archive_request`, which first applies `RobotsOnlyPolicy` with archives
on. A Common Crawl WARC is read only from the `robotstxt` subset and only by a
byte range of one record. Which captures are kept is `domain/history/snapshots.py`.
A snapshot is stored beside the origin and never alters the live result.
Diffs and the per-bot timeline (`domain/history/changes.py`, ADR 0018) compare
*rules as they apply to a bot*, never text; an unreadable version is
`unknown`, and a period's start is a window between two snapshots, not a date.
A run collects history only for **input** origins (ADR 0019), and
`archive_refusal` keeps an IP address or a single-label name from ever being
sent to an archive. `/origins/{id}/history/diff` diffs only that origin's own
versions, by SHA-256, from storage.

Every adapter passes through the single `RetrievalPolicy` guard. Browser
adapters route **every** request through interception and `abort()` anything
that is not the target robots.txt — favicons, subresources and preconnects
included. `tests/nocrawl/` asserts this per adapter and for the orchestrator,
against a fixture server that serves bait homepages, product pages, login pages
and sitemaps.

The **active probe** (`infrastructure/network/probe.py`) is the one component
with no URL at all: DNS, TCP and a TLS handshake, and not one byte above them.
`ProbeRequest` has no path field, and `tests/nocrawl/test_probe_sends_no_request.py`
asserts the server received **zero** bytes of application data. When it may run
is a domain rule — `should_probe`, an allow-list over the four statuses that
mean no HTTP answer arrived. After a 403, a challenge or a 404 the origin has
already answered, so a probe is traffic it did not invite.

## No circumvention

No CAPTCHA solving, no challenge bypass, no proxy rotation, no residential
proxies, no cookie replay to pass a challenge, no fingerprint randomisation or
spoofing. `curl_cffi` and Camoufox run a **single fixed documented profile**,
never rotated per request, with an honest identifying User-Agent — the config
validator refuses to boot on a browser-like UA (`src/robots_intel/config.py`,
ADR 0003).

When a challenge or an explicit refusal is detected, the orchestrator **stops**
for that origin and records the classification. It does not escalate to get
around a refusal. This system will look *less* successful than the legacy one on
protected origins. That is correct behaviour, not a regression.

The rule is one pure predicate in the domain, `may_escalate` in
`domain/status.py`: escalate on `TIMEOUT`, `CONNECTION_FAILURE` and
`TLS_FAILURE` only — the cases where the server gave no answer at all — and
stop on `CHALLENGE_DETECTED`, `ACCESS_DENIED` and `RATE_LIMITED`. No setting
turns it off, and `tests/unit/test_escalation.py` fails if the two sets ever
overlap. An escalation ladder is structurally a retry loop that tries harder
when a server says no; which "no" it escalates past is the whole difference.
`AdapterLadder` (`application/use_cases/retrieve_robots.py`) is the only caller.
See [ADR 0009](docs/adr/0009-adapter-ladder-and-browser-leash.md).

Retrieval is **automatic**: the dashboard offers no method selection, and every run walks the
configured ladder in its fixed order (`http → curl_cffi → playwright → camoufox`). The master
prompt that asked for automatic orchestration also asked that a Cloudflare *challenge* escalate
through the browsers; that was refused as circumvention and is **not** implemented — a challenge
stops and is reported, as the rule above requires. The ADR 0029 per-run override survives only as
a legacy programmatic/API capability. [ADR 0032](docs/adr/0032-automatic-retrieval-no-manual-selection.md).

All four rungs are **on by default**, everywhere a run can start. A refusal whose body is cut off or
stalls is still a refusal: each adapter keeps the status and headers that arrived
(`evidence.needs_whole_body`), and only an interrupted 2xx escalates. A Playwright route handler
must **never raise**: Playwright throws what it raises into the next site's attempt. With no host
list, both browser rungs may try any *public* host (`camoufox_public_hosts=false` confines Camoufox
to loopback); the SSRF guard, not the list, is what keeps private networks out. Tests that are not
about the extra rungs turn them off (`tests/conftest.py`).
[ADR 0036](docs/adr/0036-four-methods-by-default-and-interrupted-answers.md).

`cf-mitigated: challenge` makes an answer `CHALLENGE_DETECTED` at **any** status, so a
challenged 404 is never read as "no robots.txt" (full allow) and a challenged 200 is never parsed.
Both retrieval (`evidence.confirmed_challenge`) and the Master Agent read the header through the
one rule `confirms_challenge`. Every client ignores ambient proxy variables (`trust_env=False`,
curl `NOPROXY="*"`). `domain/diagnostics/outcome.py` explains each final status: restriction or
technical, whether a fallback is permitted (exactly `may_escalate`), the retry terms, and whether
the owner must act. Its texts are checked against the refused vocabulary. The honest UA does
**not** make the bot Cloudflare-verified; that needs owner-approved infrastructure.
[ADR 0033](docs/adr/0033-cloudflare-compatibility-own-defects-only.md).

The browser rungs never download or delete a browser build. The camoufox package's own lookup
(`pkgman.camoufox_path`) does both, so it is never called: use `multiversion.get_active_path`
and always pass `executable_path`. Headless mode, the launch timeout, the wait after a failed
launch and the opt-in diagnostics directory (screenshot + rendered summary, exclusive files,
nothing requested) are `retrieval.browser_*` settings. None of them changes the pinned identity.
[ADR 0034](docs/adr/0034-browser-rung-capabilities.md). The public API redacts local paths from adapter reasons; the
dashboard (loopback, the operator's console) keeps them. `docs/FINAL_PROJECT_COMPLETION_REPORT.md`
is the end-to-end summary, with what is complete, partial and blocked;
`docs/reports/RELEASE_READINESS_2026-12-11.md` lists the release blockers and the proposed
commit sequence. The dashboard E2E test writes each session's screenshots to a new
`var/screenshots/e2e-<time>-<id>/` and never overwrites a capture (`tests/e2e/screenshots.py`).
`docs/FINAL_VALIDATION_REPORT.md` is the latest validation evidence, with the §13/§14 ledger;
`docs/RELEASE_DOCUMENT_INVENTORY.md` proposes which documents ship (issue 48, the owner's decision).
Retrieval caps the *decoded* body, and an undecodable body is `INVALID_CONTENT`, never an
escalation (issue 42). A dashboard upload is parsed in memory and never stored. A multipart body
without its closing boundary is refused as an interrupted upload.

Politeness: ≤ 1 request/second per host by default, `Retry-After` honoured, one
rate limiter owned by the orchestrator (the legacy system had two — AUDIT R-13).

An unreadable robots.txt is reported as `unknown`. It is never reported as
permission to crawl.

## Confirmation discipline

A client cannot confirm who sits in front of an origin. Every signal available —
a response header, a cookie name, page text — is chosen by whoever answers, so
`Confidence.CONFIRMED` is **never** returned by provider detection;
`INDICATED` is the ceiling, and `WHY_NEVER_CONFIRMED` in
`domain/diagnostics/providers.py` says so in the code. This is a deliberate
departure from the legacy detector, which reports `server: cloudflare` as a
positive identification.

For a *challenge*, `cf-mitigated: challenge` is the one confirming signal — it
is forgeable too, but a forged one can only make this system stop, which is the
safe direction. Everything below it is graded: a bare 403 is `ACCESS_DENIED` at
`INDICATED`, never a challenge. The branch order in `_classify_one`
(`domain/diagnostics/challenges.py`) *is* the discipline; do not reorder it.

No remediation ever proposes a way around a refusal. The geographic and
browser-signature blocks carry `NO_LOCATION_WORKAROUND` and
`NO_IDENTITY_WORKAROUND`, and a test asserts no catalogued error code is
answered with a location, identity or client change.
[ADR 0010](docs/adr/0010-diagnostics-confidence-and-the-managed-robots-block.md).

## Root cause and recovery

`domain/diagnostics/rootcause.py` names a cause only when the evidence supports
it; otherwise the answer is `RootCause.UNKNOWN` with the reason. Do not lower the
thresholds to make a cause appear — an unsupported cause is worse than none.
`domain/diagnostics/recovery.py` plans only from `ALLOWED_METHODS`, and every
plan text is tested against the refused vocabulary in
`domain/diagnostics/safety.py`. `HumanTask` is data for a person, never an
action. The probe runs only after a no-answer status; a diagnosis report is
recomputed from storage and never makes a request. IP intelligence asks about
the operator-configured `diagnostics.egress_ip` and never discovers it.
[ADR 0014](docs/adr/0014-root-cause-recovery-and-the-wired-master-agent.md).

## No secrets

Never put real `.env` values, API keys, tokens, cookies or credentials into this
tree, its logs, tests, fixtures or reports. Use sanitised templates. Cookie
*values* are redacted from stored evidence; only cookie *names* may appear, and
`Finding` raises if a `cookie_name` basis carries a `=`.

## Analysis (Stage 8)

Per-rule analysis (`domain/robots/rules.py`), the bot catalogue (`domain/bots/bots.yaml`, every
entry unverified until checked and dated) and extension readings (`domain/robots/extensions.py`)
are pure and recomputed from stored bytes. Only Allow/Disallow decide a verdict. `covers` must
stay **sound**: a rule may be reported live when it is dead, never dead when it is live. The
protego differential allows exactly the two disagreements in `docs/LIMITATIONS.md` §3.8; do not
widen it to make a test pass. [ADR 0020](docs/adr/0020-the-analysis-engine-rules-bots-and-rfc-conformance.md).

## Architecture

Hexagonal, dependencies inward only:

```
domain  ←  application  ←  infrastructure
                       ←  interfaces
```

- `domain/` — pure. No I/O, no framework, no `httpx`/`sqlalchemy`/`asyncio`/
  `socket`/`pathlib`. Dataclasses, enums and pure functions only.
- `application/` — use cases plus **ports** as `typing.Protocol`. Depends on
  `domain` and its own ports, never on an adapter.
- `infrastructure/` — adapters implementing those ports (retrieval, persistence,
  discovery, history, reporting, observability).
- `interfaces/` — FastAPI (`api/`), CLI (`cli/`), Jinja2+HTMX dashboard
  (`dashboard/`).
- `config.py` — the **only** module that reads environment variables.

The rule is machine-checked by four `import-linter` contracts in
`pyproject.toml`; `uv run lint-imports` fails the build on a violation. Read
`docs/ARCHITECTURE.md` before adding a module.

Status is **multi-axis** and never collapsed into one field:
`RetrievalStatus`, `EffectivePolicyStatus`, `ContentValidity`,
`DiscoveryStatus`, `HistoricalStatus`, `ProviderName`, `ChallengeClass`,
`BotVerdict`. A `BotVerdict` is only meaningful next to its
`EffectivePolicyStatus`, so the two always travel together.

Raw evidence is immutable and content-addressed: SHA-256 keyed, capped at
512 KiB with a `truncated` flag. Re-analysis reparses stored bytes, keyed by
parser version, without refetching.

## Commands

All commands run from the repository root. PowerShell forms are given because
the host is Windows; they work unchanged in bash.

```powershell
uv sync --all-extras                       # install, from the committed uv.lock
uv run mypy --strict src tests scripts benchmarks   # types
uv run ruff check .                        # lint
uv run ruff format --check .               # formatting
uv run lint-imports                        # layering contracts
uv run pytest                              # tests (live/browser/camoufox deselected)
uv run pytest -m nocrawl                   # the scope harness alone
uv run pytest -m "nocrawl and browser"     # the scope harness with a real Chromium
uv run pytest -m "nocrawl and camoufox" -rs    # ...and with Camoufox; may skip, never silently
uv run pytest --cov --cov-fail-under=85    # coverage gate, overall
uv run coverage report --include="*/domain/robots/*" --fail-under=95   # and for the parser
uv run python scripts/export_openapi.py --check   # committed OpenAPI is current
uv run alembic upgrade head                # migrations
uv run pytest -m nocrawl                   # includes the probe's zero-bytes proof
uv run robots-intel adapters               # which rungs are usable here, and which will not launch
# Camoufox fetched inside the MSIX desktop app launches only by its real path:
# set ROBOTS_INTEL__RETRIEVAL__CAMOUFOX_EXECUTABLE (ADR 0031); it changes where, never who.
# Inside the desktop app the Camoufox launch error carries a hint naming that real path (ADR 0034).
uv run robots-intel adapters --selftest    # plus the browser JavaScript self-test, on loopback only
uv run robots-intel egress                 # egress-region check (ADR 0030): VPN interfaces, required country; reads only
uv run robots-intel analyse <url> --adapter curl_cffi --adapter playwright
uv run robots-intel serve                  # API + dashboard on server.host:port (127.0.0.1:8000); no --host flag
uv run python -m benchmarks smoke          # the fixture-only benchmark harness (Stage 10, ADR 0026)
uv run python -m benchmarks nocrawl --report docs/reports/NO_CRAWL_VALIDATION.md   # §11.3 report (Stage 10 P2)
uv run python -m benchmarks security --report docs/reports/SECURITY_SUMMARY.md     # §11.5 summary (P3; offline)
uv run python -m benchmarks cloudflare --report docs/reports/CLOUDFLARE_VALIDATION.md   # §11.2 matrix (P4)
uv run python -m benchmarks adapters --report docs/reports/ADAPTER_BENCHMARK.md     # §11.1 adapters (P5; ~17 min)
uv run python -m benchmarks performance --report docs/reports/PERFORMANCE.md       # §11.4 performance (P6; ~2.5 h)
```

The specification's §12 command names (`setup`, `lint`, `typecheck`, `test`, `test-nocrawl`,
`e2e`, `bench`, `run`, `migrate`, `package`) are exposed by both `./tasks.ps1 <name>` and
`make <name>`, which run the same commands (`tests/benchmarks/test_task_parity.py`). `make` is
not installed on the Windows host, so the `Makefile` is unexecuted here. Pass extra arguments
through `tasks.ps1` only as `--long-options`: PowerShell takes a single-dash `-p` or an
ambiguous prefix like `--out` as one of its own parameters.

The benchmark reaches only its own loopback fleet: `benchmarks/isolation.py` `FixtureOnlyGuard`
allows the fleet manifest's exact `(address, port)` pairs and nothing else, and
`allow_private_addresses` stays off. Peak RSS is stated only for a one-process tree counted by a
Windows Job Object; anything else is NOT MEASURED (ADR 0026).

Markers: `live` (real network), `browser`, `camoufox`, `nocrawl`, `slow`.
`live`, `browser` and `camoufox` are **not** run by default and never in the
default CI job — enforced by `pytest_collection_modifyitems` in
`tests/conftest.py`, which deselects them unless the `-m` expression names
them. They have their own CI jobs. `filterwarnings = ["error"]`, so a
`DeprecationWarning` fails the suite.

Paths: use `pathlib` always. Never hard-code a separator. The project path
contains spaces, and Windows long paths need the `\\?\` prefix (see
`scripts/backup_project.py` `longpath()`).

## How to work here

1. **Truthfulness over completion.** Never fabricate test results, benchmark
   numbers, screenshots or validation reports. If something fails or is skipped,
   say so with the exact error. A mock-based result is labelled as mock and is
   never presented as proof of live access.
2. **Evidence for every claim.** Marking a task done requires the command run
   and its result. "Should work" is not done.
3. `docs/PROGRESS.md` updated at the end of every task.
4. Every non-trivial decision gets `docs/adr/NNNN-title.md` — context, options,
   decision, consequences.
5. **Stage gates.** Do not start the next stage until the current gate's
   commands pass. Print a short gate report. Gates 1 and 3 stop for review.
6. Small verifiable steps; a conventional commit after each green increment.
7. Known legacy bugs are tracked as R-01…R-13 in `docs/AUDIT.md` §8 and each
   needs a regression test proving the new behaviour. Legacy capabilities are
   CF-01…CF-46 in §5 and each needs a passing test in Stage 6.

## Definition of done for a change

- `mypy --strict`, `ruff check`, `ruff format --check`, `lint-imports` all clean
- tests pass, including `tests/nocrawl/`
- coverage ≥ 85% overall, ≥ 95% for `domain/robots` — both enforced since Stage 5a, in
  `pyproject.toml`, `tasks.ps1` and CI. Two commands, because coverage has one
  `fail_under`; the second is a `--include` of that package alone
- no new environment read outside `config.py`
- no new dependency without an ADR
- `docs/PROGRESS.md` updated, OpenAPI regenerated if the API changed
- `docs/LIMITATIONS.md` updated if the change leaves something unproven. An entry leaves
  that file only when a command recorded in `docs/PROGRESS.md` proves the thing
