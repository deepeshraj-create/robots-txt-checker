# Final Project Completion Report — Robots.txt Intelligence Platform

Date: 2026-12-11. Repository HEAD `3ebb710` (branch `master`); all work since then is **uncommitted
and unstaged**, by the owner's instruction. This report sums up the project's state. It replaces
nothing: the historical reports, ADRs and checkpoints stay as they are.

Status words used below:

- **Complete**: implemented and proven by a command run on 2026-12-11 (section 9).
- **Partial**: implemented, but part of it is proven only by unit tests or fixtures.
- **Blocked**: needs something only the owner can provide (an account, a domain, approval).

## 1. Original objective

The objective was to rebuild the legacy Node tools as one Python system that does two things:

1. **Retrieves and analyses robots.txt only.** It has a lossless parser and an RFC 9309 matcher.
   It also covers the bot catalogue, anomalies, HTTP/WWW variants, evidence-based discovery of
   additional hosts, archive history and path evaluation.
2. **Explains why a retrieval failed**, through the Cloudflare Master Agent. The agent reports
   the provider, the challenge class and the root cause, each with its evidence. It is a
   diagnostic tool, never a bypass.

It must never crawl, never fetch sitemaps and never work around a refusal (`CLAUDE.md`).

## 2. Final architecture (complete)

The code is hexagonal: `domain ← application ← infrastructure / interfaces`.

- Four import-linter contracts enforce the layering, and all four are kept.
- `config.py` is the only module that reads the environment.
- The interfaces are a FastAPI API (`/api/v1`, OpenAPI committed), a CLI (`robots-intel`) and a
  Jinja2 + HTMX dashboard (`/dashboard`).
- Storage is SQLAlchemy + Alembic, with immutable evidence keyed by SHA-256.
- A job worker runs inside the API process.
- See `docs/ARCHITECTURE.md` and ADRs 0001–0034.

## 3. Retrieval adapter sequence (complete)

The ladder runs `http → curl_cffi → playwright → camoufox` (ADR 0009, ADR 0032).

- Each rung runs only if it is enabled (`retrieval.enable_*`) and usable on this machine.
  Rungs that are absent or disabled are listed as skipped, each with its reason. They never
  pretend to run.
- The single `AdapterLadder` (`application/use_cases/retrieve_robots.py`) is the only caller.
  `Container` builds it once and uses it for the API, the CLI, the dashboard and queued runs.
- The dashboard has no method selection and no order checkboxes; the tests confirm their
  absence. The ADR 0029 per-run override remains only as a legacy API capability.

## 4. Fallback and stop policies (complete)

The ladder stops at the first answer. Only `may_escalate` (`domain/status.py`) can send it on to
the next rung:

| Outcome | Ladder | Retry |
|---|---|---|
| robots.txt retrieved | stops | not needed |
| 404 / 410 | stops (RFC 9309: full allow) | not needed |
| 5xx | stops (RFC 9309: full disallow meanwhile) | a later run |
| 429 | stops | only after Retry-After, in a later run, at the polite rate |
| 401 / 403 | stops | none; only the site owner can change it |
| challenge / CAPTCHA (`cf-mitigated: challenge` at any status) | stops | none; nothing is done to pass it |
| invalid content (HTML, oversize, redirect loop) | stops | only if the owner changes /robots.txt |
| timeout, connection failure, TLS failure | **next rung** | a later run |
| DNS failure | stops (every client resolves the same) | a later run |
| policy refused (SSRF, scope) | nothing is sent | none |

For each final status, `domain/diagnostics/outcome.py` gives the explanation shown on the
dashboard. It says whether the outcome is a restriction or a technical fault, whether a
fallback was permitted (exactly what `may_escalate` returns), the retry terms, and whether the
owner must act.

Each attempt records:

- the adapter;
- the invocation reason, which is derived from the order and `may_escalate`, so an
  unexpected one is shown as "Unexpected";
- when it started and how long it took;
- its status, HTTP status, User-Agent and profile.

## 5. Cloudflare diagnostic behaviour (complete)

- **Classification only.** The Master Agent classifies the provider (at most `INDICATED`,
  never `CONFIRMED`), the challenge class and the root cause, each from recorded evidence.
