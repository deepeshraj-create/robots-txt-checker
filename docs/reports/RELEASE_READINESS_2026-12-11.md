# Release-Readiness Assessment — 2026-12-11

Scope: the working tree at HEAD `3ebb710` (branch `master`) plus 114 uncommitted entries
(70 modified, 44 untracked, 0 staged).

How this was assessed:

- The code, documentation and test code were read.
- Static checks were run (ruff, ruff format, mypy, lint-imports, the OpenAPI check).
- **No test suite was re-run for this assessment**, as the task required. Test figures below
  come from the 2026-12-11 completion pass and are cited as such.

**Verdict: not ready for a production release.** The platform is functionally complete and
verified on loopback fixtures. Release needs owner decisions and infrastructure that do not
exist yet (section 3). It is ready for an internal, loopback-only review deployment, which is
how it runs today.

> **Update, final end-to-end completion (later on 2026-12-11).** Since this assessment was written:
>
> - **Issue 42 is fixed** (uncommitted). Blocker 3 is closed, pending review.
> - **Issue 47 is resolved** by redaction. **Issue 48** has a proposed classification in
>   `docs/RELEASE_DOCUMENT_INVENTORY.md`, and the decision is still the owner's.
> - **The screenshot fix has been verified** by a real browser run.
> - **The upload workflow has end-to-end tests**, and an interrupted upload is now refused.
> - **`docs/SETUP.md`, the README and `docs/screenshots/` have been written.**
>
> The verdict is unchanged: not ready for production release. The current evidence is in
> `docs/FINAL_VALIDATION_REPORT.md`, and commit 12 below holds the new work.

## 1. Evidence used

| Item | Source | Result |
|---|---|---|
| Full suite + coverage | completion pass, 2026-12-11 (`docs/FINAL_PROJECT_COMPLETION_REPORT.md` §9) | 3832 passed, 3 skipped; 94.52%; parser 97.95% |
| No-crawl harness | same | 647 passed, 2 skipped; with real Chromium 23 passed, 21 skipped |
| Real Camoufox | same | 30 passed, 0 skipped |
| Static checks | re-run 2026-12-11 for this assessment (section 5) | clean |
| Loopback orchestration through the dashboard | same pass, `live_cfcompat.py` | 7 of 7 cases correct |

## 2. Review checklist

| Area | State | Notes |
|---|---|---|
| Automatic four-adapter ladder (`http → curl_cffi → playwright → camoufox`) | ready | One `AdapterLadder` built by `Container` serves the API, the CLI, the dashboard and queued runs. There are no manual controls; the ADR 0029 per-run override survives as API-only. |
| Standard HTTP, curl_cffi | ready | Issue 42 is fixed (2026-12-11, uncommitted). Both rungs cap the decoded body. An undecodable body is `invalid_content` and does not escalate (`tests/integration/test_compressed_bodies.py`). The adapter benchmark has not been re-run. |
| Playwright, Camoufox | ready on this host | Inside the MSIX desktop app they need their real-path settings (launch script). Camoufox serves loopback only until `browser_allowed_hosts` is set (CF-28). |
| Challenge detection and stop | ready | `cf-mitigated: challenge` is honoured at any status. `may_escalate` permits only TIMEOUT, CONNECTION_FAILURE and TLS_FAILURE. Challenge, 401/403 and 429 stop the ladder. |
| SSRF, DNS and IP | ready | Resolve once, pin, re-check every hop. Private, loopback, link-local, CGNAT, multicast, ULA and metadata ranges are covered, including mapped and odd literal forms. `allow_private_addresses` is refused in production. |
| Redirects | ready | At most 5 hops, each checked by policy and the SSRF guard, staying within robots.txt scope. |
| Rate limiting and circuit breaker | ready for one process | ≤ 1 request/s per host and Retry-After are honoured. The breaker is fed on the queued path only (issue 26). State is per process (issue 39), so deploy one worker process. |
| Dashboard and API security | ready for loopback | Loopback bind by default. A remote bind needs `allow_remote_bind` and an API key, enforced on the real socket (issue 46). CSRF double-submit and SRI-pinned HTMX are in place. The API redacts local paths. |
| Browser configuration | ready | No downloads or deletions. An explicit executable is always used. Launch timeout, the wait after a failed launch, headless or visible, and opt-in diagnostics. |
| Diagnostic logging | ready | `retrieval_answered` and `retrieval_failed` carry the adapter, UA, status and `cf-ray`/`cf-mitigated`. Cookie values are redacted. Diagnostics files are never rotated (§2.44). |
| Documentation and startup | ready | CLAUDE.md, ARCHITECTURE, COMMANDS, API GUIDE, ADRs 0001–0034 and the final report. The review launch script locates the existing browsers itself. |
| Configuration consistency | ready | `config.py` is the only environment reader. `.env.example` documents every setting (checked by `test_env_template`). `/readyz` reports startup warnings. |
| Test evidence | partial | Fixtures and cassettes only. No real-site run, and no CI run (no remote: issues 12, 21). |

