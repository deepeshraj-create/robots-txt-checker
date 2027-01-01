# Setup

How to install the Robots.txt Intelligence Platform from a checkout and get to a working
dashboard. `docs/COMMANDS.md` lists every command and when it was last verified;
`docs/WINDOWS.md` covers the Windows pitfalls (paths with spaces, long paths, SQLite locking,
browsers inside the Claude desktop app).

Verified on the development host only: Windows 11, Windows PowerShell 5.1, Python 3.12.4,
uv 0.10.6. **Linux and macOS are unverified.**

## 1. Prerequisites

- **Python 3.12** (`requires-python = "==3.12.*"`).
- **uv** (the project is locked with `uv.lock`; plain `pip` is not supported).
- **Git**, to obtain the source.
- For the two browser methods, which are on by default: a Playwright Chromium and a Camoufox
  build. They are large downloads and need network access. Without them the tool works, and each
  of those methods is skipped with its reason. The platform never downloads or deletes a browser itself
  (ADR 0034).

## 2. Install

```powershell
uv sync --all-extras              # exactly the versions uv.lock pins
Copy-Item .env.example .env       # then edit .env; never commit it
```

Every setting is documented in `.env.example`. Settings are read only by `src/robots_intel/config.py`,
from `ROBOTS_INTEL__<SECTION>__<NAME>` variables or `.env`. Before any live run set at least:

- `ROBOTS_INTEL__RETRIEVAL__USER_AGENT` — an honest identifying User-Agent with **your** contact
  URL. The shipped value uses the placeholder `example.invalid`; the System page warns until it is
  replaced. A browser-like User-Agent is refused at start-up (ADR 0003).
- `ROBOTS_INTEL__DATABASE__URL` — defaults to a SQLite file under `var/`.

## 3. Database

```powershell
uv run alembic upgrade head
```

`/readyz` answers 503 until the schema is at the migration head.

## 4. Check what can run here

```powershell
uv run robots-intel version       # version and the configured User-Agent
uv run robots-intel adapters      # which of http, curl_cffi, playwright, camoufox are usable
```

Optional browser installs (network): `uv run playwright install chromium`. A Camoufox build that
was fetched inside the MSIX-packaged Claude desktop app launches only by its real path: set
`ROBOTS_INTEL__RETRIEVAL__CAMOUFOX_EXECUTABLE` (ADR 0031). A rung that cannot launch is reported as
not usable; it is never silently skipped. After a failed launch it is tried again once
`ROBOTS_INTEL__RETRIEVAL__BROWSER_LAUNCH_RETRY_SECONDS` (300 by default) have passed.

All four methods are on by default and are tried in that order (ADR 0036). Two settings narrow the
browsers: `ROBOTS_INTEL__RETRIEVAL__BROWSER_ALLOWED_HOSTS` limits both to the sites it lists, and
`ROBOTS_INTEL__RETRIEVAL__CAMOUFOX_PUBLIC_HOSTS=false` keeps Camoufox on this machine until sites
are listed.

## 5. Start the dashboard

```powershell
uv run robots-intel serve
```

The API and dashboard listen on `server.host`:`server.port`, by default `127.0.0.1:8000`. There is
no `--host` flag. Binding anything other than loopback needs `server.allow_remote_bind=true` **and**
`server.api_key`; without both, start-up is refused, and a request from a non-loopback peer is
answered 403 (ADR 0005, issue 46). Open `http://127.0.0.1:8000/dashboard`.

Health: `GET /healthz` (process up) and `GET /readyz` (database reachable, migrations at head).

## 6. Verify the installation

```powershell
uv run pytest -m nocrawl          # the scope harness: proves nothing but /robots.txt is requested
uv run pytest                     # the default suite (live, browser and camoufox deselected)
```

## What setup does not do

- It does not make the bot Cloudflare-verified. That needs Web Bot Auth or a published static
  egress plus the site owner's registration (`docs/VERIFIED_BOTS_REQUIREMENTS.md`).
- It does not open the dashboard to the network. See step 5.
- It does not install browsers, set machine-wide variables or change any system setting.
