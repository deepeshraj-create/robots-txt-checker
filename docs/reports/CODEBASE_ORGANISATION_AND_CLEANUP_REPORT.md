# Codebase organisation and cleanup audit

- **Date:** 2026-12-12
- **Baseline:** HEAD `5d1201d` (the three commits `66aeef5`, `8a98df9`, `5d1201d` on `3ebb710`).
- **Status:** audit (§1–§7) on 2026-12-12, then the owner approved a subset, which was applied and
  validated the same day (§8). Nothing was archived. Nothing is staged or committed.
- **Scope:** the repository (557 tracked files) and its parent workspace folder (`<workspace>`).
  Paths outside the repository are written relative to `<workspace>`.

## 1. Overall health

The repository is already well organised. The audit found **little to remove** and **nothing that
needs restructuring** in the source tree.

**Layering is enforced, not just intended.** The hexagonal layout (`domain` ← `application` ←
`infrastructure` / `interfaces`) is checked by four import-linter contracts, and all four are
kept. No module sits in the wrong layer.

**Code checks:**

- **Every source module is reachable.** All 188 tracked files under `src/` are imported by
  production code, by an entry point, or (for four legacy-capability modules, §3.2) by the
  capability tests that `CLAUDE.md` requires.
- **Templates and static files are all live.** All 41 dashboard templates are referenced; the
  15 `tabs/*.html` are resolved by name from `views.TABS`. Both static assets are used, and
  `htmx.LICENSE.txt` is the vendored licence required by ADR 0025.
- **No meaningful duplicate code.** An AST comparison of every function of four or more
  statements found one identical pair: `aclose` in `retrieval/browser.py` and
  `retrieval/camoufox.py`. Each is five lines that already delegate to the shared
  `close_browser` helper.
- **Scripts, fixtures and cassettes are all referenced.** All five scripts are used by the
  task runners, CI or tests. Every fixture and cassette is referenced by a test.

**What clutters the repository is documentation history**, not code:

- three superseded session-handover documents at the root and in `docs/`;
- an empty test package that a diagram still describes.

**What clutters the parent folder** is loose planning notes from earlier sessions and the
frozen legacy bundle.

**Dependencies.** One main dependency (`dnspython`) and one development dependency
(`pre-commit`) are declared but not used by any code path found.

## 2. Original directory structure (as of `5d1201d`)

```
robots-intelligence-platform/
├── .github/workflows/ci.yml
├── src/robots_intel/
│   ├── config.py                     the only reader of environment variables
│   ├── domain/        bots/ diagnostics/ history/ origins/ robots/ urls/  (pure)
│   ├── application/   ports/ use_cases/
│   ├── infrastructure/ bots/ discovery/ history/ inputs/ network/
│   │                   observability/ persistence/ reporting/ retrieval/
│   └── interfaces/    api/ cli/ dashboard/ (templates/, templates/tabs/, static/)
├── migrations/versions/              5 Alembic revisions (history must not change)
├── tests/
│   ├── unit/ integration/ e2e/ nocrawl/ benchmarks/ live/
│   ├── fixtures/ cassettes/
│   └── regression/                   EMPTY (only __init__.py)
├── benchmarks/ (+ corpus/)           Stage 10 fixture-only harness
├── scripts/                          backup, OpenAPI, report schema, smoke check
├── docs/
│   ├── adr/ (35)  api/ (3)  reports/ (+ evidence/)  screenshots/ (13)
│   └── 23 top-level documents: guides, records, plans and session notes mixed
├── HANDOFF.md                        2026-12-05 session handover
├── CLAUDE.md  README.md  Makefile  tasks.ps1  pyproject.toml  uv.lock  alembic.ini
└── var/                              ignored: databases, screenshots, exports, bench (22 GB)
```

## 3. Findings by category

The table shows each candidate, whether anything refers to it, and what would break.
"Refs" counts files (Markdown, Python, configuration) that mention it.

### 3.1 KEEP (verified required)