- **Recovery plans** draw only from `ALLOWED_METHODS`. Their texts are checked against the
  refused vocabulary.
- **The probe** (DNS, TCP and TLS, with zero application bytes) runs only after a status that
  means no answer arrived.
- **Ambient proxy variables** are ignored by every client (ADR 0033).
- **Never built:** CAPTCHA solving, challenge-token or cookie replay, User-Agent or fingerprint
  rotation, proxy rotation, or any escalation past a challenge. The challenge-escalation
  request was refused twice; the reasons are recorded in ADR 0032.

## 6. Browser configuration (complete; one environment caveat)

Both browser rungs (ADR 0031, ADR 0034):

- **Never download or delete a build.** `pkgman.camoufox_path` is never called.
  `multiversion.get_active_path` is read-only, and `executable_path` is always passed.
- **Respect `retrieval.camoufox_executable`.** Playwright uses `PLAYWRIGHT_BROWSERS_PATH`.
- **Launch settings:**
  - headless, or visible for local diagnosis (`retrieval.browser_headless`);
  - a launch timeout (`browser_launch_timeout_seconds`, 30 s);
  - after a failed launch, the same failure is reported for `browser_launch_retry_seconds`
    (300 s) instead of launching again.
- **Report a launch failure clearly.** Inside the desktop app the report carries a hint naming
  the real path, and the browser is released after a failed launch.
- **Opt-in diagnostics** (`browser_diagnostics_dir`, absolute):
  - one screenshot plus a JSON summary per answered browser attempt;
  - files are opened exclusively, so existing evidence is never overwritten;
  - each step is capped at 5 s;
  - a failure is logged and never changes the result;
  - capturing requests nothing more;
  - files are never rotated or deleted by the platform: the operator removes them.
- **Stay on a leash.** Every request other than the target robots.txt is aborted.

The caveat: inside the MSIX desktop app, browsers launch only by their real
package-store path. The review launch script (section 11) now finds that path by itself, using
process-scoped settings only.

## 7. Dashboard behaviour (complete)

- **Binding.** It listens on `127.0.0.1:8000` only. A remote bind needs `allow_remote_bind`
  and an API key (issue 46).
- **Security.** CSRF double-submit, `Referrer-Policy: same-origin`, and HTMX vendored with SRI.
- **New run.** Explains automatic retrieval and offers no adapter controls.
- **Retrieval tab.** Shows an overview, a guidance panel (restriction or technical, fallback
  permitted, retry terms, owner action) and the attempt table with "Why invoked" and "Started".
- **System page.** Shows database, worker, Master Agent, ladder order, egress, startup
  warnings, the adapter table and an on-demand browser health check.
  - **New 2026-12-11:** a *Browser configuration* panel showing display mode, launch timeout,
    the wait after a failed launch, the Camoufox build source, and diagnostics (on or off,
    location, size, and that files are never deleted).
- **Health endpoints.** `/healthz` reports liveness. `/readyz` reports the database, schema
  head, worker and startup warnings, including the placeholder User-Agent.
- **New 2026-12-11:** `GET /api/v1/adapters` redacts local filesystem paths from adapter reasons
  (launch errors name absolute paths). The dashboard is the operator's own loopback console, so
  it keeps the paths there.

## 8. Security protections (complete)

All of these are in place and tested:

- SSRF guard at every redirect hop, with DNS pinning and IP validation;
- a redirect limit of 5, staying within robots.txt scope;
- browser host allow-list (`retrieval.browser_allowed_hosts`; while it is empty, Camoufox
  serves loopback only);
- size cap of 512 KiB, with a `truncated` flag;
- per-host rate limit (≤ 1 request/s) with Retry-After honoured;
- circuit breaker on the queued path;
- API key and remote-bind rule;
- TLS verification is always on;
- an honest, fixed User-Agent across all four rungs. The validator refuses a browser-like
  User-Agent, and the Camoufox leash forces it (issue 35).

`tests/nocrawl` checks every adapter against bait homepages, product and login pages, and
sitemaps.

## 9. Test results (2026-12-11)

All of these were run on 2026-12-11 after the final code change. Every test used local fixtures
and loopback only.

