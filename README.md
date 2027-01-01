# Robots.txt Intelligence Platform

Retrieves and analyses **robots.txt only**, and diagnoses *why* a retrieval failed.

Version 0.1.0. Status: **ready for controlled manual testing, not for release.** The open release
blockers are listed in `docs/reports/RELEASE_READINESS_2026-12-11.md`, and what is complete,
partial or blocked is in `docs/FINAL_VALIDATION_REPORT.md`.

## 1. What it does

- Fetches `scheme://host[:port]/robots.txt` for each input origin. Nothing else is ever
  requested: no homepage, no sitemap XML, no link. `Sitemap:` lines are reported, never
  downloaded. This is enforced by `tests/nocrawl/`.
- Parses the file losslessly, matches paths with RFC 9309 (or a documented crawler profile:
  Google, Bing, Yandex, legacy 1994), and reports per-bot verdicts from a dated bot catalogue.
- Flags anomalies: unreadable content, conflicting rules, dead rules, oversized files, HTML served
  as robots.txt, and so on. An unreadable robots.txt is reported as `unknown`, never as
  permission to crawl.
- Optionally records additional hosts named by evidence (`Sitemap:`/`Host:` lines, redirects),
  and archived versions of the same robots.txt from the Wayback Machine and Common Crawl.
- The **Cloudflare Master Agent** classifies failures (provider *indicated*, never confirmed;
  challenge class; root cause with evidence) and proposes only allowed, non-circumventing
  remedies. It is diagnostic only.

It does **not** solve CAPTCHAs, bypass challenges, rotate proxies or fingerprints, replay cookies,
or claim to be a Cloudflare-verified bot. A challenge or refusal stops retrieval for that origin
and is reported.

## 2. Architecture

Hexagonal, dependencies inward only, checked by four `import-linter` contracts:

```
domain  ←  application  ←  infrastructure
                       ←  interfaces (FastAPI API, CLI, Jinja2 + HTMX dashboard)
```

- `domain/` is pure (no I/O). `application/` holds use cases and ports. `infrastructure/` holds
  the adapters: retrieval, persistence (SQLAlchemy + Alembic, SQLite by default), discovery,
  history, reporting. `config.py` is the only reader of environment variables.
- Status is multi-axis: `RetrievalStatus`, `EffectivePolicyStatus`, `ContentValidity`,
  `ProviderName`, `ChallengeClass`, and others. They are never collapsed into one field.
- Raw evidence is stored content-addressed (SHA-256), capped at 512 KiB with a `truncated` flag,
  and re-analysed from storage without refetching.

Details: `docs/ARCHITECTURE.md` and the ADRs in `docs/adr/`.

## 3. Prerequisites

Python 3.12 and uv. For the two browser methods, also a Playwright Chromium and a Camoufox build.
Without them the tool still works: those methods are skipped and the reason is recorded.
Verified on Windows 11 only; Linux and macOS are unverified. See `docs/SETUP.md`.

## 4. Installation

```powershell
uv sync --all-extras
Copy-Item .env.example .env        # set your own contact URL in the User-Agent; never commit .env
uv run alembic upgrade head
uv run robots-intel adapters       # which retrieval rungs are usable on this machine
```

## 5. Starting the dashboard

```powershell
uv run robots-intel serve
```

Open `http://127.0.0.1:8000/dashboard`. The server binds loopback by default and has no `--host`
flag. A non-loopback bind needs `server.allow_remote_bind=true` and `server.api_key`, otherwise it
refuses to start. `GET /healthz` and `GET /readyz` report liveness and readiness.

## 6. Command-line usage

```powershell
uv run robots-intel analyse https://example.com --agent Googlebot --path /private/ --output report.json
uv run robots-intel analyse --input origins.txt --profile google
uv run robots-intel version
uv run robots-intel egress         # the egress-region check; changes nothing
```

Exit codes: 0 every origin's rules were read; 1 at least one could not be; 2 no usable input; 3
the configuration was refused. Every command is listed in `docs/COMMANDS.md`.

## 7. Retrieval adapter sequence

Every run walks one fixed ladder: **http → curl_cffi → playwright → camoufox**. All four are on by
default and nothing has to be selected (ADR 0032, ADR 0036). The first method that gets an answer
ends the sequence. A method that is not installed, or will not start, is skipped with its reason.