| Path | Purpose | Evidence |
|---|---|---|
| `src/robots_intel/**` | The application | Imported, or exercised by required capability tests (§3.2) |
| `interfaces/dashboard/templates/**` (41) | Dashboard | All referenced. Tabs by key from `views.TABS` |
| `interfaces/dashboard/static/htmx.LICENSE.txt` | 0BSD licence of the vendored HTMX | ADR 0025; distribution requirement |
| `scripts/*.py` (5) | Backup, OpenAPI/schema export, smoke check | `tasks.ps1`, `Makefile`, CI and tests call them |
| `tests/live/*` | Opt-in cassette re-recorders | `CLAUDE.md`; marker `live`, never run by default |
| `tests/fixtures/*`, `tests/cassettes/*` | Fixture server, TLS matrix, replayed evidence | Every file referenced (2–78 test files each) |
| `benchmarks/**` | Stage 10 harness and corpus | `python -m benchmarks`, `tests/benchmarks`, reports |
| `migrations/**` | Schema history | Must not change |
| `docs/AUDIT.md` | Legacy audit, CF/R catalogue | 61 references, several of them tests |
| `docs/LIMITATIONS.md`, `PROGRESS.md`, `ARCHITECTURE.md`, ADRs, `api/`, `reports/` | Living documentation and evidence | Referenced by tests (`LIMITATIONS`, `api/*`, `reports/evidence/*`) and by `CLAUDE.md` |
| `docs/STAGE_9B_PLAN.md`, `docs/STAGE_10_*.md` | Plans and the readiness record of past stages | Issue 48 inventory, category B ("ship as the record"); benchmarks read `STAGE_10_BENCHMARK_PLAN.md` |

### 3.2 KEEP, recorded as technical debt: code reached only by tests

These are not dead code. Each implements a legacy capability that `CLAUDE.md` §"How to work
here" item 7 requires to have a passing test (CF-xx). None is wired into a production code
path yet.

| Symbol | Capability | Tests |
|---|---|---|
| `domain/diagnostics/behaviour.py` `analyse_behaviour` (whole module) | CF-22, our own request conduct | `test_own_behaviour.py` |
| `domain/diagnostics/managed_robots.py` `split_managed_block` (whole module) | ADR 0010, the Cloudflare-managed robots block | `test_managed_robots_block.py`, `test_observation.py` |
| `domain/diagnostics/certificates.py` `certificate_findings`, `tls_session_findings` | CF-11, CF-12 | `test_certificate_findings.py`, `test_network_probe.py` |
| `domain/diagnostics/browser.py` `outcome_for_status` | CF-27 | `test_browser_outcomes.py` |

**Recommendation:** keep. Removing any of them would delete a required capability, and wiring
them into production changes behaviour.

### 3.3 REORGANISE

**No source, test, script or configuration file is in the wrong place.** The only organisational
weakness is `docs/`: its 23 top-level files mix three kinds of document.

| Kind | Documents |
|---|---|
| Operator guides | `SETUP`, `WINDOWS`, `COMMANDS`, `REAL_SITE_TESTING_PROCEDURE`, `REGIONAL_TESTING`, `VERIFIED_BOTS_REQUIREMENTS` |
| Engineering records | `AUDIT`, `PROGRESS`, `LIMITATIONS`, `ARCHITECTURE`, `REUSED_COMPONENTS`, `REVIEW_GATES_6_7_8`, stage plans, final reports |
| Session notes | covered in §3.4 |

Moving the guides into `docs/guides/` would read better. **It is not recommended now**, because:

- these files have 2–61 references each;
- several are read by tests (`docs/AUDIT.md`, `docs/LIMITATIONS.md`);
- `CLAUDE.md`, the ADRs and `PROGRESS.md` link them by path.

Every link would have to be rewritten, for a cosmetic gain, and the issue 48 inventory lists the
current paths. See §5 for the minimal alternative.

### 3.4 ARCHIVE (needs approval, because it overlaps issue 48)

These are tracked documents that described a working session, not the product. The issue 48
inventory already classes them as category C, "historical session records". Archiving them is
part of that decision, so **they are not moved without approval.**