## 3. Release blockers

Each needs an owner decision or owner infrastructure:

1. **Placeholder contact URL.** The default UA names `example.invalid`. No approved,
   project-owned URL exists in the repository or its documentation, so none was set.
   `/readyz` and the System page warn about it. *Owner:* publish a bot page on an owned
   domain and set `ROBOTS_INTEL__RETRIEVAL__USER_AGENT`.
2. **Nothing is committed and CI has never run.** All of ADRs 0028–0034 and the
   Stage 11 work are uncommitted. There is no git remote, so `.github/workflows/ci.yml` has
   never executed (issues 12, 21). *Owner:* approve the commit sequence (section 6), and add
   a remote if CI is wanted.
3. ~~**Issue 42, curl_cffi gzip `oversize`.**~~ **Fixed 2026-12-11, uncommitted.** It goes into
   the commit sequence as commit 12 and needs review with the rest.
4. **Release content decisions.**
   - Issue 47: a committed review record contains a Windows profile path. *Redacted 2026-12-11.*
   - Issue 48: which session documents ship. *A proposal is in
     `docs/RELEASE_DOCUMENT_INVENTORY.md`.*

   *Owner:* accept the redaction, and decide issue 48.
5. **No authorised real-site validation.** Every result is from loopback fixtures or
   recorded cassettes. *Owner:* approve a scope with
   `docs/REAL_SITE_TESTING_PROCEDURE.md`.
6. **Open stage acceptance.**
   - Stage 10 still awaits formal acceptance.
   - Stage 11 items S11-5 to S11-9. As of 2026-12-11:
     - S11-5 (screenshots) is done: `docs/screenshots/`.
     - S11-6 (the LIMITATIONS pass) is done.
     - S11-7 (clean clone) and S11-8 (release ZIP) are blocked on commits and issue 48.
     - S11-9 (the ledger) is in `docs/FINAL_VALIDATION_REPORT.md` §2.

Not blockers for a single-process deployment, but known:

- issues 26, 27, 39: breaker and limiter scope;
- issue 28: an intermittent aiosqlite thread exception, mitigated by a guard;
- issue 45: how a 404 is counted in a run's tally;
- issue 31: the bot catalogue is unverified;
- issue 34: Content-Signal `use` is not parsed;
- issue 6: provider IP ranges;
- issue 29: no live archive run;
- the Makefile has never been executed.

## 4. External dependencies

- **Cloudflare Verified Bots:** see `docs/VERIFIED_BOTS_REQUIREMENTS.md`. Not verified, and
  nothing was simulated.
- **Real-site testing:** needs an owner-approved scope.
- **Production hosting:** a static egress, if IP validation is chosen for Verified Bots. Also
  an API key and TLS termination for any non-loopback bind.

## 5. Static checks run for this assessment (2026-12-11)

These are read-only and modify no data:

- `ruff check .`
- `ruff format --check .`
- `mypy --strict src tests scripts benchmarks`
- `lint-imports`
- `python scripts/export_openapi.py --check`

Results are recorded in `docs/PROGRESS.md` under "Final Preservation and Release Readiness —
2026-12-11".

## 6. Proposed commit sequence — three commits (owner's choice, 2026-12-11)