| Check | Command | Result |
|---|---|---|
| Lint, format | `ruff check .`, `ruff format --check .` | clean (367 files) |
| Types | `mypy --strict src tests scripts benchmarks` | no issues (294 files) |
| Layering | `lint-imports` | 4 kept, 0 broken |
| OpenAPI | `scripts/export_openapi.py --check` | up to date (no API schema change) |
| Security lint | `bandit -c pyproject.toml -r src` | exit 0 |
| Full suite and coverage | `pytest --cov --cov-fail-under=85` | **3832 passed, 3 skipped**, 98 deselected, 24 subtests; **94.52%** |
| Parser coverage | `coverage report --include="*/domain/robots/*" --fail-under=95` | 97.95% |
| No-crawl harness | `pytest -m nocrawl` | 647 passed, 2 skipped |
| No-crawl + real Chromium | `pytest -m "nocrawl and browser"` | 23 passed, 21 skipped (as before) |
| Real Camoufox | `pytest -m camoufox -rs` (ordinary PowerShell tab, real path set) | **30 passed, 0 skipped** |

How these compare with the baseline:

- **Full suite.** Before: 3824 passed, 3 skipped, 94.51%. Now: 3832 passed (+8, the new
  `test_browser_operations.py`), 94.52%. There is no regression.
- **Camoufox.** The earlier "9 passed" figure came from a narrower selection. The whole
  `camoufox` marker gave 29 earlier in PROGRESS and gives 30 now.

The first full run had one failure: the no-crawl URL-in-source scan found a literal URL scheme
in a new docstring. The docstring was reworded and the test was left unchanged. The run above is
the one after that fix.

Operational checks (review dashboard, section 11):

- **Endpoints.** `/dashboard`, `/dashboard/new`, `/dashboard/system`, `/healthz` and `/readyz`
  all return 200. `/readyz` reports ready, with three warnings: the placeholder User-Agent,
  `allow_private_addresses` (set for the loopback fixtures) and Camoufox serving loopback only.
- **Binding.** There is one listener, on `127.0.0.1:8000`.
- **Adapters.** `GET /api/v1/adapters` shows all four usable.
- **New-run page.** No adapter controls. Its only checkboxes are discovery, the variants and
  history.
- **Orchestration** (`live_cfcompat.py`, seven loopback cases through the dashboard):
  - success: `http` only;
  - 403 challenge, 200 and 404 with `cf-mitigated: challenge`: `http` stops with
    `challenge_detected`;
  - 404 and 500: `http` stops;
  - connection refused: all four rungs are tried, each with its "Fallback" reason.
  - Only `/robots.txt` was requested.
- **Browser modes** (`browser_modes_check.py`): Chromium and Camoufox, each headless and
  visible.
  - All four gave success and `challenge_detected`, with `/robots.txt` as the only request and
    the honest UA on the wire.
  - Each wrote new diagnostics files, and every earlier file is intact.
  - Visible Chromium failed with `spawn UNKNOWN` until `PLAYWRIGHT_BROWSERS_PATH` named the
    real store. That is the known MSIX case, and the launch script sets it.

## 10. Known limitations

Partial (implemented; proof limited to fixtures or unit tests):

- **Nothing has been run against real websites.** No authorised real-site scope exists. All
  validation used loopback fixtures and recorded cassettes.
- **Some outcomes are proven only by unit tests.** A live 429 run, and a browser fallback that
  returns a file after a lower rung failed, have not been run end to end.
- **Diagnostics are files only.** They are not linked from the database or the dashboard
  (joined by correlation id), and they are never rotated.
- **The launch-failure wait resets on restart.** It is kept per adapter instance.
- **API path redaction is pattern-based.** See LIMITATIONS §2.45.
- **Open issues are unchanged:**
  - issue 6: provider IP ranges;
  - issue 31: bot catalogue unverified;
  - issue 34: Content-Signal `use`;
  - issue 42: curl_cffi gzip oversize;
  - issue 29: live archive run, deferred.
  - See `docs/PROGRESS.md` "Open issues".
- **The Makefile has never been run** (A11 c). `make` is not installed on this host.

Environment:

- **Browser paths inside the desktop app.** Both browsers need their real package-store paths.
  The review launch script supplies them; a plain `robots-intel serve` inside the app does not.
- **Camoufox and real hosts.** While `browser_allowed_hosts` is empty, Camoufox serves loopback
  only. This is deliberate (CF-28).

