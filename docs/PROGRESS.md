# PROGRESS

**Read this file first when starting or resuming work on this project.** It is the
source of truth for where the rebuild stands.

- **Project:** Robots.txt Intelligence Platform + Cloudflare Master Agent (rebuild)
- **New source tree:** `<workspace>\robots-intelligence-platform`
- **Legacy tree (read-only reference, never edit):** `<workspace>\cloudflare-master-agent`
  and `<workspace>\robots_checker_web`
- **Current stage:** Stage 3 complete, Gate 3 passed — **STOPPED, awaiting review**
- **Next step:** Stage 4 — foundation: Alembic migrations and the SQLAlchemy models behind the
  repository ports, structlog JSON logging with `run_id`/`origin_id`/`attempt_id`, the Prometheus
  registry behind `/metrics`, the local fixture server (bait homepages, product pages, login pages
  and sitemaps), the `tests/nocrawl/` harness, and the CI workflow. Gate: CI green on a clean
  checkout; `/healthz` and `/readyz` answer; the no-crawl harness passes.

---

## Stage status

| Stage | Work | Status |
|---|---|---|
| 1 | Verified backup | ✅ complete — Gate 1 passed and reviewed |
| 2 | Audit the existing system | ✅ complete — Gate 2 passed |
| 3 | Architecture, ADRs, ports as code | ✅ complete — Gate 3 passed, awaiting review |
| 4 | Foundation (uv, config, DB, CI, fixture server, no-crawl harness) | ⬜ not started |
| 5a | Thin slice | ⬜ not started |
| 5b | Adapters | ⬜ not started |
| 6 | Master Agent | ⬜ not started |
| 7 | Discovery + history | ⬜ not started |
| 8 | Analysis engine | ⬜ not started |
| 9 | Application (API, jobs, dashboard, reports) | ⬜ not started |
| 10 | Validation (benchmarks, security, performance) | ⬜ not started |
| 11 | Release | ⬜ not started |

---

## Completed tasks

### Stage 0 — planning (2026-12-04)

| Task | Verified by |
|---|---|
| Surveyed the legacy project read-only; established it is Node.js, not Python | `find`/`du` over the project root: 2 Express apps, 209 backup-eligible files, 160 MB total of which 93 MB `node_modules` |
| Confirmed toolchain | `node --version` → v22.19.0 · `python --version` → 3.13.7 · `uv --version` → 0.10.6 · `git --version` → 2.47.0.windows.2 |
| Confirmed the legacy tree is not a git repository | `git status` → `fatal: not a git repository` |
| Three blocking decisions resolved with the user | ADR 0001, ADR 0002, and the git decision below |

### Stage 1 — verified backup (2026-12-04)

| Task | Verified by |
|---|---|
| Wrote `scripts/backup_project.py` (stdlib only, `--source`/`--dest`/`--dry-run`/`--zip-name`/`--no-readonly`) | `python -c "import ast; ast.parse(...)"` → `syntax ok`; `--dry-run` → 209 files / 35.0 MiB included, 3 dirs + 2 files excluded |
| Produced the backup | `python robots-intelligence-platform/scripts/backup_project.py --source "<workspace>" --dest "<workspace>\backups"` → exit code **0** |
| ZIP integrity | `ZipFile.testzip()` → no CRC errors; 211 members, 0 duplicates |
| Checksum comparison | per-member SHA-256 of the ZIP vs `PRE_REBUILD_CHECKSUMS.sha256` → **0 mismatches**, 0 missing, 0 unexpected |
| Copy fidelity | 209 of 209 copied files **byte-identical** to the source; 0 redactions; 2 generated files (`*.env.example.sanitized`); 0 unexplained differences |
| Original project untouched | size + SHA-256 of every included source file compared before and after the run → no drift. `dist/cloudflare-master-agent-v3-with-crawler-BACKUP.zip` confirmed byte-identical in source and copy (sha `e49cbae9500d7397…`, 217 members, `testzip` PASS) |
| No secrets in the backup | both live `.env` files excluded; `grep` for `/.env$` in the copy and in the ZIP → empty; sanitised templates written with key names only |
| Independent verification (separate script, does not import `backup_project`) | `python -I <scratchpad>/verify_backup.py` → all checks pass; `Get-FileHash … -Algorithm SHA256` → `81CC9A6D…` matches the script's reported digest |
| Immutability | 211/211 files in the copied tree read-only; ZIP, checksum file and manifest all show PowerShell mode `-ar---` |

### Stage 2 — audit (2026-12-04)