**Not executed. Nothing is staged.** This replaces the 15-commit plan. A review found that plan's
shared-file hunk map was incomplete: about 25 files carried hunks for commits it did not list,
and two single hunks mixed two features. The owner chose three commits. Built from
`git status --porcelain --untracked-files=all` on HEAD `3ebb710`: 150 entries.

| Group | Entries |
|---|---|
| Commit 1 | 87 whole files, plus the pre-ADR 0035 version of 13 split files |
| Commit 2 | 8 whole files, plus the final version of the same 13 split files |
| Commit 3 | 39 files: 27 documents and 12 PNGs |
| Held back | 3 files |

Every entry is assigned exactly once; the split files are the only ones that appear in two
commits.

### How the split was made (no hand-edited hunks)

The pre-audit backup `<backup-root>\robots-intelligence-platform_2026-12-11T063702Z`
(with its delta `..._delta_2026-12-11T064330Z`) was taken after all the pre-ADR 0035 work and
before any ADR 0035 change. Every split file except `docs/api/openapi.json` differs from its
backup copy **only** by ADR 0035 lines; this was checked file by file with `diff -u`. So:

- **Commit 1 takes each split file's backup copy byte for byte.**
- **`docs/api/openapi.json` is regenerated** for commit 1 with `scripts/export_openapi.py`. The
  result, SHA-256 `454c209c…`, equals the backup copy with LF line endings.
- **Commit 2 takes the current working-tree version of each split file**, which is the backup
  copy plus the ADR 0035 lines.

Staging, once approved, is non-interactive and exact. For commit 1:

```
git add <the 87 whole files>
git update-index --add --cacheinfo 100644,$(git hash-object -w <pre-file>),<path>   # each split file
```

`<pre-file>` is the backup copy, or the regenerated `openapi.json`. Commits 2 and 3 are plain
`git add` of their listed files: the split files go to their working-tree version. Every
message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

### Commit 1 — `feat: Stage 11 retrieval, diagnostics, dashboard and security work (ADRs 0028-0034, issues 42, 46, 47)`

Message body: automatic four-adapter retrieval (ADR 0032); Cloudflare compatibility and outcome
diagnostics (ADR 0033); Camoufox executable path and browser rung capabilities (ADRs 0031,
0034); dashboard read model and cross-run pages (ADR 0028); per-run methods, queued discovery
and migration `b7e3c1d9a2f4` (ADR 0029); egress-region check (ADR 0030); loopback bind enforced
on the real socket (issue 46); decoded-body cap (issue 42); interrupted-upload refusal;
isolated E2E screenshots; and their tests. `docs/api/GUIDE.md` is included because
`tests/unit/test_api_guide.py` reads it.

Whole files (87):

