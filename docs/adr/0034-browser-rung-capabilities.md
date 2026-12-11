# ADR 0034 — Browser-rung capabilities: reuse, reliability, configuration, diagnostics

- Status: accepted (2026-12-11, uncommitted)
- Context: task "Camoufox capability enhancements"
- Related: ADR 0003 (fixed identity), 0009 (ladder), 0013 (browser leash), 0031 (Camoufox
  executable path), 0032 (automatic retrieval), 0033 (Cloudflare compatibility)

## Context

The task asked for nine capabilities on the browser rungs, Camoufox above all:

1. Python and Playwright integration;
2. JavaScript rendering on the permitted robots.txt URL;
3. response and content inspection;
4. diagnostic screenshots;
5. configurable headless mode;
6. browser configuration and timeouts;
7. lifecycle and cleanup;
8. launch reliability in PowerShell and the Claude desktop app;
9. reuse of existing browser binaries.

Camoufox stays the fourth rung. Automatic retrieval and the challenge stop are unchanged. No
stealth, spoofing, CAPTCHA solving or circumvention.

Inspection showed 1, 2, 3 and most of 7 already in place:

- Camoufox runs through Playwright (`AsyncNewBrowser`).
- JavaScript is on, but only the target document loads: the leash aborts every other request.
- The answer is classified by the shared evidence path.
- Each attempt gets a fresh context, which is closed afterwards, and `close_browser` tolerates a
  dead driver.

Inspection also found two **hazards in the camoufox package**, both reachable from this
platform's own code:

- **Silent download.** `pkgman.camoufox_path()` defaults to `download_if_missing=True`.
  `get_path`, `installed_verstr` and any launch without `executable_path` reach it, so an
  availability check or a launch on a machine with no build would download one: hundreds of MB,
  never approved. On this host that is the case for an ordinary PowerShell with no
  `camoufox_executable` set, because the build lives only in the MSIX package store.
- **Silent delete.** `camoufox_path()` first calls `multiversion.remove_incompatible_data()`,
  which runs `shutil.rmtree` on the whole cache directory (2.6 GB here) when a flag file is
  missing.

Other gaps:

- A failed launch left its Playwright node driver running.
- Every origin relaunched a browser already known to be broken: Camoufox's `spawn UNKNOWN`
  inside the desktop app costs a launch per origin.
- Headless mode and the launch timeout were hard-coded.
- Nothing captured what the browser actually rendered.

## Decision

1. **No download, no delete.**
   - The installed build is found with the read-only `multiversion.get_active_path()`.
   - Availability reads `version.json` beside the binary, as for a configured path.
   - Every launch resolves its executable first and passes `executable_path` explicitly, so the
     package's downloading lookup is never reached.
   - With no build: "no Camoufox build is installed; nothing is downloaded automatically".
   - A test booby-traps `CamoufoxFetcher.install`, `camoufox_path` and
     `remove_incompatible_data`.
2. **Launch reliability.**
   - `camoufox_launch_hint` recognises `spawn UNKNOWN` / "side-by-side". `msix_real_path` finds
     the build's real location under `AppData/Local/Packages/*/LocalCache/Local/...`. The hint
     names the setting and the path it found.
   - The hint is appended to `health()` and to the skip reason.
   - After a failed launch, the adapter reports that same failure for
     `retrieval.browser_launch_retry_seconds` (default 300; `0` retries every time) instead of
     launching again. The origin is never contacted either way.
3. **Lifecycle.** A failed launch closes the engine at once (driver stopped, state cleared), on
   both engines. A test proves the engine can launch again after `aclose`.
4. **Configuration.**
   - `retrieval.browser_headless` (default `true`) and `retrieval.browser_launch_timeout_seconds`
     (default 30, Playwright's own `timeout` launch option) apply to both engines.
   - `timeout` is the only option added to Camoufox's allow-list, a bound and not an identity.
   - Headed mode is recorded in the profile string and does not change the pinned fingerprint;
     a test compares the two fingerprints.
   - Headed mode is meant for watching a run locally. It is **not** a way to pass a
     headless-detection check: a challenge stops the ladder either way.
5. **Diagnostics, opt-in.** With `retrieval.browser_diagnostics_dir` set (absolute path), each
   answered browser attempt writes:
   - a viewport PNG;
   - a JSON summary: adapter, profile, UA, URLs, status, HTTP status, raw byte count, correlation
     id, rendered title, and rendered text length.

   Rules for the capture:
   - It is taken after the evidence is final, from the page already loaded. It requests
     nothing; the leash is still installed.
   - Each step is bounded to 5 s, and any failure is logged and swallowed, so a diagnostic
     never changes a status.
   - Files are created exclusively under random names, so nothing is ever overwritten.
   - Unset, nothing is written.

   A challenge page is photographed like any other answer, and the ladder still stops.

## Consequences

- The platform can no longer pull a browser build or erase the browser cache as a side effect of
  "is Camoufox usable?". On an ordinary PowerShell without `camoufox_executable`, Camoufox now
  reports *not installed* (with the hint) where before it would have downloaded a build.
- A broken browser install no longer costs one launch per origin.
- Diagnostics files are not referenced from stored evidence (no schema change). The summary carries
  the correlation id to join them. They are kept until the operator deletes them; there is no
  rotation.
- Addendum (2026-12-11, final completion pass):
  - The System page has a *Browser configuration* panel. It shows display mode, launch
    timeout, the wait after a failed launch, the Camoufox build source, and whether
    diagnostics are on, with their location and retention.
  - It also has a *Bot identity* row. That row says the bot is not Cloudflare-verified.
  - `GET /api/v1/adapters` redacts local paths from reasons: Playwright call logs and the MSIX
    hint name absolute paths.
  - The review launch script finds the existing builds itself, with process-scoped settings
    only, and refuses to start a second server.
- Unchanged: the fixed fingerprint, honest UA on the wire, allow-lists, ladder order, escalation
  rule, challenge stop, `browser_allowed_hosts`, `browser_concurrency`.