The ladder escalates only when **no answer arrived**: `TIMEOUT`, `CONNECTION_FAILURE` or
`TLS_FAILURE`. It stops on a challenge, a 403/401 refusal or a 429 rate limit. That rule is one
pure function, `may_escalate` in `domain/status.py`, and no setting turns it off. It holds even when
the refusal arrives with its body cut off. Each rung uses one
fixed, documented profile and an honest User-Agent. The browser rungs abort every request that is
not the target robots.txt. Each attempt is recorded, with why it was invoked, its status, its
timing and its evidence.

To leave a method out, set `ROBOTS_INTEL__RETRIEVAL__ENABLE_<METHOD>=false`. To limit the two
browser methods to named sites, list them in `ROBOTS_INTEL__RETRIEVAL__BROWSER_ALLOWED_HOSTS`. With
no list they may try any public site. Private and internal addresses are refused for every method.

## 8. Upload workflow

On **New analysis** you either paste origins or upload one file: `.txt`, `.csv`, `.xlsx`, `.yaml`,
`.yml` or `.json`, at most `analysis.max_upload_bytes` (10 MiB by default) and
`analysis.max_input_rows` rows.

1. **Upload.** The file is parsed in memory and never written to disk. Only its rows and a
   cleaned file name are kept: directories, control characters and traversal are stripped.
2. **Validation.** A wrong type or MIME is refused with 415, too large or macro-enabled with 413,
   and an empty, non-UTF-8, malformed or cut-off upload with 400. Each refusal has a plain
   reason, and nothing starts.
3. **Review.** Each row is shown as accepted (normalised origin) or rejected (with the reason).
   Nothing has been requested yet.
4. **Start.** A run starts only when you press start. It is queued for the in-process worker.
5. **Progress.** The run page reloads itself while the run is active, and a run can be cancelled.
6. **Results.** Each origin has tabs: groups, allowed and disallowed paths, bot policies,
   sitemaps (listed, never fetched), raw robots.txt, retrieval diagnostics with every attempt,
   warnings, additional origins, history and discovery evidence.
7. **Export.** A report as JSON, CSV (a zip of tables), XLSX or text, from the run's Exports page.

The same validation is available through the API (`POST /api/v1/inputs/upload`, see `docs/api/GUIDE.md`); it validates and starts nothing.
End-to-end tests: `tests/integration/test_dashboard_upload_workflow.py`.

## 9. Analysis workflow

Retrieval, then the lossless parse, then RFC 9309 matching under the chosen profile, then the bot
catalogue verdicts, then anomaly detection. After a failure, the Master Agent diagnosis runs (and
optionally the network probe), followed by discovery and history if they are enabled. Results are
stored and can be re-analysed from storage under a newer parser version without a new request.

### Retrieval status and our crawler's User-Agent match are separate (ADR 0035)

Two questions are answered separately, and neither answer changes the other:

1. **Did we get the robots.txt?** That is the *retrieval status*.
2. **Does any group in it apply to our crawler?** That is the *User-Agent match*.

The match uses the configured `retrieval.user_agent`. Its **product token** is the part before the
first `/`, compared case-insensitively: `MasterAgentCrawler/3.0 (+url)` becomes
`masteragentcrawler`. A group naming that token applies first; otherwise the `*` group;
otherwise nothing. A token that merely starts like ours is not ours, and another crawler's
group is never borrowed.

| What happened | Retrieval | User-Agent match |
|---|---|---|
| HTTP 200, a group names our crawler | retrieved | Matched |
| HTTP 200, no group for us, but a `*` group | retrieved | Matched (\*) |
| HTTP 200, only other crawlers' groups (e.g. Googlebot, Bingbot) | retrieved | No match |
| HTTP 200, empty or whitespace-only file | empty | N/A |
| HTTP 200, only comments and blank lines | retrieved | N/A |
| 404 | not_found | N/A |
| 403 | access_denied | N/A |
| Challenge (`cf-mitigated: challenge`) | challenge_detected | N/A |
| No connection | connection_failure | N/A |