| Task | Verified by |
|---|---|
| Fingerprinted the legacy tree before touching it | `fingerprint.py` → 211 files, size + SHA-256 each |
| Captured the behavioural baseline | `node --test --test-timeout=240000 "test/*.test.js"` in both apps → **cloudflare-master-agent 417/417 pass** (59 suites, 134.5 s, exit 0); **robots_checker_web 82/82 pass** (3 suites, 3.7 s, exit 0). 0 fail, 0 skipped. Log: `legacy_tests.log` |
| Confirmed the test run changed nothing | re-fingerprint → 0 files changed, 0 removed, 2 `__pycache__/*.pyc` **added** by my own command; removed those two directories; final re-fingerprint → **211 files, 0 differing paths, 0 changed content** |
| Module map of both apps | `docs/AUDIT.md` §3–§4 — 56 modules in `cloudflare-master-agent/src` (6,579 lines), 24 in `robots_checker_web/lib` (2,521 lines), each with purpose, exports, imports and covering test file |
| Test-coverage map | `modmap.py` + import extraction → every one of the 35 `*.test.js` files mapped to the modules it exercises, with test counts |
| Cloudflare Master Agent capability inventory | `docs/AUDIT.md` §5 — **46 entries, CF-01 … CF-46**, each with legacy file/function and the assertion its Stage 6 regression test must make |
| Business logic, semantics, input formats | `docs/AUDIT.md` §6–§7 |
| Known bugs / risks → regression tests | `docs/AUDIT.md` §8 — **R-01 … R-13** |
| Crawler-only components listed | `docs/AUDIT.md` §9 — 7 components + the curl_cffi impersonation probe, each marked do-not-port |
| Reuse candidates table | `docs/REUSED_COMPONENTS.md` — every legacy module decided REIMPLEMENT / REFERENCE / DROP |
| Fixture and dataset inventory | `docs/AUDIT.md` §11 — confirmed the raw robots.txt of 8 real origins is reconstructable from `analysis.lines` (445/1256/751/122/116/51/123/6 lines) with the legacy engine's full expected output alongside |

**Gate 1 artifacts**

- `<workspace>\backups\Cloudflare_Master_Agent_Pre_Rebuild_20261204_222217.zip`
  — 6,276,039 bytes, SHA-256 `81cc9a6d0a16ddc6dcb627e40e943ca45d6f72a79b1b9363593cae9da2b4c91b`