| Path | Purpose | Why it looks superseded | Refs | What breaks if moved |
|---|---|---|---|---|
| `HANDOFF.md` (root) | 2026-12-05 handover for another session | Says itself that `PROGRESS.md` is the source of truth; everything since 12-05 is missing | 4 docs (`CONTINUATION_PROMPT`, `PROGRESS`, `RELEASE_DOCUMENT_INVENTORY`, `RELEASE_READINESS`) | Nothing executable. Those 4 links need updating |
| `docs/CONTINUATION_PROMPT.md` | 2026-12-05 prompt to resume a session | Same snapshot as `HANDOFF.md` | 4 docs | As above |
| `docs/SESSION_RESUME_CHECKPOINT.md` | 2026-12-07 resume checkpoint | Superseded by `PROGRESS.md` and the 12-11 reports | 2 docs | As above |

**Not proposed for archiving, because you asked that they stay untouched:**

- `docs/SESSION_CHECKPOINT_2026-12-09.md` and `docs/SESSION_CHECKPOINT_2026-12-10.md`
  (untracked);
- `docs/ISSUE_6_PROVIDER_RANGE_DESIGN.md`.

`docs/reports/SCREENSHOT_PRESERVATION_2026-12-11.md` is also category C, but it was committed
yesterday as release evidence for the screenshots, so it stays.

### 3.5 SAFE TO DELETE (verified, but still waiting for approval)

| Path | Purpose | Evidence | Breaks if removed |
|---|---|---|---|
| `tests/regression/__init__.py` (tracked, 0 bytes) | An empty test package | No test or configuration refers to it. Pytest collects nothing from it. The CF/R tests it was planned for live in `tests/unit` and `tests/integration` | Nothing. Only `docs/ARCHITECTURE.md` line 487 describes it, and wrongly ("CF-01..CF-46 capability tests"), so that diagram node should be corrected in the same change |
| Ignored caches: `.mypy_cache/`, `.ruff_cache/`, `.pytest_cache/`, `.import_linter_cache/`, `__pycache__/`, `.coverage` | Tool caches | Ignored by git and regenerated on the next run | Nothing, but deleting them gains nothing, because they never reach git or the sdist. **Not recommended.** |

`.hypothesis/` is **kept**: its example database replays previously failing cases.

### 3.6 NEEDS APPROVAL

**Dependencies.** Removing any of these changes `uv.lock`.

| Item | Finding | What could break | Recommendation |
|---|---|---|---|
| `dnspython>=2.6` (main dependency) | No `import dns` anywhere in `src`, `tests`, `scripts`, `benchmarks` or `migrations`. `uv tree --invert` shows only `robots-intel` requires it, so no other package needs it. DNS is resolved through the socket layer | An optional import elsewhere, if one exists. None was found | Remove, after one full-suite run that confirms it |
| `pre-commit>=3.8` (development) | No `.pre-commit-config.yaml` in the repository; not used by CI, `tasks.ps1` or `Makefile` | Nothing found | Remove, or add a config that runs the gates. Either is a choice |
| `vulture>=2.11` (development) | Not wired into CI or the task runners. It was useful for this audit | Nothing | Keep. Optionally add a `deadcode` task |
| `pytest-asyncio>=0.24` (development) | `asyncio_mode = "auto"` is set, but the async tests use the `anyio` marker | Async tests without the anyio marker would stop running | **Keep** until every async test is shown to carry the anyio marker; not verified here |

**Unreferenced symbols.** Each is defined once and used nowhere: not in `src`, tests or
templates. Removing them changes no behaviour, but it does edit source files.

| Symbol | Note |
|---|---|
| `domain/errors.py` `RetrievalPolicyError` | Error class never raised |
| `domain/robots/directives.py` `STANDARD_KEYS` | A documentary constant |
| `domain/diagnostics/outcome.py` `_OWNER` | An unused guidance text. The owner-action texts in use are elsewhere |
| `infrastructure/persistence/statistics.py` `NO_PROVIDER` | Unused |
| `infrastructure/reporting/report_schema.py` `NUM` | Unused schema helper |

**Unused methods.** Vulture (60% confidence) also lists port and use-case methods with no
caller:

- `OriginRepository.list_resources`, `find_fresh`, `documents_needing_reparse`,
  `get_origin_projection`, `origins_with_bot_verdict`;
- `JobWorker.run_once`, `StoredResults.run_result`;
- `ProviderRangeSource`, the issue 6 port.

They are part of published interfaces or open designs, so they are recorded as debt, not
removal candidates.

**Parent workspace folder.** It is outside the repository and is not a git repository, so moves
here are not reversible through git.

| Item | Purpose | Recommendation |
|---|---|---|
| `cloudflare-master-agent/`, `robots_checker_web/` | Frozen legacy Node trees | **Never touch** (`CLAUDE.md`: read-only) |
| `README_CLOUDFLARE_MASTER_AGENT.md`, `TEAMMATE_SETUP.md`, `setup.ps1`, `robots_checker_whats_built.docx` | The legacy bundle's guide and setup | Leave beside the legacy trees they describe |
| `ARCHIVE_PROPOSAL_2026-12-09.md`, `ROBOTS_PROJECT_CLEANUP_PLAN.md`, `ROBOTS_PROJECT_COMPLETE_STORAGE_AUDIT.md`, `ROBOTS_PROJECT_MINIMUM_REQUIREMENTS.md`, `STORAGE_AUDIT_2026-12-09.md` | Storage and cleanup proposals from 2026-12-09 | Optional: gather them into `<workspace>/notes-2026-12-09/`. Approval needed |
| `backups/`, `dist/`, `evidence/`, `robots-dashboard-review-2026-12-10/`, `Claude outputs/` | Backups, legacy release ZIPs, legacy evidence, the review dashboard, the original brief | Keep in place. The review folder holds `review.db` and the dashboard start script |

**Ignored runtime data in `var/`:**

- `var/smoke.db`, `var/gate5a_report.json` and `var/exports/` are generated outputs of earlier
  gates. They are not protected, but they could be cited evidence. **Leave them.**
- `var/bench/` (22 GB), `var/robots_intel.db` and `var/dashboard_test.db` (with its `-wal` and
  `-shm` files) are protected and untouched.

## 4. Dependency changes

`dnspython` and `pre-commit` were removed after approval; see §8.1.

## 5. Proposed structure (minimal by design)

The source tree stays exactly as it is. The proposal changes the repository root and `docs/`
only:

```
robots-intelligence-platform/
├── archive/                                   NEW, only if §3.4 is approved
│   ├── README.md                              index: original path, date, reason for each item
│   └── session-records/
│       ├── HANDOFF.md                         from the repository root
│       ├── CONTINUATION_PROMPT.md             from docs/
│       └── SESSION_RESUME_CHECKPOINT.md       from docs/
├── docs/ …                                    unchanged paths (see §3.3)
├── tests/ …                                   tests/regression/ removed (§3.5)
└── (everything else unchanged)
```

**Before approving this layout, note:**

- **Packaging.** `archive/` would sit outside `src/` and outside the sdist's include list
  (to be confirmed by `test_sdist_contents.py`).
- **Links.** The four documents that link the moved files would be updated to the new paths.

## 6. What happens after approval

For each approved item:

1. Move or remove it **without `git mv`**, so nothing is staged.
2. Update the references that genuinely point at it.
3. Run the validation set:
   - ruff, the format check, `mypy --strict`, lint-imports;
   - the full suite with coverage and the parser gate;
   - `-m nocrawl`, `-m "nocrawl and browser"`, and the real `-m camoufox` run, all with the
     screenshot hash guard;
   - Alembic up and down on a scratch database;
   - the OpenAPI check, the sdist tests and dashboard startup;
   - a search that confirms nothing imports or links an archived path.

Results are compared with the committed baseline: 3941 passed, 3 skipped, coverage 94.50%.

## 7. Remaining technical debt

- **Capabilities not wired.** The four legacy-capability modules (§3.2) have tests but no
  production caller.
- **Unused interface methods** (§3.6). Prune them only with the interfaces' owners.
- **Large records.** `docs/PROGRESS.md` (3,166 lines) and `docs/LIMITATIONS.md` (1,159 lines)
  are large append-only records. Splitting them by stage would help readers but breaks many
  links; it is a separate decision.