- M `.env.example`
- M `Makefile`
- A `docs/api/GUIDE.md`
- A `migrations/versions/b7e3c1d9a2f4_origin_skipped_adapters.py`
- M `scripts/export_openapi.py`
- M `scripts/smoke_check.py`
- A `src/robots_intel/application/ports/interfaces.py`
- M `src/robots_intel/application/ports/jobs.py`
- A `src/robots_intel/application/use_cases/check_egress.py`
- M `src/robots_intel/application/use_cases/queued_run.py`
- M `src/robots_intel/application/use_cases/run_control.py`
- M `src/robots_intel/config.py`
- M `src/robots_intel/domain/diagnostics/challenges.py`
- A `src/robots_intel/domain/diagnostics/outcome.py`
- A `src/robots_intel/domain/egress.py`
- M `src/robots_intel/domain/errors.py`
- M `src/robots_intel/infrastructure/discovery/client.py`
- A `src/robots_intel/infrastructure/network/interfaces.py`
- M `src/robots_intel/infrastructure/network/ip_intel.py`
- M `src/robots_intel/infrastructure/network/probe.py`
- M `src/robots_intel/infrastructure/persistence/jobs.py`
- M `src/robots_intel/infrastructure/reporting/exports.py`
- M `src/robots_intel/infrastructure/retrieval/browser.py`
- M `src/robots_intel/infrastructure/retrieval/camoufox.py`
- M `src/robots_intel/infrastructure/retrieval/curl.py`
- M `src/robots_intel/infrastructure/retrieval/evidence.py`
- M `src/robots_intel/infrastructure/retrieval/http.py`
- M `src/robots_intel/interfaces/api/app.py`
- M `src/robots_intel/interfaces/api/errors.py`
- M `src/robots_intel/interfaces/api/middleware.py`
- M `src/robots_intel/interfaces/cli/main.py`
- M `src/robots_intel/interfaces/composition.py`
- M `src/robots_intel/interfaces/dashboard/routes.py`
- A `src/robots_intel/interfaces/dashboard/templates/_origin_summary.html`
- A `src/robots_intel/interfaces/dashboard/templates/_panel.html`
- M `src/robots_intel/interfaces/dashboard/templates/_progress.html`
- A `src/robots_intel/interfaces/dashboard/templates/_status.html`
- M `src/robots_intel/interfaces/dashboard/templates/base.html`
- A `src/robots_intel/interfaces/dashboard/templates/bots.html`
- A `src/robots_intel/interfaces/dashboard/templates/diagnostics.html`
- M `src/robots_intel/interfaces/dashboard/templates/error.html`
- M `src/robots_intel/interfaces/dashboard/templates/exports.html`
- M `src/robots_intel/interfaces/dashboard/templates/login.html`
- M `src/robots_intel/interfaces/dashboard/templates/new.html`
- M `src/robots_intel/interfaces/dashboard/templates/origin.html`
- M `src/robots_intel/interfaces/dashboard/templates/overview.html`
- A `src/robots_intel/interfaces/dashboard/templates/reports.html`
- M `src/robots_intel/interfaces/dashboard/templates/review.html`
- A `src/robots_intel/interfaces/dashboard/templates/runs.html`
- A `src/robots_intel/interfaces/dashboard/templates/settings.html`
- M `src/robots_intel/interfaces/dashboard/templates/system.html`
- M `src/robots_intel/interfaces/dashboard/templates/tabs/retrieval.html`
- M `src/robots_intel/interfaces/dashboard/views.py`
- M `tasks.ps1`
- M `tests/benchmarks/test_task_parity.py`
- M `tests/conftest.py`
- A `tests/e2e/screenshots.py`
- M `tests/e2e/test_dashboard_browser.py`
- M `tests/integration/test_api_fuzz.py`
- M `tests/integration/test_api_runs.py`
- A `tests/integration/test_browser_capabilities.py`
- A `tests/integration/test_browser_operations.py`
- M `tests/integration/test_browser_policy.py`
- M `tests/integration/test_camoufox_adapter.py`
- A `tests/integration/test_compressed_bodies.py`
- M `tests/integration/test_dashboard.py`
- M `tests/integration/test_dashboard_htmx.py`
- A `tests/integration/test_dashboard_insights.py`
- A `tests/integration/test_dashboard_upload_workflow.py`
- M `tests/integration/test_job_queue.py`
- M `tests/integration/test_network_probe.py`
- A `tests/integration/test_no_ambient_proxy.py`
- M `tests/integration/test_operational_routes.py`
- M `tests/integration/test_queued_run.py`
- A `tests/integration/test_remote_access_guard.py`
- A `tests/integration/test_serve_socket.py`
- M `tests/nocrawl/test_per_adapter_scope.py`
- M `tests/unit/test_api_contract.py`
- A `tests/unit/test_api_guide.py`
- A `tests/unit/test_browser_shutdown.py`
- A `tests/unit/test_cli_egress.py`
- A `tests/unit/test_cli_serve.py`
- A `tests/unit/test_e2e_screenshots.py`
- A `tests/unit/test_egress.py`
- A `tests/unit/test_outcome_classification.py`
- A `tests/unit/test_outcome_guidance.py`
- M `tests/unit/test_run_control.py`

Split files, pre-ADR 0035 version (13):