**"Retrieved" with "No match" is a normal result, not a block.** The file was read; none of its
groups is addressed to us, and the other groups still apply to the crawlers they name.

**The Results and Run tables** show these columns:

| Column | What it shows |
|---|---|
| Retrieval | The outcome; the raw retrieval status is in its tooltip |
| HTTP | The status code |
| User-Agent match | The match, as in the table above |
| Allow | Rules that apply to us / Allow lines in the whole file |
| Disallow | Rules that apply to us / Disallow lines in the whole file |
| Sitemaps | Sitemaps declared: listed, never fetched |
| Policy, Provider and the bot verdict | As before |
| Details | A link to the origin |

The origin's **Overview** tab has an "Our crawler" section. It shows the configured User-Agent,
its token, the matched group and line, the rules that apply to us, the whole-file counts and a
plain explanation. The full file, every group and every directive stay on the other tabs.

The API carries the same data: `retrieval_outcome` and `agent` on each origin, and `own_agent`
on its analysis.

Origins stored before this was added show "not recorded" until they are reanalysed
(`POST /api/v1/origins/{id}/reanalyse`, which uses the stored bytes and makes no new request).
JSON, CSV and XLSX exports and the CLI report do not include the match yet
(`docs/LIMITATIONS.md` §2.47).

## 10. Configuration

All settings are in `.env.example`, as `ROBOTS_INTEL__<SECTION>__<NAME>`: `retrieval`, `database`,
`server`, `discovery`, `history`, `observability`, `analysis`, `diagnostics` and `egress`. Secrets
(the API key, IP-intelligence tokens) are commented out there and must be supplied by you. Third-party
evidence and archive history are off by default.

## 11. Testing

```powershell
uv run pytest                                  # default suite (live, browser, camoufox deselected)
uv run pytest -m nocrawl                       # scope harness
uv run pytest -m "nocrawl and browser"         # with a real Chromium
uv run pytest -m "nocrawl and camoufox" -rs    # with Camoufox; skips are reported, never silent
uv run pytest --cov --cov-fail-under=85
uv run coverage report --include="*/domain/robots/*" --fail-under=95
uv run ruff check .; uv run ruff format --check .; uv run mypy --strict src tests scripts benchmarks; uv run lint-imports
```

Tests use loopback fixture servers and scratch databases only. The dashboard E2E test writes its
screenshots to a new `var/screenshots/e2e-<time>-<id>/` each run. The latest set is in
`docs/screenshots/`.

## 12. Security limitations

- Loopback by default. Remote access needs an explicit opt-in and an API key, and it has never
  been tested on a network.
- One process: the job worker runs inside the API process (issue 39). It is not horizontally
  scalable.
- The default User-Agent carries a placeholder contact URL. Replace it before any live run.
- The bot is **not** Cloudflare-verified. Provider identification is never stronger than
  "indicated".
- Provider IP-range attribution is not implemented (issue 6).
- The dashboard shows local paths (for example, a browser executable) to the local operator. The
  public API redacts them.
- Full list: `docs/LIMITATIONS.md`. Security summary: `docs/reports/SECURITY_SUMMARY.md`.

## 13. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `/readyz` 503 "no alembic_version row" | Run `uv run alembic upgrade head`. |
| `serve` refuses to start on a non-loopback host | Intended. Set `server.allow_remote_bind=true` and `server.api_key`, or use `127.0.0.1`. |
| Configuration refused, exit code 3 | A browser-like User-Agent or an invalid setting. The message names the setting. |
| A rung is "not usable" in `robots-intel adapters` | Its package or browser is missing. Install the browser yourself. Inside the Claude desktop app, set `ROBOTS_INTEL__RETRIEVAL__CAMOUFOX_EXECUTABLE` to Camoufox's real path (ADR 0031). |
| `challenge_detected` / `access_denied` / `rate_limited` | The origin refused. The run stops by design. Read the Retrieval diagnostics tab. The remedy is the site owner's allow-listing, not a different client. |
| Upload refused | The page states why: type, size, encoding, emptiness, or a cut-off upload. |
| SQLite "database is locked" | Another process holds the file. See `docs/WINDOWS.md`. |

More: `docs/WINDOWS.md`, `docs/COMMANDS.md`, `docs/api/GUIDE.md`.