- **Paths in committed documents.** `HANDOFF.md`, `docs/AUDIT.md` and
  `docs/CONTINUATION_PROMPT.md` still contain the development host's project path (issue 48).
- **Stale diagram.** `docs/ARCHITECTURE.md` line 487 describes `tests/regression/` as holding
  tests it does not hold.

## 8. Applied changes (approved subset, 2026-12-12)

The owner approved items 1 to 3 below and deferred the rest. Every change was made in the working
tree only. Nothing was staged, committed, amended or pushed, and no file was archived.

### 8.1 Dependencies removed: `dnspython`, `pre-commit`

**Checks made before removal:**

- **Static imports:** none. No `import dns`, `from dns` or `pre_commit` in `src`, `tests`,
  `scripts`, `benchmarks` or `migrations`.
- **Dynamic imports:** none. No `import_module`, `__import__`, `find_spec` or `importorskip`
  names either package.
- **Indirect runtime requirements:** none. No installed package imports `dns` outside dnspython
  itself, and `uv tree --invert` showed only `robots-intel` requiring it.
- **Tooling:** no `.pre-commit-config.yaml`. Neither package appears in
  `.github/workflows/ci.yml`, `tasks.ps1` or `Makefile`.
- **Documentation:** `docs/LIMITATIONS.md` §2.12 names `dnspython` as the library a future
  resolver ADR would need. A note was added there: the declaration had no user, was removed on
  this date, and adding it back belongs to that ADR. The `pip_audit*.json` evidence files are
  historical records and were left as they are.

**Lockfile.** `uv lock --offline` removed exactly eight packages:

- `dnspython` 2.9.2;
- `pre-commit` 4.7.0;
- `pre-commit`'s own dependencies: `cfgv`, `distlib`, `identify`, `nodeenv`,
  `python-discovery`, `virtualenv`.

No remaining package changed version. The before/after package lists differ only by those eight.
`uv lock --check` passes (131 packages).

**Environment.** `uv sync --all-extras --offline` uninstalled the eight packages. Nothing was
downloaded.

### 8.2 Unused symbols removed

Each was searched for by name in `src`, `tests`, `scripts`, `benchmarks`, `migrations`,
templates and docs, and checked against `getattr`/`globals` use. No legitimate compatibility or
architectural requirement was found, so all five were removed.

| Symbol | File | Notes |
|---|---|---|
| `RetrievalPolicyError` | `domain/errors.py` | Never raised or caught. Its stable code `retrieval_policy_error` also had a row in `interfaces/api/errors.py` `DOMAIN_STATUS` (→ 500), which was removed with it: no error object can carry that code any more. The code never appears in `docs/api/openapi.json` or the API guide. The OpenAPI check is unchanged |
| `STANDARD_KEYS` | `domain/robots/directives.py` | Removed from `__all__` too. The parser uses `DIRECTIVES` |
| `_OWNER` | `domain/diagnostics/outcome.py` | A private text constant that no outcome used |
| `NO_PROVIDER` | `infrastructure/persistence/statistics.py` | Unused |
| `NUM` | `infrastructure/reporting/report_schema.py` | Unused. The committed `report.schema.json` is unchanged (`--check` passes) |

### 8.3 Empty test package removed

**Removed:** `tests/regression/__init__.py`, which was 0 bytes. The empty directory and its
`__pycache__` went with it.

**Checks:**

- **Test discovery:** collection before and after is identical: 3944 of 4042 tests collected,
  98 deselected.
- **References:** nothing in `pyproject.toml`, CI, `tasks.ps1`, `Makefile` or the sdist tests
  referred to it.
- **Packaging:** the sdist tests pass.

**Documentation fix.** The node in `docs/ARCHITECTURE.md`'s test-layout diagram now says where
the tests actually live:

- the CF-01..CF-46 and R-01..R-13 tests sit beside the code they cover, mostly in `tests/unit/`
  and `tests/integration/`;
- the protego differential is `tests/unit/test_protego_differential.py`.

### 8.4 Deferred, untouched