- M `docs/api/openapi.json`
- M `src/robots_intel/application/ports/repositories.py`
- M `src/robots_intel/application/use_cases/analyse_origin.py`
- M `src/robots_intel/application/use_cases/analyse_run.py`
- M `src/robots_intel/infrastructure/persistence/repositories.py`
- A `src/robots_intel/infrastructure/persistence/statistics.py`
- M `src/robots_intel/infrastructure/persistence/tables.py`
- M `src/robots_intel/interfaces/api/presenters.py`
- M `src/robots_intel/interfaces/api/schemas.py`
- M `src/robots_intel/interfaces/dashboard/static/app.css`
- A `src/robots_intel/interfaces/dashboard/templates/results.html`
- M `src/robots_intel/interfaces/dashboard/templates/run.html`
- M `tests/integration/test_migrations.py`

### Commit 2 — `feat(analysis): our crawler's User-Agent match, separate from retrieval (ADR 0035)`

Message body: matches the configured User-Agent's product token against the file
(`domain/robots/identity.py`) and stores it beside the retrieval status, never in place of it.
Covers migration `c4d2e8f1a6b3`, the repository, the read model, the API (`retrieval_outcome`,
`agent`, `own_agent`), and the dashboard Results/Run columns and the Overview "Our crawler"
section. Includes unit and loopback integration tests and the ADR.

Whole files (8):

- A `docs/adr/0035-own-agent-match-separate-from-retrieval.md`
- A `migrations/versions/c4d2e8f1a6b3_origin_agent_summary.py`
- M `src/robots_intel/application/use_cases/reanalyse_origin.py`
- A `src/robots_intel/domain/robots/identity.py`
- A `src/robots_intel/interfaces/dashboard/templates/_agent_cells.html`
- M `src/robots_intel/interfaces/dashboard/templates/tabs/overview.html`
- A `tests/integration/test_agent_match_status.py`
- A `tests/unit/test_own_agent_identity.py`

Split files, final version (the same 13): the ADR 0035 lines on top of commit 1's copies.

### Commit 3 — `docs(stage-11): README, setup, ADRs 0028-0034, architecture, limitations, progress and reports`

Files (27):

- M `CLAUDE.md`
- M `README.md`
- M `docs/ARCHITECTURE.md`
- A `docs/COMMANDS.md`
- A `docs/FINAL_PROJECT_COMPLETION_REPORT.md`
- A `docs/FINAL_VALIDATION_REPORT.md`
- A `docs/ISSUE_46_REMOTE_BIND_PROPOSAL.md`
- M `docs/LIMITATIONS.md`
- M `docs/PROGRESS.md`
- A `docs/REAL_SITE_TESTING_PROCEDURE.md`
- A `docs/REGIONAL_TESTING.md`
- A `docs/RELEASE_DOCUMENT_INVENTORY.md`
- M `docs/REVIEW_GATES_6_7_8.md`
- A `docs/SETUP.md`
- A `docs/VERIFIED_BOTS_REQUIREMENTS.md`
- M `docs/WINDOWS.md`
- M `docs/adr/0005-api-authentication.md`
- A `docs/adr/0028-dashboard-read-model-and-cross-run-pages.md`
- A `docs/adr/0029-per-run-retrieval-methods-and-queued-discovery.md`
- A `docs/adr/0030-egress-region-check.md`
- A `docs/adr/0031-camoufox-executable-path.md`
- A `docs/adr/0032-automatic-retrieval-no-manual-selection.md`
- A `docs/adr/0033-cloudflare-compatibility-own-defects-only.md`
- A `docs/adr/0034-browser-rung-capabilities.md`
- A `docs/reports/RELEASE_READINESS_2026-12-11.md`
- A `docs/reports/SCREENSHOT_PRESERVATION_2026-12-11.md`
- A `docs/screenshots/README.md`

**The 12 dashboard PNGs: approved by the owner on 2026-12-11** for this commit.

- **Recaptured.** `04-run-results.png` and `05-tab-01-overview.png` were recaptured from the
  dashboard with ADR 0035 by the same E2E test (`var/screenshots/e2e-20261211T155614Z-24044-302ff0/`).
  They show the User-Agent match, Allow, Disallow and Sitemaps columns, and the "Our crawler"
  section.
