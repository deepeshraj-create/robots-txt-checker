# Final validation report — 2026-12-11

Scope: branch `master`, HEAD `3ebb710`, plus the uncommitted working tree (129 entries once this
report was added: 73 modified, 56 untracked, 0 staged). **Nothing is committed.** Every result below comes from a
command run on 2026-12-11 on the development host (Windows 11, Python 3.12.4, uv 0.10.6), against
loopback fixtures, scratch databases and temporary directories. No external website was contacted.

**Verdict: ready for controlled manual testing.** It is not ready for an internal or a
production release. Section 5 lists the blockers, and each one needs an owner decision or owner
infrastructure.

## 1. What this pass changed

| Change | Status | Proof |
|---|---|---|
| **Issue 42.** Both HTTP rungs cap the *decoded* body. A declared length is compared only when nothing was content-encoded. An undecodable body is `invalid_content` and does not escalate. `ADAPTER_VERSION` is 1.1.0 for `http` and `curl_cffi`. | Tested and verified | `tests/integration/test_compressed_bodies.py` covers both rungs: small gzip, plain, gzip bomb, malformed gzip, a gzip header on a plain body, gzip without the header, empty, a large FEXTRA stream and a short plain body. With the adapter and no-crawl suites: **767 passed, 2 skipped**. Before the fix, 7 of these tests failed. |
| **Issue 46.** The real-socket loopback bind | Tested and verified | `tests/integration/test_serve_socket.py`: a real `serve` subprocess accepts on 127.0.0.1 and on no LAN address. With `HOST=0.0.0.0` it exits non-zero, names `allow_remote_bind`, and binds nothing. With `test_cli_serve`: **10 passed**. On the live dashboard, the LAN address refused the connection. |
| **Issue 47.** The profile path in a tracked document | Completed | 5 occurrences in `docs/REVIEW_GATES_6_7_8.md` were redacted. `git ls-files` finds no tracked file with the profile name. |
| **Issue 48.** Which documents ship | Requires owner acceptance | `docs/RELEASE_DOCUMENT_INVENTORY.md` holds the proposal. |
| **Screenshot isolation.** A unique directory per run, exclusive files, failures recorded rather than raised | Tested and verified | `tests/unit/test_e2e_screenshots.py`: **15 passed**, including 16 parallel racers. Two real browser runs were guarded by hashes, and every pre-existing PNG was unchanged (section 3). |
| **Upload workflow.** An interrupted multipart upload (no closing boundary) is now refused with 400 "Upload incomplete". Before, the parser reviewed the partial file and leaked its temporary file. | Tested and verified | `tests/integration/test_dashboard_upload_workflow.py`: **27 passed**. With `test_dashboard.py`: **42 passed**. |
| `README.md` rewritten. `docs/SETUP.md` and `docs/screenshots/` added. | Completed | Brief §13 items 6 and 17. |

## 2. Release ledger (brief §13 deliverables and §14 definition of done; S11-9)

| # | Deliverable | State |
|---|---|---|
| 1–2 | Pre-rebuild backup ZIP, manifest, checksums | Completed (Stage 1). The 2026-12-11 full backup was re-verified: 3089 files, 0 mismatched. The delta backup: 12/12. |
| 3 | Source code | Completed. Uncommitted work awaits review. |
| 4 | ARCHITECTURE.md and ADRs 0001–0034 | Completed |
| 5 | OpenAPI and human guide | Completed. `export_openapi.py --check`: up to date. |
| 6 | SETUP.md | Completed 2026-12-11. Linux is unverified. |
| 7 | WINDOWS.md | Completed |
| 8 | `.env.example` | Completed (`test_env_template`) |
| 9 | Alembic migrations | Tested: scratch database `upgrade head` reaches `b7e3c1d9a2f4 (head)`. |
| 10 | Test suite | Tested and verified (section 3) |
| 11–15 | Adapter, Cloudflare, no-crawl, performance and security reports | Completed in Stage 10, from fixtures. The adapter report predates the issue 42 fix and was not regenerated. |
| 16 | Final packaged ZIP with SHA-256 | **Blocked.** It needs an approved commit, a clean clone (S11-7) and the owner's decision on issue 48 (S11-8). |
| 17 | Dashboard screenshots from the Playwright E2E run | Completed: `docs/screenshots/` (S11-5) |
| 18 | COMMANDS.md | Completed |
| 19 | LIMITATIONS.md | Completed. §2.46 was added and stale entries were corrected (S11-6). |
| §14 | "Final ZIP created, reopened and checksum-verified" | **Not met** (item 16) |
| §14 | All other items | Met on fixtures. Real-site validation needs an owner-approved scope. |

## 3. Test and build results (2026-12-11)

