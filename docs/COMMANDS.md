# Commands

Every command this project uses, what it does, and whether it was run on the development host.
Run everything from the repository root. The host is Windows 11 with Windows PowerShell 5.1,
Python 3.12.4 and uv 0.10.6 (`docs/WINDOWS.md` has the full setup and the Windows pitfalls).

"Verified" means the command was run on 2026-12-10 on that host and gave the result shown.
**Linux and macOS: UNVERIFIED.** The `Makefile` holds the same commands
(`tests/benchmarks/test_task_parity.py`), but `make` is not installed on the host, so it has
never been executed.

## First setup

```powershell
uv sync --all-extras                 # install exactly what uv.lock pins
Copy-Item .env.example .env          # then edit .env; never commit it
uv run alembic upgrade head          # create or upgrade the database
uv run robots-intel adapters         # which retrieval rungs work on this machine
```

Browser rungs are on by default and need their browsers: `uv run playwright install chromium` (a
large download; needs network access). Without one, that rung is skipped with its reason.

## Everyday commands

| Task runner | Plain command | What it does | Verified 2026-12-10 |
|---|---|---|---|
| `./tasks.ps1 help` | – | Lists every task | exit 0 |
| `./tasks.ps1 setup` | `uv sync --all-extras` | Installs from `uv.lock` | `--frozen --offline` form: exit 0 |
| `./tasks.ps1 lint` | `uv run ruff check .` | Lint | all checks passed |
| `./tasks.ps1 format` | `uv run ruff format .` | Formats (rewrites files) | `--check` form: 337 files formatted |
| `./tasks.ps1 typecheck` | `uv run mypy --strict src scripts tests migrations benchmarks` | Types | no issues, 281 files |
| `./tasks.ps1 imports` | `uv run lint-imports` | The four layering contracts | 4 kept |
| `./tasks.ps1 test` | `uv run pytest` | Tests; `live`, `browser`, `camoufox` deselected | see coverage row |
| `./tasks.ps1 nocrawl` | `uv run pytest -m nocrawl` | The scope harness | 627 passed, 2 skipped, 175 s |
| `./tasks.ps1 browser` | `uv run pytest -m "nocrawl and browser"`, then `-m browser` | Scope harness and adapter tests with a real Chromium | first step only: 23 passed, 21 skipped (Camoufox: "spawn UNKNOWN"); writes a new `var/screenshots/e2e-<time>-<id>/` (note 2) |
| `./tasks.ps1 cov` | `uv run pytest --cov --cov-fail-under=85`, then the parser gate below | Both coverage gates | 3,593 passed, 3 skipped, 94.43%, ~18 min |
| – | `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | Parser coverage gate (after `cov`) | 98% |
| `./tasks.ps1 openapi-check` | `uv run python scripts/export_openapi.py --check` | Fails if `docs/api/openapi.json` is stale | up to date |
| `./tasks.ps1 openapi` | `uv run python scripts/export_openapi.py` | Regenerates the OpenAPI document | not run (no API change) |
| `./tasks.ps1 migrate` | `uv run alembic upgrade head` | Migrations | on a scratch database: head `65f9f365e9b2` |
| `./tasks.ps1 adapters` | `uv run robots-intel adapters` | Which rungs are usable here | http, curl_cffi, playwright usable; camoufox launches only when `ROBOTS_INTEL__RETRIEVAL__CAMOUFOX_EXECUTABLE` names its real path (ADR 0031) |
| (none) | `uv run robots-intel egress` | The egress-region check (ADR 0030): VPN interfaces here and, if required, the country; exit 1 if a requirement is not verified | 2026-12-10: `not_checked`; Turbo VPN `TAP-Windows Adapter V9: down` |
| – | `uv run robots-intel version` | Version | `robots-intel 0.1.0` |
| `./tasks.ps1 smoke` | `uv run python scripts/smoke_check.py` | Builds the app and calls `/healthz`, `/readyz`, `/metrics` | see note 1 |
| `./tasks.ps1 run` | `uv run robots-intel serve` | The API and dashboard on `server.host`:`server.port`, default `127.0.0.1:8000`; no `--host` flag | yes (issue 46 change), see the PROGRESS entry |
| `./tasks.ps1 serve` | `uv run robots-intel serve --reload` | Development server | not run |
| `./tasks.ps1 package` | `uv build` | Wheel and sdist into `dist/` | `--offline -o <scratch>`: both built; see note 3 |
| `./tasks.ps1 audit` | `pip-audit` over the lockfile, then `bandit` | Dependency and code audit | bandit exit 0; pip-audit not run (network) |
| `./tasks.ps1 check` | everything CI runs, in CI's order | The full gate | each step run separately above |
| `./tasks.ps1 e2e` | `uv run pytest tests/e2e` | Browser end-to-end tests | not run this session; see note 2 |
| `./tasks.ps1 bench` | `uv run python -m benchmarks` | Fixture-only benchmarks | not run (minutes to hours; see `CLAUDE.md`) |
| `./tasks.ps1 clean` | – | **Deletes caches and every `var/*.db*` file** | not run; see the warning |

Pass extra arguments through `tasks.ps1` only as `--long-options`.

## Notes

1. **`smoke` against a database that was never migrated reports `/readyz` 503** with
   "no alembic_version row: run `uv run alembic upgrade head`". That is the intended answer, not a
   failure: run `migrate` first. `smoke_check.py` uses the configured database unless given
   `--database-url`.
2. **`e2e`, `browser` and `pytest -m "nocrawl and browser"` write screenshots.** Since
   2026-12-11 each test session writes a new `var/screenshots/e2e-<UTC time>-<id>/` directory
   and refuses to overwrite a file; earlier captures stay. Before that change, they were
   written to `var/screenshots/`, replacing the ones there: `tests/e2e/test_dashboard_browser.py` carries
   the `nocrawl` and `browser` markers, so any selection naming both runs it. Copy the folder
   elsewhere first if you need its files. (This was learned the hard way: the 2026-12-10 run of
   `-m "nocrawl and browser"` recorded above replaced the 2026-12-09 screenshots; see
   `docs/PROGRESS.md`.)
3. **Build release packages from a clean clone.** `uv build` in a working tree with untracked
   files can include them in the sdist (`docs/PROGRESS.md`, Stage 11 "What stays open").

## Warning: `./tasks.ps1 clean` deletes databases

`clean` removes `var/*.db*`, which includes the working database `var/robots_intel.db` (all
stored runs, evidence and history) and `var/dashboard_test.db`. It asks nothing. Copy `var/`
somewhere safe, or do not use `clean`, if those files matter.

## Running the server

`robots-intel serve` binds only the validated `server.host` (default `127.0.0.1`). A
non-loopback host is refused at start-up unless `server.allow_remote_bind=true` and
`server.api_key` are set, and any request from another machine gets 403 `remote_access_refused`
unless both are set (issue 46, resolved 2026-12-10). The API is documented in
`docs/api/GUIDE.md`.
