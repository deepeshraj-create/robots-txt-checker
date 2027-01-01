# Running this project on Windows

Windows is the development host for this project, so this is the primary setup
guide rather than an appendix. Everything here was run on the machine the
project was built on; the versions below are what it actually reported, not
minimums copied from a README.

| Tool | Version here | Notes |
|---|---|---|
| Windows | 11, build 10.0.26300 | |
| Python | 3.12.4 (CPython, MSC v.1940, 64-bit) | `requires-python = "==3.12.*"` |
| uv | 0.10.6 | manages the venv and the lockfile |
| git | 2.47.0.windows.2 | |
| Windows PowerShell | 5.1.26100.9818 | `tasks.ps1` is written for 5.1 |

PowerShell 7 works too. `tasks.ps1` avoids every 7-only construct — no `&&`,
no ternary, no `??` — so it runs on both.

## Setup

```powershell
cd <repo>
uv sync --all-extras
Copy-Item .env.example .env
uv run alembic upgrade head
./tasks.ps1 check
```

`./tasks.ps1 check` runs exactly what CI runs, in CI's order. If it is green,
CI will be green for the same reasons.

To see the application answer:

```powershell
./tasks.ps1 smoke
```

```powershell
./tasks.ps1 serve
```

## Things that bite on Windows, and what this project does about them

### The project path contains spaces

The project lives under a folder whose path has a space in it (for example `D:\Work Area\project`). Unquoted paths break
silently, which is why:

- no code shells out to copy or move files;
- `tasks.ps1` uses `-LiteralPath` everywhere;
- every path in Python goes through `pathlib`, and no separator is hard-coded.

If you invoke a tool by hand, quote the path.

### Long paths

Windows still refuses paths over 260 characters unless the process opts in.
`scripts/backup_project.py` has a `longpath()` helper that prefixes `\?\` for
exactly this reason; it matters when copying `node_modules` out of the legacy
tree. Nothing in `src/` builds paths that deep, but if you add something that
walks a vendored dependency tree, use that helper.

Enabling long paths system-wide is worth doing anyway (needs an elevated shell):

```powershell
Set-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' -Name 'LongPathsEnabled' -Value 1
```

### Line endings

`.gitattributes` pins them: `*.ps1` is CRLF, text files are LF in the
repository. Git will warn `CRLF will be replaced by LF` when committing — that
is the rule working, not a problem. Do not set `core.autocrlf` globally to
something else for this repository.

### `tasks.ps1` is ASCII on purpose

Windows PowerShell 5.1 reads a BOM-less script as ANSI, not UTF-8, so an em
dash in a help string renders as mojibake. `tasks.ps1` contains no character
above U+007F. Python files have no such restriction — they are UTF-8 by
language definition.

### SQLite file locking

SQLite on Windows holds the database file open more tenaciously than on Linux.
Two consequences:

- `./tasks.ps1 clean` can fail with "file in use" if a `uvicorn` or a test run
  is still alive. Stop it first.
- the WAL files (`*.db-wal`, `*.db-shm`) are part of the database. Deleting the
  `.db` alone leaves them behind; `clean` removes all three.

The engine sets `busy_timeout=10000`, so brief contention waits rather than
failing. If you see `database is locked` anyway, something is holding a write
transaction open far longer than it should.

### `:memory:` databases and concurrency tests

A SQLite `:memory:` database with SQLAlchemy's `StaticPool` pins a *single*
connection, shared by every session. That makes it fast and perfect for most
tests, and useless for testing concurrency: two "workers" sharing one
connection cannot race. The `file_engine` / `file_uow` fixtures in
`tests/conftest.py` exist for the tests where concurrency *is* the behaviour
under test. This is not a Windows quirk, but it is the one that cost the most
time, so it is written down here too.

### Terminal encoding

`PYTHONUTF8=1` is set in CI and is worth setting locally:

```powershell
[Environment]::SetEnvironmentVariable('PYTHONUTF8', '1', 'User')
```

Without it, printing a robots.txt that contains Latin-1 or CJK bytes to the
console can raise `UnicodeEncodeError` on the legacy code page. The parser
itself never depends on the console encoding — it works on bytes — but the CLI
prints.

### Node's `NODE_USE_SYSTEM_CA`

Only relevant to the legacy tree (`../cloudflare-master-agent`), which is
read-only reference material. Noted because it was a real time sink: on this
machine Node needed `NODE_USE_SYSTEM_CA=1` to trust the corporate TLS chain.
The Python stack here uses `certifi` through `httpx` and does not need it. If
you hit a TLS failure against an internal host, that is the thread to pull.

### Browser adapters

Playwright and Camoufox are on by default (ADR 0036), but each is an optional extra whose browser
is a separate download. Until it is there, that method is skipped and the reason is recorded:

```powershell
uv sync --extra playwright
uv run playwright install chromium
```

The downloads are large and can be blocked by corporate networks. Every adapter
reports `availability()` rather than failing at import, the browser test markers
(`browser`, `camoufox`) are deselected by default, and `docs/LIMITATIONS.md`
records honestly whether they were ever exercised here.

## The tasks

`./tasks.ps1 help` lists them. The ones used most:

| Task | What it runs |
|---|---|
| `install` | `uv sync --all-extras` |
| `check` | lint, format check, types, layering, OpenAPI freshness, nocrawl, tests |
| `nocrawl` | `pytest -m nocrawl` — the scope harness on its own |
| `cov` | the coverage gate |
| `migrate` | `alembic upgrade head` |
| `revision "msg"` | autogenerate a migration |
| `smoke` | build the app and call `/healthz`, `/readyz`, `/metrics` |
| `serve` | `robots-intel serve --reload`: `server.host`:`server.port` (127.0.0.1:8000), reload on |
| `audit` | `pip-audit` over the lockfile, then `bandit` over `src` |
| `clean` | caches and local database files |

Every one of them is also a plain `uv run` command, listed in `CLAUDE.md`, so
nothing here is only reachable through the runner.