Housekeeping incident, 2026-12-11:

- The `-m "nocrawl and browser"` run includes the dashboard E2E test, which regenerates 12 PNGs
  in `var/screenshots/` (01–07). Those 12 files, from the 2026-12-10 20:58 UTC run, were
  overwritten with fresh ones from the same test. No copy of that generation exists.
- The previous generation (2026-12-10 05:27 UTC) survives in the review folder's
  `var-screenshots-backup-2026-12-10/`. The other 228 baseline screenshots are unchanged.
- Before the next browser-marker run, copy `var/screenshots` first.

## 11. Deployment and startup

Development (from the repository root):

```powershell
uv sync --all-extras
uv run alembic upgrade head
uv run robots-intel serve        # 127.0.0.1:8000
```

Review dashboard: `<workspace>\robots-dashboard-review-2026-12-10\start_dashboard.ps1`.

- **What it uses.** Its own `review.db` and process-scoped settings only.
- **What it finds.** The existing Camoufox build and `ms-playwright` folder, looking first in
  the desktop app's package store and then in `%LOCALAPPDATA%`. If a build is missing, the
  rung reports itself unusable.
- **What it never does.** It downloads nothing, and it refuses to start a second server if
  port 8000 is taken.

Production: set `ROBOTS_INTEL__RETRIEVAL__USER_AGENT` to a User-Agent whose contact URL is real
(section 12). Keep `allow_private_addresses` off; the validator refuses it in production. Set
`server.api_key` before any non-loopback bind. See `docs/COMMANDS.md` and `.env.example`.

## 12. Owner actions and external dependencies (blocked)

Each item below needs something only the owner can provide. None of it was simulated.

1. **A real contact URL.**
   - No approved, project-owned URL exists in the repository or its documentation, so none was
     invented.
   - Set `ROBOTS_INTEL__RETRIEVAL__USER_AGENT` to
     `RobotsIntelligenceBot/1.0 (+https://<owned-domain>/<bot-page>)`.
   - The page should describe the bot, its robots.txt-only scope and a contact address.
   - The validator keeps the UA honest. `/readyz` and the System page warn until this is done.
2. **Cloudflare Verified Bots** (ADR 0033 §Verified Bots). Not verified. It needs one of:
   - **Web Bot Auth:** an Ed25519 key, a JWKS at `/.well-known/http-message-signatures-directory`
     on the owned domain, and request signing. Signing would be a new adapter feature, which
     needs an ADR and the owner's key.
   - **IP validation:** a published static egress used only by this bot, or PTR records under
     the owned domain.

   Either route also needs submission through an organisation's Cloudflare dashboard. No keys,
   DNS records or registrations were created.
3. **Approval and scope for any real-website validation.**
4. **Commits.** All work is uncommitted (114 entries, 0 staged). Splitting and committing are
   for the owner to instruct.
5. **Optionally, a repo `.env`** carrying the browser path settings for runs outside the
   launch script. The owner decides.

## Final Preservation and Release Readiness — 2026-12-11

**Integrity verification** (read-only, 2026-12-11):

- Branch `master`, HEAD `3ebb710`, 0 staged.
- Protected hashes are unchanged: `var/robots_intel.db` `d405fbc2`, `var/dashboard_test.db`
  `351ebded`, `docs/ISSUE_6_PROVIDER_RANGE_DESIGN.md` `2b9ebe27`.
- Counts and sizes match the baseline:

| Item | Files | Bytes |
|---|---|---|
| Archives | 407 | 2,637,551,187 |
| `var/bench` | 464 | 23,406,801,760 |
| Camoufox store | 2246 | 2,712,720,505 |
| Playwright store | 1216 | 1,487,660,619 |

- The dashboard was healthy on 127.0.0.1:8000 and was left running.
- No test or development job was running.
- Static checks re-run for this task were clean: ruff, format, mypy (294 files), 4 contracts,
  OpenAPI. **No test suite was re-run**; the test figures in §9 are from the completion pass
  earlier on 2026-12-11.