- **Unchanged.** The other ten are the 07:04:47 UTC captures.
- **Content.** All twelve show loopback fixture data only, with no names, local paths or
  secrets.
- **Checksums.** `docs/screenshots/README.md` records the new ones.

- A `docs/screenshots/01-overview.png`
- A `docs/screenshots/02-new-analysis.png`
- A `docs/screenshots/03-review.png`
- A `docs/screenshots/04-run-results.png`
- A `docs/screenshots/05-tab-01-overview.png`
- A `docs/screenshots/05-tab-02-groups.png`
- A `docs/screenshots/05-tab-05-bots.png`
- A `docs/screenshots/05-tab-10-raw.png`
- A `docs/screenshots/05-tab-11-retrieval.png`
- A `docs/screenshots/05-tab-12-warnings.png`
- A `docs/screenshots/06-exports.png`
- A `docs/screenshots/07-system-health.png`

**Held back, never staged:**

- A `docs/ISSUE_6_PROVIDER_RANGE_DESIGN.md`
- A `docs/SESSION_CHECKPOINT_2026-12-09.md`
- A `docs/SESSION_CHECKPOINT_2026-12-10.md`

### Independent validation (scratch worktree, 2026-12-11)

`git worktree add --detach <scratchpad>/wt3 HEAD`; a fresh `uv sync --all-extras --offline`; each
group's files copied in, in order. No staging and no commit in either tree.

| State | Static gate | Tests | Migrations |
|---|---|---|---|
| HEAD + commit 1 | ruff, format, `mypy --strict` (303 files), contracts 4/4, OpenAPI and report schema current, bandit, lock: all clean | `pytest --cov`: 3893 passed, 3 skipped, coverage 94.54%; parser 98% | `alembic upgrade head`: `b7e3c1d9a2f4` |
| + commit 2 | all clean (307 files), OpenAPI current | 3941 passed, 3 skipped, coverage 94.50%; parser 98% | up to `c4d2e8f1a6b3`, down one, up: clean |
| + commit 3 (with the 12 PNGs) | ruff, format, OpenAPI current | First check: 486 passed, 1 skipped (tests that read docs, the sdist and the benchmarks); all 147 files byte-identical to the working tree. After the 2026-12-11 corrections (two recaptured PNGs, path redaction, README section): only commit 3's files changed; commits 1 and 2 are byte-identical to what was validated. Rerun: docs, screenshots and ADR 0035 tests 542 passed, 1 skipped; `-m nocrawl` 651 passed, 2 skipped; E2E Chromium 2 passed. | — |

The three skips are the same everywhere:

- the non-Windows memory report;
- two checks that are asserted in their own modules.

**Not covered by the scratch runs:** the `browser` and `camoufox` markers. These ran on the full
tree earlier on 2026-12-11: `-m "camoufox or (nocrawl and browser)"`, 53 passed. They were not
rerun at the intermediate states.

### Content checks

- **No secrets and no email addresses** in any proposed file. Tests use placeholder paths
  (`C:\Users\someone\...`, `C:\Users\me\...`).
- **Machine-specific paths: redacted 2026-12-11 at the owner's request.** In `docs/PROGRESS.md`,
  `docs/reports/SCREENSHOT_PRESERVATION_2026-12-11.md`, `docs/FINAL_PROJECT_COMPLETION_REPORT.md`,
  `docs/WINDOWS.md` and this report, the development host's project folder now reads
  `<workspace>`, and the backup and archive folders read `<backup-root>` and `<archive-root>`.
  The real locations are recorded outside the repository.
- **`docs/REVIEW_GATES_6_7_8.md`** names the Claude desktop app's package folder
  (`Claude_pzs8sxrjxfjjc`). That is the app's published package family name, the same on every
  machine, and it identifies no person. The user name was already redacted to `<user>`.
- **Already committed at HEAD and unchanged:** `HANDOFF.md`, `docs/AUDIT.md` and
  `docs/CONTINUATION_PROMPT.md` still contain the project path. They are not part of these
  commits, and changing them is the owner's decision (issue 48 inventory).
- **No databases, `var/`, backups, archives, browser builds, logs or temporary files** are
  in any group.