| Command | Result |
|---|---|
| `uv run pytest --cov --cov-fail-under=85` | **3893 passed, 3 skipped**, 98 deselected; **94.56%**; 12 min. The earlier baseline was 3832 passed, 3 skipped, 94.52%. |
| `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | **97.95%** |
| `uv run pytest -m nocrawl` | **647 passed, 2 skipped** |
| `uv run pytest -m "nocrawl and browser"` | **23 passed, 21 skipped.** The skips are Camoufox: its real path is not set in this shell. There were 278 PNGs before and 290 after, with 0 changed and 12 new. |
| `uv run pytest -m camoufox -rs` (real build, by its real path, scratch launcher) | **30 passed, 0 skipped.** All 290 PNGs were unchanged. |
| `uv run pytest -m browser tests/e2e/test_dashboard_browser.py` | **2 passed.** 254 PNGs were unchanged and 12 new were written. |
| `tests/integration/test_sdist_contents.py` + `tests/benchmarks`, `-m "slow or not slow"` | **229 passed, 1 skipped** (the non-Windows memory report). This builds the sdist and wheel offline. |
| `ruff check .`, `ruff format --check .` | Clean; 378 files formatted |
| `mypy --strict src tests scripts migrations benchmarks` | No issues; 303 files |
| `lint-imports` | 4 contracts kept |
| `bandit -q -r src` | Exit 0 |
| `uv lock --check --offline` | Lock is current (139 packages) |
| `robots-intel version` | `robots-intel 0.1.0`, with the placeholder-contact warning |

## 4. Dashboard (final state)

The dashboard was started with the review folder's `start_dashboard.ps1`. The old instance was
stopped first: one listener, **127.0.0.1:8000** only, and the LAN address refused the connection.

- **Pages.** `/healthz`, `/readyz`, `/dashboard`, `/dashboard/new`, `/dashboard/system` and
  `/dashboard/runs` all answered 200.
- **Upload through the live dashboard, with an in-process loopback fixture:**
  - `.exe` gave 415, and an empty file gave 400;
  - a CSV named `../../final-check.csv` was reviewed as `final-check.csv`;
  - the run started (303) and completed;
  - the retrieval tab showed `http 1.1.0` success;
  - the Exports page answered 200;
  - the fixture received only `/robots.txt`.
- **Path exposure.** `GET /api/v1/adapters` carried no drive path or profile name. The dashboard
  shows local paths to the local operator by design (LIMITATIONS §2.45).

## 5. Remaining blockers

| Blocker | Kind |
|---|---|
| Nothing is committed, and CI has never run (no remote) | Requires owner acceptance |
| The placeholder contact URL in the User-Agent | Blocked externally (owner's bot page) |
| Not Cloudflare-verified (Web Bot Auth or static egress, plus registration) | Blocked externally |
| No authorised real-site validation | Requires owner acceptance (`docs/REAL_SITE_TESTING_PROCEDURE.md`) |
| Release ZIP, clean clone, issue 48 | Blocked on the items above |
| Stage 10 formal acceptance | Requires owner acceptance |
| Issue 6 (provider IP ranges), issue 31 (unverified bot catalogue), issue 34, issue 45; single-process limits (issues 26, 27, 39) | Partial; documented |
| Adapter benchmark not re-run after the issue 42 fix | Implemented but not re-benchmarked |

## 6. Data preservation

Verified after all runs:

- `var/robots_intel.db` `d405fbc2…`, `var/dashboard_test.db` `351ebded…` and
  `docs/ISSUE_6_PROVIDER_RANGE_DESIGN.md` `2b9ebe27…`: unchanged, and the last is not staged;
- the archives: 407 files;
- `var/bench`: 464 files;
- both backups present and unmodified.

The camoufox runner was copied to the scratchpad so that the review folder's earlier log was not
overwritten. `tasks.ps1 clean` was not run, nothing was deleted, and nothing was staged,
committed or pushed.

## Final audit — our crawler's User-Agent match (ADR 0035), 2026-12-11, uncommitted

- **Change.** Our configured User-Agent is matched against the file, and the result is stored
  beside the retrieval status, never in place of it.
  - Domain: `domain/robots/identity.py`.
  - Storage: migration `c4d2e8f1a6b3` (11 nullable columns).
  - API: `OriginOut.retrieval_outcome` and `.agent`; `AnalysisOut.own_agent`.
  - Dashboard: Results and Run gain User-Agent match, Allow, Disallow, Sitemaps and Details;
    the Overview tab gains an "Our crawler" section.
- **Evidence:**
  - `tests/unit/test_own_agent_identity.py`: 32 passed.
  - `tests/integration/test_agent_match_status.py`: 9 passed. Eight loopback cases plus the
    owner's Googlebot/Bingbot example; each server saw only `/robots.txt`.
  - Full `pytest --cov`: 3941 passed, 3 skipped, coverage 94.48%; parser gate 98.08%.
  - `-m nocrawl`: 651 passed, 2 skipped.
  - Real `-m "camoufox or (nocrawl and browser)"`: 53 passed, 0 skipped; no pre-existing
    screenshot changed.
  - Static checks clean: ruff, format, `mypy --strict` (307 files), import contracts 4/4,
    bandit; OpenAPI current; alembic up/down/up on a scratch DB.
- **Live check.** On the restarted review dashboard (127.0.0.1), the example file served from
  loopback shows: retrieved, 200, No match, Allow 0 / 0, Disallow 0 / 2, Sitemaps 1; the
  explanation is shown; the server log shows only `/robots.txt`. `review.db` was migrated
  after a byte-identical copy was saved as `review.db.pre-adr0035-2026-12-11`.
- **Also fixed:** `scripts/export_openapi.py` now writes LF on Windows (it wrote CRLF).
- **Open:** export and CLI report do not carry the summary; older origins show "not
  recorded" until reanalysed (LIMITATIONS §2.47).