**Safety backup:** `<backup-root>\robots-intelligence-platform_2026-12-11T063702Z\`.

- **Contents:** the repository working tree with `.git`, the 70 modified and 44 untracked
  files, `var/` databases and screenshots, and the review folder. The live `review.db` was
  copied by SQLite online backup.
- **Size:** 3089 files, 55,828,581 bytes.
- **Manifest:** `MANIFEST.json` (relative path, size, SHA-256, source SHA-256, timestamp,
  excluded directories with reasons) and `MANIFEST.sha256`. `README.txt` gives the restore
  steps.
- **Excluded, all reproducible:**
  - `.venv`, rebuilt from `uv.lock`;
  - tool caches and `__pycache__`;
  - `var/bench`, 23.4 GB of benchmark output, inventoried in `bench_inventory.tsv` and left
    in place.
- **Verification:** `verify_backup.py` re-hashed every file. The result was 3089 files, 0
  mismatched, 0 extra, 0 missing (`VERIFY.txt`).
  - The copied repository passes `git fsck` and shows the same 114 entries.
  - The copied databases keep their hashes, and the `review.db` copy passes `integrity_check`.
  - The verifying `git status` refreshed the copy's `.git/index` stat cache; this is recorded
    in the manifest.
- **Taken before this task's edits.** These later changes are not in it:
  - the E2E screenshot change;
  - the 4 new documents;
  - the edits to COMMANDS, LIMITATIONS, CLAUDE.md, ARCHITECTURE, PROGRESS, this report and
    the checkpoint.

  They are in the delta backup listed in the checkpoint handover.

**Screenshots:** `docs/reports/SCREENSHOT_PRESERVATION_2026-12-11.md`.

- The older set in `var-screenshots-backup-2026-12-10` (31 PNGs) is verified, hashed and
  byte-identical to its copy in the safety backup.
- The E2E test now writes each session's captures to a new
  `var/screenshots/e2e-<time>-<id>/` and refuses to overwrite. It is not yet exercised by a
  run.

**Git state:**

- 119 entries: 71 modified, 48 untracked, 0 staged.
- No commit, push, stage, reset or clean was made.

**Release blockers** (`docs/reports/RELEASE_READINESS_2026-12-11.md` §3):

1. the placeholder contact URL;
2. nothing committed, and CI never run (no remote);
3. issue 42, curl_cffi gzip `oversize`;
4. issues 47 and 48, release content;
5. no authorised real-site validation;
6. Stage 10 acceptance, and Stage 11 S11-5 to S11-9 open.

**Verdict:** not ready for a production release. It is ready for a loopback review deployment.

**External dependencies:**

- Verified Bots: `docs/VERIFIED_BOTS_REQUIREMENTS.md`. Not verified; nothing simulated.
- A real-site scope: `docs/REAL_SITE_TESTING_PROCEDURE.md`.
- An owned domain for the UA.
- A git remote for CI.

**Proposed commit sequence:** 11 groups, in `docs/reports/RELEASE_READINESS_2026-12-11.md` §6.
None was executed.

**Resuming:**

1. Check `git status` (119 entries, 0 staged), `git log -1` (`3ebb710`), the three hashes, and
   `/readyz`.
2. Run `python -I verify_backup.py <backup>` from the backup folder to confirm it still reads.
3. Take the owner's decisions on the blockers above.
4. Only on instruction, commit in the proposed sequence, running the full gate before each
   commit. Before any browser-marker run, confirm the new per-session screenshot directory
   behaves as documented.

## Final End-to-End Completion — 2026-12-11 (later)

Superseding notes. The details are in `docs/FINAL_VALIDATION_REPORT.md`.

- **Fixed (uncommitted):**
  - Issue 42 is fixed, with fixture tests on both HTTP rungs.
  - An interrupted dashboard upload is refused.
- **Closed:**
  - Issue 46 has socket-level tests.
  - Issue 47 is redacted.
  - Issue 48 has a proposal and awaits the owner.
- **Stage 11:**
  - Screenshot isolation was verified by real browser runs.
  - S11-5, S11-6 and S11-9 are done, and `docs/SETUP.md` and the README are written.
  - S11-7 and S11-8 are blocked on commit approval and issue 48.
- **Test results:**
  - Full suite: 3893 passed, 3 skipped, 94.56%. Parser 97.95%.
  - No-crawl suite: 647 passed, 2 skipped.
  - Real Camoufox: 30 passed.
- **Verdict:** ready for controlled manual testing; not ready for release.