- `…\backups\pre_rebuild_20261204_222217\` — the copied tree, 211 files
- `…\backups\PRE_REBUILD_MANIFEST.md`
- `…\backups\PRE_REBUILD_CHECKSUMS.sha256`

### Stage 3 — architecture, contracts and ports as code (2026-12-04)

| Task | Verified by |
|---|---|
| `pyproject.toml`: metadata, dependency floors, optional adapter extras, dev group, ruff, mypy strict, pytest markers, coverage, and 4 import-linter contracts | `uv sync --all-extras` → Python 3.12.4, 375 packages, `uv.lock` committed |
| Source and test layout from the brief §6.1 | `find src -name "*.py"` → 38 modules across `domain/` `application/ports/` `infrastructure/` `interfaces/`; `tests/{unit,integration,e2e,regression,nocrawl}/` |
| `docs/ARCHITECTURE.md` — C4 context + container Mermaid diagrams, end-to-end sequence diagram, adapter-ladder state machine (refusal states have no outgoing edge), ER diagram, dependency-rule table, full status taxonomy, ports listing, `AdapterExecution` evidence contract, persistence model, jobs, politeness, observability, testing topology, and the deliberate differences from the legacy system | file written; reviewed against brief §6–§9 |
| ADR 0003 — User-Agent and adapter profile policy (honest identifying UA, one fixed `curl_cffi` profile, no rotation, no escalation past a refusal, and an explicit statement that this system will look *less* successful than the legacy one on protected origins) | `docs/adr/0003-user-agent-and-adapter-profile-policy.md`; enforced by `config.py` and by 5 tests |
| ADR 0004 — DB-backed asyncio job queue (lease + heartbeat, `FOR UPDATE SKIP LOCKED` on Postgres, `BEGIN IMMEDIATE` on SQLite, idempotency key `(run_id, origin_id, resource_id)`) | `docs/adr/0004-db-backed-asyncio-job-queue.md` |
| ADR 0005 — API authentication (loopback by default; a ≥32-character API key *and* `allow_remote_bind` required to bind elsewhere; `/healthz` and `/readyz` always open) | `docs/adr/0005-api-authentication.md`; enforced by `ServerSettings` and by 3 tests |
| ADR 0006 — Jinja2 + HTMX dashboard, vendored pinned assets, strict CSP, no `\|safe` | `docs/adr/0006-dashboard-jinja2-htmx.md` |
| Domain models, pure: `status.py` (8 status axes as `StrEnum` + ~37 `WarningCode`s), `errors.py` (stable `code` on every error), `urls/`, `origins/`, `robots/`, `bots/`, `diagnostics/` | `uv run lint-imports` → "Domain is pure" **KEPT** (no `httpx`/`fastapi`/`sqlalchemy`/`asyncio`/`socket`/`ssl`/`pathlib`/`urllib`/`subprocess` reachable from `domain`) |
| Application ports as `typing.Protocol`: `RetrievalAdapter` + `RetrievalPolicy` + `AdapterExecution`, 5 repository protocols + `UnitOfWork`, `JobQueue`, `HostDiscoverySource`/`HistorySource`/`ProviderRangeSource`, `Clock`/`IdGenerator`/`RateLimiter`/`ReportWriter` | `uv run lint-imports` → "Application depends on ports, never on a concrete adapter" **KEPT** |
| `config.py` as the only environment reader, with startup refusal on a dishonest UA and on an unauthenticated remote bind | `uv run pytest tests/unit/test_api_contract.py -q` → 18 passed, including 5 UA-honesty and 3 bind-safety cases |
| `interfaces/api/schemas.py` — the whole `/api/v1` wire contract, `SCHEMA_VERSION = "1.0.0"`, every model `frozen=True, extra="forbid"`, RFC 9457 `Problem` | contract test asserts `additionalProperties: false` on all 40 schemas |
| `interfaces/api/app.py` — 23 declared routes, each with its real request/response models, a `DomainError` → problem+json handler with a stable code→HTTP map, and 501 from every unbuilt handler | `TestClient` → `GET /api/v1/runs` = **501**, `GET /healthz` = **200** |
| `scripts/export_openapi.py` + committed `docs/api/openapi.json` | `uv run python scripts/export_openapi.py` → 109,716 bytes, 23 paths, 40 schemas; `--check` → "up to date" |
| Project `CLAUDE.md` — commands (with PowerShell forms), architecture rules, scope and no-circumvention rules, definition of done | file written |
| Retro-fitted `scripts/backup_project.py` to the project's own standards: `pathlib` throughout, a `Fidelity` `TypedDict` replacing `dict[str, object]`, closure loop-variable binding, named constants for the entropy thresholds | `uv run mypy --strict` clean; `uv run ruff check` clean; `--dry-run` re-run → **209 files / 35.0 MiB, identical plan to the verified Stage 1 run**, nothing written |
| Added `src/robots_intel/py.typed` | `uv run mypy --strict scripts` resolves the installed package instead of skipping it |

**Gate 3 commands, run in this session**

| Command | Result |
|---|---|
| `uv run mypy --strict src scripts tests` | **Success: no issues found in 46 source files** |
| `uv run ruff check .` | **All checks passed!** |
| `uv run ruff format --check .` | **58 files already formatted** |
| `uv run lint-imports` | **Contracts: 4 kept, 0 broken** |
| `uv run pytest -q` | **18 passed** |
| `uv run python scripts/export_openapi.py --check` | **docs\api\openapi.json is up to date** |

**Not yet true, and deliberately so**

- Coverage is **49%** (`uv run pytest --cov`), below the 85% gate. Stage 3 ships declarations —
  models, enums, `Protocol`s — which have no behaviour to execute. The gate applies from Stage 5a.
- No adapter, repository, migration, job worker, CLI or dashboard exists yet. Every route answers
  **501**, by design.
- `/readyz` and `/metrics` are declared and answer 501; they gain their implementations in Stage 4.
- The default User-Agent still carries the `example.invalid` placeholder contact. `startup_warnings()`
  reports it and it must be replaced before any live run.
- Nothing has touched the network. No live retrieval has been attempted in any stage so far.

---

## Decisions

| # | Decision | Record |
|---|---|---|
| 1 | Python 3.12 + uv + FastAPI + SQLAlchemy/Alembic + Jinja2/HTMX; the legacy Node tree is read-only specification material, reimplemented not discarded | [ADR 0001](adr/0001-python-stack-and-legacy-node-as-reference.md) |
| 2 | Two-tier secret scanning; archived ZIPs never rewritten; test-fixture allow-list | [ADR 0002](adr/0002-backup-secret-scan-policy.md) |
| 3 | `git init` inside `robots-intelligence-platform/` only. The legacy tree, its parent and `backups/` stay untracked. Conventional commit after each verified green increment. | this file |
| 5 | No circumvention: honest identifying UA, one fixed `curl_cffi` profile, no rotation, stop on refusal | [ADR 0003](adr/0003-user-agent-and-adapter-profile-policy.md) |
| 6 | DB-backed asyncio job queue; no Celery, no Redis | [ADR 0004](adr/0004-db-backed-asyncio-job-queue.md) |
| 7 | Loopback-only by default; remote bind needs `allow_remote_bind` and a ≥32-char API key | [ADR 0005](adr/0005-api-authentication.md) |
| 8 | Jinja2 + HTMX dashboard, vendored pinned assets, no JS build step | [ADR 0006](adr/0006-dashboard-jinja2-htmx.md) |
| 9 | `httpx2` added as a dev dependency: `starlette.testclient` deprecates plain `httpx`, and `filterwarnings = ["error"]` turns that into a collection failure | this file |
| 4 | Backup includes `cloudflare-master-agent/data/` (historical validation data → Stage 2 fixture source) and `dist/*.zip` (the v3-crawler ZIP cannot be regenerated) | [ADR 0002](adr/0002-backup-secret-scan-policy.md), manifest |

---

## Open issues

1. ~~Gate 1 awaiting sign-off.~~ **Resolved:** reviewed, Stage 2 authorised.
2. **A first backup attempt was discarded.** The initial secret-scan configuration was too
   aggressive and corrupted the snapshot (136 robots product-token values in
   `data/robots/*.json`, the allow-listed `selfsigned-test.key`, and all four `dist/` ZIPs
   rewritten). That attempt was deleted and the scanner reworked — see ADR 0002. The
   delivered backup has 0 redactions and is byte-identical to the source.
3. **`cloudflare-master-agent/data/` is a JSON file store, not SQLite.** It holds scraped
   robots.txt bodies and crawl output. It is in the backup as fixture source material;
   Stage 2 must decide which parts become test fixtures, and no scraped page content may
   enter the new tree.
4. ~~Legacy test baseline not yet captured.~~ **Resolved:** 499/499 passing, recorded in
   `docs/AUDIT.md` §1.
5. **Scope conflict found in the legacy code.** `robots_checker_web/lib/probe.js` retries
   robots.txt with curl_cffi **impersonating Chrome** after a 403 or network error. The brief
   forbids this (no circumvention, fixed documented profile, honest UA, stop on refusal). Decision
   recorded in `docs/AUDIT.md` §9.2: the behaviour is not ported. Stage 3 owes an ADR on the
   UA/impersonation policy that states this explicitly.
6. **Two capabilities the brief requires do not exist in the legacy code** and so have no inventory
   entry to regress against: provider **IP-range lists** with versioned refresh and caching, and
   detection of the **Cloudflare-managed prepended robots.txt block** with managed vs
   origin-authored splitting. Both are new builds in Stage 6, not ports.
7. **`parser.js` carries a ReDoS risk and global mutable state** (R-01, R-02). The port must use a
   linear-time matcher with an adversarial-pattern time-bound test. Do not translate the regex
   approach.
8. **The legacy engine normalises percent-encoding in analysis but not in matching** (R-05), by
   design, to keep parity with `robots_checker_web`. The port unifies this; the one-off parity
   comparison against the stored fixtures must account for the difference rather than treat it as a
   port bug.
9. **`import-linter` cannot forbid a submodule of a third-party package.** `urllib.request` and
   `lxml.html` were both rejected as contract entries ("subpackages of external packages are not
   valid"), so the contracts forbid the whole `urllib` and `lxml` packages instead. That is
   stricter than intended but costs nothing: the domain needs neither.
10. **`scripts/` is now a package** (`scripts/__init__.py`), because the Stage 3 contract test
   imports `scripts.export_openapi` and mypy otherwise resolves the file under two module names.
   The scripts still run directly.
11. **Coverage is 49% and not gated yet.** It must reach 85% overall and 95% for `domain/robots`
   from Stage 5a onward. Do not relax the threshold; add tests.

---

## Notes for future sessions

- Operating rule: never claim something works without a command run in that session that
  proves it. Record the command and its result here.
- The legacy tree is read-only. Do not edit, move, reformat or delete anything in
  `cloudflare-master-agent/`, `robots_checker_web/`, `dist/`, `evidence/` or `backups/`.
- `backups/` is read-only by design. To make a new snapshot, re-run
  `scripts/backup_project.py`; it writes a new timestamped directory and ZIP rather than
  touching an existing one.