- **Issue 48 records:** `HANDOFF.md`, `docs/CONTINUATION_PROMPT.md` and
  `docs/SESSION_RESUME_CHECKPOINT.md`.
- **Parent folder:** the five planning and storage-audit notes.
- **Debt:** the §3.2 code reached only by tests, and the unused interface methods.

### 8.5 Changed and deleted files

**Modified:**

- `pyproject.toml`, `uv.lock`;
- in `src/robots_intel/`:
  - `domain/errors.py`;
  - `domain/robots/directives.py`;
  - `domain/diagnostics/outcome.py`;
  - `infrastructure/persistence/statistics.py`;
  - `infrastructure/reporting/report_schema.py`;
  - `interfaces/api/errors.py`;
- `docs/ARCHITECTURE.md`, `docs/LIMITATIONS.md`.

**Deleted:** `tests/regression/__init__.py`.

**New, untracked:** this report.

The diff is 24 lines removed from source and `pyproject.toml`, and 93 lines removed from
`uv.lock`.

### 8.6 Validation (after the changes)

| Check | Result | Baseline (`5d1201d`) |
|---|---|---|
| `ruff check .` / `ruff format --check .` | clean / 384 files formatted | clean |
| `mypy --strict src tests scripts migrations benchmarks` | no issues, 306 files | clean |
| `lint-imports` | 4 kept, 0 broken | 4 kept |
| `bandit -r src` | clean | clean |
| OpenAPI and report schema `--check` | both up to date | up to date |
| `uv lock --check --offline` | resolved 131 packages, consistent | — |
| API app import and CLI `version` | app builds, 11 routes; `robots-intel 0.1.0` | — |
| Alembic on a scratch DB: upgrade, downgrade −1, upgrade, current | `c4d2e8f1a6b3 (head)` | head |
| Full suite with coverage, run 1 | 3941 passed, **1 failed**, 3 skipped; 94.48% | 3941 passed, 3 skipped; 94.50% |
| Full suite with coverage, run 2 | **3941 passed, 3 skipped**, 24 subtests; 94.48% | as above |
| Parser coverage gate (`domain/robots`) | 98%, passes | 98% |
| `-m nocrawl` | 651 passed, 2 skipped | 651 passed, 2 skipped |
| `-m "nocrawl and browser"` (bundled Chromium) | 23 passed, 21 skipped (the Camoufox cases without its path) | — |
| Real `camoufox or (nocrawl and browser)`, existing builds, loopback only | **53 passed** | 53 passed |
| sdist and benchmark tests | 229 passed, 1 skipped | 229 passed, 1 skipped |

**The run 1 failure.** One schemathesis subtest of `tests/integration/test_api_fuzz.py` failed
with `requests.exceptions.ReadTimeout … read timeout=10` on
`GET /api/v1/adapters?check_health=true`. That request launches the real browsers for a health
check, so it is the one operation sensitive to machine load during a 15-minute suite.

It is not caused by these changes:

- no removed symbol, error code or package is on that path;
- the test passed alone 3 of 3 times (about 38 s each);
- the whole suite passed on the second run.

The test was not changed or weakened. It is recorded as a load-sensitive timeout: a candidate
for `docs/LIMITATIONS.md` if it recurs.

**Coverage.** 94.50% → 94.48%: removing five covered definition lines shrinks the covered count
slightly. No test was removed, and the pass count is unchanged.

**Preservation checks after validation:**

| Item | Result |
|---|---|
| `var/robots_intel.db` | `d405fbc2`, unchanged |
| `var/dashboard_test.db` | `351ebded`, unchanged |
| `docs/ISSUE_6_PROVIDER_RANGE_DESIGN.md` | `2b9ebe27`, unchanged |
| `var/bench` | 464 files |
| External archive | 407 files |
| Both backups | `sha256sum -c MANIFEST.sha256` exit 0 |
| `docs/screenshots/` | 13 files, hashes identical before and after the browser runs |
| Migrations | no diff |
| Git | HEAD `5d1201d`; the three commits are unchanged; `git fsck` clean; 0 staged; no remote |
| Legacy Node trees | not touched |
