# ADR 0031: Name the Camoufox binary by its real path

Status: proposed (awaiting review)

## Context

The Camoufox rung has never launched on the development host. Every attempt failed with
`BrowserType.launch: spawn UNKNOWN`. `camoufox.py` and `docs/REVIEW_GATES_6_7_8.md` §1 already
pointed at the cause: the build was fetched from inside the Claude desktop app, which is
MSIX-packaged, so its `%LOCALAPPDATA%` writes are redirected into the package store.

Re-measured on 2026-12-10 (evidence kept in the review folder
`robots-dashboard-review-2026-12-10/`):

| Where the launch ran | Binary | Result |
|---|---|---|
| inside the app (Bash tool) | package default (`camoufox.pkgman.launch_path()`) | `spawn UNKNOWN` |
| ordinary PowerShell (Terminal tab) | package default | `CamoufoxNotInstalled`: no build at the real `%LOCALAPPDATA%\camoufox` |
| ordinary PowerShell | real path `%LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\camoufox\...\158.0.1-beta.41-2644bd14\camoufox.exe` | launched 158.0.1-beta.41, fetched loopback `/robots.txt` (200, 248 bytes, one request), closed |

`Get-Item ...\camoufox.exe` from inside the app reports `Target` = that package path. So the
binary, its architecture and its integrity are fine. The launch fails only when the binary is
reached through the redirected path. Playwright's Chromium has the same split: it is present only
in the package store, and the server started from an ordinary terminal reports "the chromium
binary is not installed".

## Options

1. **Fetch the browsers again from an ordinary terminal** (`uv run camoufox fetch`,
   `uv run playwright install chromium`). This is the durable fix, but it downloads about
   1.3 GB, so it is the operator's decision, not a code change.
2. **Copy the package-store builds to the real `%LOCALAPPDATA%`.** This installs software
   into the user profile behind the operator's back. Rejected.
3. **An operator setting naming the binary**, passed to Camoufox as `executable_path`.

## Decision

Option 3, with option 1 documented as the durable fix.

- `retrieval.camoufox_executable` (env `ROBOTS_INTEL__RETRIEVAL__CAMOUFOX_EXECUTABLE`) must be
  an absolute path whose file name is `camoufox.exe` or `camoufox`. A blank value means the
  package default.
- `CamoufoxEngine.executable` passes it as `executable_path`. `executable_path` is added to
  `ALLOWED_LAUNCH_OPTIONS`. It says *where* the one fixed build is, never *who* it presents:
  the fingerprint, OS, humanise and geoip options are unchanged, and
  `test_a_configured_executable_changes_where_not_who` asserts that the only difference is
  the path.
- `availability()` still launches nothing. For a configured path it reads `version.json`
  beside the binary.
- The launch tests read the setting through `Settings` (`tests/conftest.py`
  `configured_camoufox_executable`), so the `camoufox`-marked tests launch the real build when
  the operator names it.
- Playwright needs no code change: Playwright itself reads `PLAYWRIGHT_BROWSERS_PATH`. The
  review start script sets it to the package store's `ms-playwright` folder.

## Consequences

- From an ordinary terminal with the setting, Camoufox is operational. The `camoufox`-marked
  tests and the no-crawl scope harness run against the real browser; results are in
  `docs/PROGRESS.md`.
- From inside the desktop app the launch still fails with `spawn UNKNOWN`. Those tests skip
  and print that reason, as before.
- The package-store path belongs to the desktop app: uninstalling or resetting the app
  deletes it. Until the operator fetches the browsers from an ordinary terminal, a Camoufox
  run depends on that folder (`docs/LIMITATIONS.md` §2.41).
- No stealth option was added. `FORBIDDEN_LAUNCH_OPTIONS` is unchanged.
