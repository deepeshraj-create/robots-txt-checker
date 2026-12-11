# Review — Gates 6, 7 and 8, the Camoufox launch failure, open issues 28–33

> Release note (2026-12-11, open issue 47): the Windows profile name in the paths below was
> replaced with `<user>`. Nothing else in this review record was changed.

- **Date:** 2026-12-06. **Reviewed tree:** commit `f5c0493` (Stage 8 complete), plus the one
  intentional uncommitted review-checkpoint note in `docs/PROGRESS.md`. **Final pre-Stage 9
  verification (§7–§11):** re-run on commit `11139ca` (the issue 35 fix), same day.
- **Scope:** review and diagnosis only. No implementation file was changed, no skip marker was
  removed, no project dependency was changed, Stage 9 was not started.
- **Evidence rule:** every finding names the command or artefact it rests on. Anything not run in
  this review says so.

---

## 1. Camoufox: exact error and root cause

### 1.1 The error, as captured on 2026-12-06

`uv run pytest -m browser -q -rs` → **55 passed, 21 skipped, 3049 deselected** (185 s). All 21
skips carry one reason:

```
SKIPPED [1] tests\nocrawl\test_per_adapter_scope.py:133: camoufox will not launch here:
Error: BrowserType.launch: spawn UNKNOWN
```

Launching the same executable directly (PowerShell `Start-Process ... -ArgumentList -version`):

```
The application has failed to start because its side-by-side configuration is incorrect.
```

Windows Application log, provider `SideBySide`, event 33, at the same minute:

```
Activation context generation failed for "C:\Users\<user>\AppData\Local\camoufox\camoufox\Cache\
browsers\official\158.0.1-beta.41-2644bd14\camoufox.exe". Dependent Assembly mozglue,
language="*",type="win32",version="1.0.0.0" could not be found.
```

The "Couldn't load XPCOM." dialog seen during this review was **not** this failure. It came from
an isolated two-file test copy (`camoufox.exe` + `mozglue.dll` only, no `xul.dll`) made by the
diagnosis in §1.3: there the side-by-side step succeeded and Firefox then failed, as expected,
to find XPCOM in `xul.dll`.

### 1.2 Root cause

**An environment issue, not an implementation defect and not a broken download.**

The Claude desktop app is an MSIX-packaged app. Every process started from it (this agent's
shells, `uv`, `pytest`, Playwright) has its writes to `%LOCALAPPDATA%` **redirected** into the
package's private store. `python -m camoufox fetch`, run from inside the app, therefore put the
browser physically at

```
C:\Users\<user>\AppData\Local\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\camoufox\camoufox\Cache\
```

while the packaged process sees it at `C:\Users\<user>\AppData\Local\camoufox\camoufox\Cache\`.
Camoufox's `camoufox.exe` carries an embedded manifest that declares a private side-by-side
assembly, `mozglue` (`<dependentAssembly><assemblyIdentity type="win32" name="mozglue"
version="1.0.0.0" language="*"/>`). Windows builds that activation context in a system
component that does not see the package's redirected view, so it probes
`...\AppData\Local\camoufox\...\mozglue.dll` on the real disk, finds nothing there, and refuses
to start the process. Playwright reports that as `spawn UNKNOWN`.

Chromium is unaffected because its executable declares no private assembly.

### 1.3 Evidence (each step run in this review; the original install was never modified)

| # | Check | Result |
|---|---|---|
| 1 | Installed versions | Python 3.12.4 (64-bit), `camoufox` 0.5.9, `playwright` 1.62.0, `pyee` 13.0.1, `greenlet` 3.5.6. Active build `158.0.1-beta.41` (`config.json`), version.json SHA-256 `2644bd14…`; Windows 11 build 26300.9974 |
| 2 | Is the build complete and one build? | 2241 files, 2.4 GB (2.0 GB fonts); `mozglue.dll`, `xul.dll`, `vcruntime140*.dll`, `msvcp140*.dll` all present **in the build directory** (the VC++ runtime is bundled) |
| 3 | Manifests | `camoufox.exe` RT_MANIFEST id 1 declares `mozglue`; `mozglue.dll` RT_MANIFEST id 2 declares `assemblyIdentity name="mozglue" version="1.0.0.0"`. Byte-for-byte the same structure as the installed Mozilla Firefox 161.0.1, which launches (`firefox.exe -version` → exit 0) |
| 4 | Signing / Smart App Control / Code Integrity | Camoufox binaries `NotSigned`, Firefox's `Valid`; Smart App Control **off** (`VerifiedAndReputablePolicyState` 0); no Code Integrity event names camoufox or mozglue. Not the cause |
| 5 | Case sensitivity, AppCompat shims, IFEO | Case-sensitive flag disabled on every directory checked; no AppCompat layer or IFEO entry for camoufox. Not the cause |
| 6 | Complete copy of the **same** build, elsewhere | `robocopy` of the whole build (with and without fonts) into the session scratch directory, under three directory names including the original's name and a mirrored path suffix: `camoufox.exe -version` → `Camoufox Camoufox 158.0.1-beta.41`, exit 0, every time |
| 7 | ACL difference | The original inherits an AppContainer capability SID `S-1-15-3-3557520199-…` from an explicit ACE on `C:\Users\<user>\AppData`. Granting that same ACE on a scratch copy: still launches. Not the cause |
| 8 | Where the file really is | `fsutil hardlink list` on the original `camoufox.exe` and `mozglue.dll` returns `\Users\<user>\AppData\Local\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\camoufox\...`; `fsutil file queryfileid` on both paths gives the **same file id** |
| 9 | Same file, real path | `...\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\camoufox\...\camoufox.exe -version` → **exit 0, `Camoufox Camoufox 158.0.1-beta.41`**. Same file via the redirected path → side-by-side error. This is the decisive test |
| 10 | The test suite, same build by its real path | Diagnostic only: a pytest plugin kept in the session scratch directory (not in the project) pointed `camoufox.pkgman.INSTALL_DIR` and `camoufox.multiversion`'s paths at the real path; nothing written. `uv run pytest -p cf_realpath_diag -m browser -q -rs` → **76 passed, 0 skipped, 0 failed** (534.7 s). Baseline run the same day: 55 passed, 21 skipped |

Cross-pair tests (Camoufox exe with Firefox's `mozglue.dll` and the reverse) were also run in
step 6's first round. They mix unrelated builds, prove nothing beyond step 6, and are not relied
on. Two-file copies started a stray `firefox.exe` from the scratch copy; it was stopped and no
process from the scratch copies remains.

### 1.4 What the numbers mean

- The **21 browser tests remain unexecuted in the project's normal configuration**. In the
  diagnostic run they include the Camoufox nocrawl scope cases, which passed: only
  `/robots.txt` was requested and no bait was hit. The 76/76
  result shows the adapter and the scope harness work with a real Camoufox when the browser is
  launched by its real path. It is a diagnostic result, run through a scratch-only plugin, and
  is not recorded as a gate result.
- `-m camoufox` (the adapter's own launch tests): see §1.6 — one real defect found.

### 1.5 Safest fix (none applied — each needs the user's approval)

In order of preference:

1. **Run Camoufox outside the packaged app's process tree.** From an ordinary Windows Terminal
   / PowerShell (not one started by the Claude desktop app), in the project directory:
   `uv run python -m camoufox fetch` (downloads ~1.3 GB into the real `%LOCALAPPDATA%\camoufox`,
   the supported location), then `uv run pytest -m browser -q -rs` and
   `uv run pytest -m camoufox -q -rs`. No project change, no file copying, the library's own
   install procedure. Cost: a second copy of the browser on disk; the copy inside the package
   store stays where it is.
2. **Linux CI** (§2): the intended home for these tests; needs a git remote.
3. Not recommended: copying the package-store build to the real path by hand, hard-linking it,
   or adding an executable-path override to the adapter only to suit this host. The first two
   are manual DLL placement; the third is an implementation change for an environment quirk.

None of these touches fingerprinting, stealth, challenge handling or circumvention.

### 1.6 `-m camoufox` marker run

Both runs 2026-12-06, same build, same day:

| Run | Result |
|---|---|
| `uv run pytest -m camoufox -q -rs` (normal configuration) | **28 skipped**, each `Camoufox will not launch on this host: Error: BrowserType.launch: spawn UNKNOWN` |
| Same, with the scratch-only real-path plugin | **27 passed, 1 failed** (650.96 s) |

**The failure is a real implementation defect, hidden until now because Camoufox had never
launched:**

```
tests/integration/test_camoufox_adapter.py:287
test_the_user_agent_on_the_wire_is_ours_not_the_generated_identitys
E  - RobotsIntelTest/1.0 (+https://example.invalid/robots-intelligence-bot)
E  + Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0
```

The Camoufox rung sends **a browser User-Agent, not ours**. The adapter sets the honest
User-Agent on the Playwright context (`infrastructure/retrieval/browser.py`, `new_context(
user_agent=...)`), and `camoufox.py`'s docstring claims that is enough; with Camoufox it is not —
Camoufox overrides the navigator identity below Playwright. This breaks the project's own rule
(CLAUDE.md "No circumvention", ADR 0003: an honest identifying User-Agent on every rung), and the
test written to catch exactly this caught it.

- **Exposure so far: none.** The request went only to the loopback fixture server.
  `retrieval.enable_camoufox` defaults to `False`, and when on with no
  `browser_allowed_hosts` the rung serves loopback only; no real origin has ever been sent this
  header, because Camoufox has never launched outside this diagnostic.
- **Severity: high** for the Camoufox rung: it must not be enabled for any real host until fixed.
- **Recommended fix (not applied; implementation change, needs approval):** make the rung put
  our User-Agent on the wire at a level Camoufox cannot override — for example the
  `navigator.userAgent` key of Camoufox's own config together with the request headers in the
  route handler — and keep `test_the_user_agent_on_the_wire_is_ours_not_the_generated_identitys`
  as the proof. If that cannot be made to hold, disable the rung (refuse `enable_camoufox`)
  rather than ship a browser identity. Proposed **open issue 35**.
- **Status: fixed and committed, `11139ca`** (`fix(browser): enforce configured user agent on
  intercepted requests`). Re-verified on that commit in §7. History of the fix: Mechanism
  measured with a loopback probe: Camoufox sets `navigator.userAgent` to ours but the intercepted
  request carries `... Firefox/158.0`; `route.fetch()` without headers forwards that, with
  explicit headers the server receives ours. The leash now passes
  `headers=honest_request_headers(route.request.headers, user_agent)` on every hop (an empty
  User-Agent is refused before anything is sent); browser adapter version 1.1.0. Results: new
  `tests/integration/test_browser_user_agent.py` (default suite, no browser) passes; Chromium
  `test_browser_adapter.py` 33 passed; real-launch `-m camoufox` **29 passed, 0 failed**; default
  suite 3047 passed, 2 skipped; `-m browser` (normal configuration) 56 passed, 21 skipped.
- The other 27 Camoufox tests passed with a real launch: the fixed fingerprint, the launch-option
  gate, the scope leash (only `/robots.txt` requested, no bait hit) and health reporting.

---

## 2. Can the browser tests run in Linux CI?

**Very likely yes. Not proven: CI has never run (no git remote, open issue 12).**

- The root cause above is Windows MSIX file-system redirection. It cannot occur on a Linux runner.
- `.github/workflows/ci.yml` already has `camoufox-scope` (ubuntu-latest): `uv python install 3.12`,
  `uv sync --all-extras --frozen`, `uv run python -m camoufox fetch` (allowed to fail),
  `uv run robots-intel adapters`, then `pytest -m "nocrawl and camoufox" -v -rs` and
  `pytest -m camoufox -v -rs`. It is allowed to skip and prints every skip reason.
- Gaps found in review (recommendations, not applied):
  1. Camoufox is a Firefox build and needs Firefox's shared libraries on Linux (GTK 3, libX11/
     xcb, libasound, dbus-glib and so on). The job installs none. GitHub's ubuntu-latest image
     usually has them because it ships browsers, but that is an assumption. Add
     `uv run playwright install-deps firefox` before the fetch so the libraries are installed
     explicitly.
  2. The 21 tests are `browser`-marked and parametrised by adapter: in the Chromium job
     (`pytest -m browser`) the Camoufox cases skip because Camoufox is not fetched there; they run
     in `camoufox-scope`. That is the intended split; worth one comment in the workflow.
  3. `camoufox fetch` downloads from GitHub releases; set `GITHUB_TOKEN` for the step to avoid
     anonymous rate limits.
  4. Pin the fetched build (it is chosen by the installed `camoufox` package's version rules)
     and print it, so a CI pass is tied to a build.
- A local Linux check is possible here before any remote exists: WSL `Ubuntu` and Docker
  Desktop are installed (both stopped). Running the job's steps in either needs downloads (uv,
  Python 3.12, dependencies, ~1.3 GB browser) — needs approval.

---

## 3. Gate reviews

Legend used below. **Verified:** a command run on this host passed. **Fixtures:** proven
against recorded or constructed inputs only. **Live:** checked against a real external service.

### 3.1 Gate 6 — Master Agent (brief §7.4; gate: "every capability in the inventory has a passing regression test")

- **Implemented (6a–6e):** provider detection (graded, never `CONFIRMED`), challenge
  classification by signature, the Cloudflare-managed robots.txt split, DNS/TLS/network
  diagnostics, HTTP/header/rate-limit diagnostics, browser and JavaScript diagnostics, root cause
  and recovery planning, the wired Master Agent, IP intelligence for the configured egress IP.
- **Tests run at the gate (PROGRESS "Gate 6 — commands run"):** first full run 1 failed (issue
  28), second 2601 passed, 2 skipped; coverage 92.61%, `domain/robots` 98%; nocrawl 477 passed,
  2 skipped; browser 54 passed, 20 skipped (Camoufox); mypy, ruff, contracts, OpenAPI clean.
- **Fixtures only:** every provider, challenge, DNS, TLS and managed-block signal
  (LIMITATIONS §2.10, §2.11, §2.13). IP intelligence has never asked a real provider (§2.16a).
- **Live:** none. One request to `https://1.1.1.1/robots.txt` in Stage 5 is the only live
  traffic in the tree's history (§2.1).
- **Against the spec:** the gate criterion is met **except R-10** — 58 of 59 audited ids have a
  passing test; R-10 is a Stage 10 benchmark property and is documented as deferred. Provider
  IP ranges "periodically refreshed and cached, with version recorded" and real-world signature
  accuracy are unmeasured. **Assessment: passes its own criterion with one documented
  exception; correctness against real Cloudflare/Akamai responses is unproven.**

### 3.2 Gate 7 — Discovery + History (§7.2, §7.6; gate: "tests with recorded responses, never live in CI")

- **Implemented (7a–7e):** variants; discovery from Sitemap/Host/redirect evidence (one hop);
  crt.sh and the newest Common Crawl index (off by default); Wayback CDX + `id_` replay and
  Common Crawl robots.txt records; snapshot selection; per-bot diffs and the policy timeline;
  history wired into runs (input origins only), the report, the CLI and two API routes.
- **Tests at the gate:** 2883 passed, 2 skipped; coverage 93.33%, `domain/robots` 97%; nocrawl
  531 passed, 2 skipped; browser 55 passed, 21 skipped; static checks clean; `-m live` collects
  5 tests, all deselected by default and in every CI job.
- **Fixtures:** cassettes recorded live **once**, 2026-12-05 (`example.com`, `www.iana.org`);
  the run/report/CLI/API paths use constructed archive answers (issue 29).
- **Live:** only the one-time cassette recordings. crt.sh and Common Crawl were flaky (502/504)
  when recorded. No end-to-end run with history or third-party discovery against a real origin.
- **Not built:** passive DNS (no key or provider) — §7.2 says "where an API key is configured",
  so its absence is within spec, and its switch warns at startup.
- **Against the spec:** **met.** The criterion is about recorded responses and keeping CI
  offline, and both hold. Freshness of the recordings and real-archive behaviour are open
  (issue 29, LIMITATIONS §2.16d/e).

### 3.3 Gate 8 — Analysis (§7.5 full; gate: "coverage ≥ 95% on `domain/robots`; RFC/Google example fixtures pass; property tests pass")

- **Implemented (8a–8d):** per-rule analysis; the 20-bot catalogue with per-bot verdicts under
  each bot's profile; extension directives; RFC/Google fixtures; reference-matcher and protego
  properties; two RFC 9309 encoding fixes (parser 1.1.0); indexed rule analysis.
- **Tests at the gate:** 3035 passed, 2 skipped; 94.12% overall; `domain/robots` **98%**; 48
  fixture tests pass; all property tests pass; nocrawl 547 passed, 2 skipped; browser 55 passed,
  21 skipped; static checks clean.
- **Fixtures:** published RFC/Google examples (transcribed); protego is a second implementation,
  not ground truth; generated files for performance.
- **Live:** none needed or made.
- **Spec gaps found in this review (not previously recorded):**
  1. **Content-Signal `use`.** §7.5 asks for Content-Signal "parsed into search / ai-input /
     ai-train / use". `ContentSignals` (`domain/robots/models.py`) has `search`, `ai_input`,
     `ai_train` and `raw_values`; a `use=` value is kept in `raw_values` but not parsed into a
     field. Small and additive. **Proposed open issue 34.**
  2. **Bot catalogue verification** — every entry is marked `unverified` as §7.5 instructs when
     an entry cannot be verified (issue 31). That satisfies the letter of the spec; the facts
     themselves are unchecked.
- **Against the spec:** the three numeric/fixture/property criteria are **met**. "§7.5 full" is
  met **except the Content-Signal `use` field** (gap 1).

---

## 4. Open issues 28–33

| # | Issue | Impact | Severity | Recommended resolution | Blocks a release? |
|---|---|---|---|---|---|
| 28 | Intermittent aiosqlite worker-thread exception | A green suite can go red at random (seen twice: Gate 6 first run, Stage 8c first run); masks real failures, erodes trust in CI | Medium | Reproduce with `-p no:randomly` repeated and `PYTHONTRACEMALLOC=20`; find the engine or connection not disposed (likely an `AsyncEngine` without `dispose()` in a fixture or the operational-routes app lifespan) | **Yes**, for a CI-gated release: a flaky required job must be fixed or quarantined with a tracked reason |
| 29 | No history run against a real archive | Real archive behaviour (redirect folding, 5xx, rate limits) proven only through one dated recording | Medium | One opt-in live run: `uv run robots-intel analyse https://example.com --history`, record the outcome; re-record cassettes periodically | **No** for an off-by-default feature; **yes** before history is advertised or enabled by default |
| 30 | Coverage blind spot under `httpx.ASGITransport` | Route coverage understated; risk of false confidence or false alarms in the 85% gate | Low | Investigate coverage `concurrency = ["thread", "greenlet"]` or the transport's task context; keep testing use cases directly meanwhile | No |
| 31 | Bot catalogue unverified | Wrong operator facts or documentation URLs could mislead a reader; verdicts are unaffected | Medium | Check each of the 20 operators' pages; set `verified: true` and the date per entry | **Yes** for a release that presents the catalogue as reference data; no for internal use |
| 32 | Performance measured on generated files only | Unknown cost on large real files; `conflicts_with` output is quadratic for thousands of identical opposite pairs by design | Low | Stage 10 benchmark on real large robots.txt files, with a size or output cap if needed | No (Stage 10 owns it) |
| 33 | Stage 8 results not in the API | API clients cannot get rule analysis, per-bot policies or extensions | Low now, High for Stage 9 | Stage 9 scope (ADR 0020 §6–7) | Yes for a 1.0 that promises an API; it is Stage 9's job, not a defect |

Related, not in 28–33: **proposed issue 35 — the Camoufox rung sends a browser User-Agent**
(§1.6): **high**, blocks enabling Camoufox for any real host, found by the first real launch.
*(Since fixed in `11139ca`; see §1.6 and §9. Sections 4–6 are kept as written at the time.)*
**Issue 19** (Camoufox never launched) now has a proven root cause (§1);
**issue 12** (CI has never run) is what keeps §2 unproven; proposed **issue 34** (Content-Signal
`use`).

---

## 5. Recommended next actions, in priority order

1. **Fix or disable the Camoufox User-Agent defect** (proposed issue 35, §1.6) before the rung
   is enabled anywhere. Until then keep `retrieval.enable_camoufox` off.
2. **Decide the Camoufox route** (§1.5): run `camoufox fetch` and the two Camoufox suites from a
   normal terminal outside the Claude app, and record the result as a real launch; or accept CI
   as the only Camoufox host.
3. **Add a git remote and let CI run once** (issue 12), with `playwright install-deps firefox`
   added to the Camoufox job. This turns §2 from "very likely" into a recorded result.
4. **Fix issue 28** before relying on CI as a gate.
5. **Close the §7.5 gap**: parse Content-Signal `use` (proposed issue 34): a small, additive
   domain change with a test.
6. **Verify the bot catalogue** (issue 31), entry by entry.
7. One opt-in live history run (issue 29).
8. Then Stage 9, which also absorbs issue 33.

## 6. Ready for Stage 9?

**Technically yes, with conditions.** Gates 6, 7 and 8 meet their own criteria, with these
documented exceptions: R-10 deferred to Stage 10 (Gate 6), Content-Signal `use` not parsed
(Gate 8). One real defect was found outside the gate criteria: the Camoufox rung's User-Agent
(proposed issue 35); it is off by default and does not block Stage 9's application layer, but it
blocks enabling Camoufox. Recommended before starting: items 1–5 above, because Stage 9 adds jobs and an API on top of a CI that has never run and a
suite with one intermittent failure. Stage 9 starts only on the user's explicit authorisation.

---

## 7. Final pre-Stage 9 verification (2026-12-06, HEAD `11139ca`)

Branch `master`; HEAD `11139ca fix(browser): enforce configured user agent on intercepted
requests`, parent `f5c0493`. No git remote. Uncommitted, intentionally: `docs/PROGRESS.md` (the
user's 13-line checkpoint note, plus this review's entry below it), `docs/LIMITATIONS.md`, and
this file (untracked). No code, test or configuration file was changed by this verification.

### 7.1 Validation results, all run on `11139ca` this day

| Check | Command | Result | Stage 8 baseline |
|---|---|---|---|
| Full suite + coverage gate | `uv run pytest --cov --cov-fail-under=85 -q -rs` | **3047 passed, 2 skipped**, 90 deselected, exit 0 (417 s); **94.36%** | 3035 passed, 2 skipped; 94.12% |
| `domain/robots` gate | `uv run coverage report --include="*/domain/robots/*" --fail-under=95` | **98%** (959 statements, 15 missed; 310 branches, 11 partial), exit 0 | 98% |
| No-crawl | `uv run pytest -m nocrawl -q -rs` | **547 passed, 2 skipped** (both: "…is where these are refused; its own tests assert that") | 547 passed, 2 skipped |
| Browser (Chromium + Camoufox cases) | `uv run pytest -m browser -q -rs` | **56 passed, 21 skipped**; all 21 skips: `camoufox will not launch here: Error: BrowserType.launch: spawn UNKNOWN` | 55 passed, 21 skipped (+1 is the new Chromium redirect-hop test) |
| Camoufox, normal configuration | `uv run pytest -m camoufox -q -rs` | **0 passed, 29 skipped** — unexecuted, not passed; same launch error | 28 skipped (+1 new test) |
| Camoufox, diagnostic (scratch plugin, real path) | `uv run pytest -p cf_realpath_diag -m camoufox -q -rs` | **29 passed, 0 failed** (355 s); loopback fixture server only; not a gate result | — |
| mypy | `uv run mypy --strict src tests scripts` | no issues, 209 source files | clean |
| ruff | `uv run ruff check .` / `ruff format --check .` | clean / 244 files formatted | clean |
| Import contracts | `uv run lint-imports` | 4 kept, 0 broken | clean |
| OpenAPI | `uv run python scripts/export_openapi.py --check` | `docs\api\openapi.json is up to date` | clean |
| Migrations | `alembic upgrade head` on a scratch SQLite file | `6aeab3e51def` → `a1887e87c5b6 (head)` | — |

Not run, and why: `-m live` (never run without explicit authorisation; no network traffic was made
by this review); CI (no remote, issue 12); migrations *down* (not a gate command before Stage 9's
CI job). The default suite was also run twice earlier the same day on the same code (3047 passed,
2 skipped both times); issue 28 did not recur in any of the three full runs.

### 7.2 Issue 35 on the committed code

`11139ca` adds `honest_request_headers()` and makes the shared leash pass it on every
`route.fetch()` hop, so the configured User-Agent is set explicitly on every intercepted request
and on every redirect hop; a blank one is refused before the route is installed. Evidence:
`tests/integration/test_browser_user_agent.py` (default suite, no browser, part of the 3047);
`test_every_redirect_hop_carries_our_user_agent` (Chromium, normal configuration, passed in the
56); `test_every_redirect_hop_carries_our_user_agent_not_camoufoxs` and
`test_the_user_agent_on_the_wire_is_ours_not_the_generated_identitys` (Camoufox, passed only in
the diagnostic run). The diff touched no SSRF, redirect-validation, host allow-list, request-
blocking, no-crawl or Camoufox launch-option code.

## 8. Camoufox: what is and is not verified

1. **Implementation correctness:** the adapter, the leash and the issue 35 fix are committed;
   unit and Chromium integration tests pass in the normal configuration.
2. **Normal execution inside the Claude desktop app:** **not working, environment-limited.** All
   29 Camoufox tests skip with `spawn UNKNOWN`. The §1 diagnosis still holds and nothing in this
   verification contradicts it: same error, same skip reason, and the same unmodified build
   launches when addressed by its real path.
3. **Diagnostic execution by the real executable path:** 29/29 passed on `11139ca`, loopback
   fixture server only, through a plugin kept in the session scratch directory (not in the
   project). Evidence that the code works with a real Camoufox; not a gate result.
4. **Linux CI:** **never executed.** No remote exists; no CI evidence of any kind. Not verified.

Camoufox has never been enabled against a real website. `retrieval.enable_camoufox` stays off.

## 9. Issues 28–36 and R-10

| Id | Problem / requirement | Status | Evidence | Blocks Stage 9? | Blocks release? | Next action |
|---|---|---|---|---|---|---|
| 28 | Intermittent aiosqlite worker-thread exception | **OPEN** | Seen twice in earlier sessions; not seen in 3 full runs on 2026-12-06; cause not identified | No, but Stage 9's job worker adds aiosqlite load, so it is a risk to 9a | Yes for a CI-gated release | Investigate first in 9a: repeated runs, `PYTHONTRACEMALLOC`, check engine disposal |
| 29 | No history run against a real archive | **OPEN** | Cassettes recorded once 2026-12-05; run/report/API paths use constructed answers | No | Only if history is advertised or on by default | One opt-in live run, on the user's authorisation |
| 30 | Coverage misses API route lines under `httpx.ASGITransport` | **OPEN** | PROGRESS issue 30; not investigated | No, but Stage 9 adds ~18 routes, so it matters there | No | Test route logic at use-case level; investigate coverage concurrency settings |
| 31 | Bot catalogue unverified | **OPEN** | All 20 entries `verified: false` | No | Yes if presented as reference data | Verify each operator page, date each entry |
| 32 | Analysis speed measured on generated files only | **DEFERRED** (Stage 10) | LIMITATIONS §2.21 | No | Stage 10 owns it | Stage 10 benchmark on real large files |
| 33 | Stage 8 results not exposed through the API | **OPEN** (Stage 9 scope) | No route or table; ADR 0020 §6–7 | No — it *is* Stage 9 work | Yes for a 1.0 API | Stage 9b/9a below |
| 34 | Content-Signal `use` not parsed (brief §7.5) | **OPEN** (proposed) | `ContentSignals` has no `use` field; LIMITATIONS §2.22a | No | Yes (spec gap in Gate 8's "§7.5 full") | Small additive domain change + test, on approval |
| 35 | Configured User-Agent replaced by Camoufox on intercepted requests | **RESOLVED** in code (`11139ca`); real-Camoufox proof **ENVIRONMENT-LIMITED** to the diagnostic run | §7.2, §8 | No | No for the code; enabling Camoufox for real hosts still needs a normal or CI launch | Record a launch outside the app or in CI |
| 36 (new, proposed) | `GET /api/v1/adapters` still 501 (`_not_implemented("Stage 5b")`), undocumented until now | **OPEN** | `interfaces/api/app.py`; LIMITATIONS §2.22b | No — Stage 9 API scope | Yes (brief §7.8) | Implement in 9b |
| R-10 | Benchmark must not assume a browser is better (Camoufox honesty) | **DEFERRED** to Stage 10 | `test_capability_matrix.py` `NOT_YET` holds only R-10 | No | Stage 10 gate | Stage 10 adapter benchmark |
| 19 / 12 (context) | Camoufox launch; CI never run | **ENVIRONMENT-LIMITED** / **OPEN** | §8 | No | CI: yes (brief §12) | Add a remote and run CI once |

## 10. Gates 6–8 against the brief

| Gate | Brief requirement | Implementation | Automated tests | Live / external validation | Remaining gaps | Status |
|---|---|---|---|---|---|---|
| 6 (§7.4) | Every inventory capability has a passing regression test | Complete for 58 of 59 ids | Passing (`test_capability_matrix.py`; full suite §7.1) | **None** — fixtures only (providers, challenges, DNS, TLS, managed block, IP intelligence) | R-10 deferred; provider IP lists' periodic refresh and real-world signature accuracy unmeasured | Automated criterion met with one documented exception; **user review pending** |
| 7 (§7.2, §7.6) | Recorded responses, never live in CI | Complete (variants, evidence discovery, CT, CC index, Wayback, CC history, diffs, timeline, wiring); passive DNS not built (no key — within spec) | Passing | One-time cassette recording 2026-12-05 only | Issue 29; recording freshness | Met; **user review pending** |
| 8 (§7.5 full) | `domain/robots` ≥ 95%; RFC/Google fixtures; property tests | Complete except Content-Signal `use` | Passing; `domain/robots` 98% today | None needed | Issue 34 (`use`); issue 31 (catalogue facts) | Numeric criteria met; "§7.5 full" met except issue 34; **user review pending** |

No gate is closed by this review: closing them is the user's decision.

## 11. Stage 9 readiness

### 11.1 What exists

- **API** (`interfaces/api/app.py`): every route declared with real schemas, problem+json errors,
  cursor parameters. **Working:** `/healthz`, `/readyz`, `/metrics` and the two history routes.
  **501:** runs create/list/get/cancel/resume and run origins, inputs validate/upload, origin
  get/attempts/analysis/bots/warnings/raw/reanalyse, exports create/list, adapters (issue 36). API-key auth (ADR 0005) is decided, not built. Request IDs are read in one
  place only.
- **Database:** 12 tables (runs, rejected inputs, origins, discovered hosts, history snapshots,
  robots resources, raw documents, attempts, redirect hops, parse results, jobs, exports); two
  migrations (`6aeab3e51def`, `a1887e87c5b6`), upgrade verified today. **Missing:** the analysis
  child tables ADR 0007 §6 planned (groups, rules, bot policies, findings) — LIMITATIONS §2.22.
- **Jobs:** `SqlJobQueue` (enqueue, claim with leases, heartbeat, fail with backoff, cancel,
  reclaim expired) is built and tested. **Missing:** the worker loop that runs it; `/readyz`
  reports "no job worker". Circuit breaker unwired (issue 26); concurrency settings inert
  (issue 27).
- **Reporting:** JSON report and diagnosis report. **Missing:** committed JSON Schema, CSV
  (origins, rules, bot policies), XLSX (7 sheets), TXT, streaming, ExportRecords written.
- **Dashboard:** `interfaces/dashboard/` is an empty package. Every page in §7.9 is missing.
  Jinja2 and openpyxl are already dependencies; ADR 0006 chose Jinja2 + HTMX.
- **E2E:** `tests/e2e/` has the CLI test only.

### 11.2 Proposed plan (not started; plan only)

> **Executed 2026-12-07:** 9a `97e2e21`, 9b `e2ddcf3`, 9c `7b6b322`, 9d `a0457e9`, 9e `992ad5b` (end-to-end
> validation). Results and the Gate 9 decision are in `docs/PROGRESS.md`.


1. **9a — persistence and worker.** First, investigate issue 28 (the worker multiplies aiosqlite
   use). Add the analysis child tables and a migration with a down path; the job worker loop
   (lease, heartbeat, reclaim, graceful drain); wire the circuit breaker (26) and concurrency
   settings (27). Touches `infrastructure/persistence/`, `migrations/versions/`,
   `interfaces/composition.py`, a new worker module. Tests: migration up/down, worker crash and
   lease reclaim, no job handed to two workers, the no-crawl suite through the worker path.
2. **9b — API.** Implement the 501 routes in §11.1, including adapters (36), the ladder and
   evidence projections (issues 15, 18), the Stage 8 routes (33) and diagnosis (§2.16); API-key /
   local-only auth per ADR 0005; request IDs; cursor pagination. Touches `interfaces/api/`,
   `application/use_cases/`. Tests: use-case tests for every route (because of issue 30),
   schemathesis contract tests, OpenAPI regenerated and checked.
3. **9c — reports and exports.** JSON Schema committed; CSV, XLSX, TXT writers in
   `infrastructure/reporting/`; streaming for large runs; ExportRecords. Tests: each export
   re-read and validated, large-run memory bound, formula-injection escaping in CSV/XLSX
   (robots.txt is untrusted).
4. **9d — dashboard.** Jinja2 + HTMX pages and the 15 per-origin tabs, System Health, Exports;
   autoescape everywhere and a CSP header. Tests: rendering of hostile robots.txt content,
   CSP present, no inline script.
5. **9e — Gate 9.** Playwright E2E against the local fixture server: bulk input → completion →
   every tab → every export downloaded and validated; real screenshots. Gate commands as §9 of
   the brief, plus everything in §7.1.

**Acceptance (Gate 9, brief §9):** API contract tests pass; Playwright E2E of the full dashboard
workflow passes; exports validated; all §7.1 checks stay green with both coverage gates.

**Risks and safeguards:** untrusted content in the dashboard (autoescape, CSP, tests with hostile
fixtures); uploads (size and row limits, XLSX zip-bomb guard); the worker must not widen what is
fetched (no-crawl suite through API and worker; SSRF guard and allow-list unchanged); SQLite
concurrency (issue 28); coverage blind spot (issue 30); Camoufox stays disabled; no live traffic
in any test; CI still unproven (issue 12).

### 11.3 Recommendation

**READY WITH ACCEPTED LIMITATIONS.** Every automated gate check passes on `11139ca` with numbers
at or above the Stage 8 baseline, and issue 35 is fixed in code. Nothing open is a prerequisite
for Stage 9's code: issues 33 and 36 are Stage 9 work, 32 and R-10 belong to Stage 10, and 29, 31
and 34 sit outside Stage 9's path. The limitations carried forward, which need the user's explicit
acceptance: Gates 6–8 not yet reviewed by the user; issue 28 open (address first in 9a); CI never
run (12); Camoufox environment-limited (19, §8) and disabled; issue 34 a known §7.5 gap; no live
validation anywhere except the one-time cassette recording.

---

## 12. Addendum — after Stage 9a (2026-12-06, HEAD `97e2e21`)

Appended after the user authorised Stage 9a only. Sections 1–11 above are the review as it was
written and are not edited; where this table differs from §9, this table is the later state.

- **Stage 9a** is committed as `97e2e21` (21 files: code, tests, migration `65f9f365e9b2`,
  ADR 0021 proposed). Validation, including a re-run on a clean export of the staged index, is in
  `docs/PROGRESS.md` (Stage 9a section).
- **Gates 6–8** are still subject to the user's review. This addendum closes nothing.
- **Stage 9b** has not started. The plan is in [STAGE_9B_PLAN.md](STAGE_9B_PLAN.md).

### 12.1 Issues 26–39 and R-10, evidence-based status after Stage 9a

| Id | Status | Evidence | Changed since §9? |
|---|---|---|---|
| 26 | **PARTIALLY ADDRESSED** (queued path only) | `AnalyseQueuedOrigin` feeds `note_failure`/`note_success`, defers while open; `test_queued_run.py`. The synchronous `AnalyseRun` (CLI) does not feed it | Yes (9a) |
| 27 | **PARTIALLY ADDRESSED** (queued path only) | Worker sized by `global_concurrency`; one browser semaphore by `browser_concurrency`; the synchronous path stays sequential | Yes (9a) |
| 28 | **OPEN, MITIGATED** | Mechanism identified (aiosqlite thread completing a future on a closed loop); no leaking test found; autouse guard fails any future leak by name; 2026-12-05 culprit not identified | Yes (investigated, guard added) |
| 29 | **OPEN** | No history run against a real archive | No |
| 30 | **OPEN** | Coverage blind spot under `httpx.ASGITransport`, not investigated | No |
| 31 | **OPEN** | Bot catalogue: 20 entries `verified: false` | No |
| 32 | **DEFERRED** (Stage 10) | Speed measured on generated files only | No |
| 33 | **OPEN** (Stage 9b scope) | Tables now exist (9a); still no API route | Partly: storage done, exposure not |
| 34 | **OPEN** (proposed, awaiting approval) | Content-Signal `use` not parsed | No |
| 35 | **RESOLVED** in `11139ca`; real-Camoufox proof environment-limited | §7.2, §8 | No |
| 36 | **OPEN** (Stage 9b scope) | `GET /api/v1/adapters` still 501 | No |
| 37 | **OPEN** (new, 9a) | Two diagnostic `-q` runs with scratch plugins hung; not reproduced; cause unknown | New |
| 38 | **OPEN** (new, 9a) | Queued path runs no discovery of additional origins and no history (ADR 0021) | New |
| 39 | **OPEN** (new, 9a) | Breaker and rate-limiter state are per process (ADR 0021) | New |
| R-10 | **DEFERRED** to Stage 10 | `test_capability_matrix.py` `NOT_YET` holds only R-10 | No |

## 13. Addendum — Gates 6, 7 and 8 accepted by the user (2026-12-08, HEAD `e4c57b9`)

**The user accepted Gates 6, 7 and 8 on 2026-12-08**, "with all outstanding limitations and
issues explicitly documented". This is the user's decision O1 left open (readiness report
§13.1). Everything above is unchanged.

The acceptance covers each gate's own criterion from the brief's §9. It does **not** mark any
incomplete function as implemented or validated. Each gap below stays OPEN or DEFERRED in
`docs/PROGRESS.md` "Open issues".

| Gate | Criterion (§9) | Why it is met | Accepted with these gaps open | Validation class |
|---|---|---|---|---|
| 6 Master Agent (§7.4) | Every inventory capability has a passing regression test | 59 of 59 audited ids (46 CF, 13 R) tested; R-10 since `b296b77` (`test_capability_matrix.py`, 52 passed) | **Issue 6:** provider IP-range lists not implemented. Only the port exists; the design is in an untracked draft, with no ADR. Managed-block marker strings unverified (LIMITATIONS §2.11). Real-world signature accuracy unmeasured | Fixtures only; no live provider response |
| 7 Discovery + History (§7.2, §7.6) | Recorded responses, never live in CI | Cassettes replayed; `live` deselected by default and in CI (`tests/conftest.py`) | **Issue 29:** no end-to-end run with `--history` against a real archive (LIMITATIONS §2.16e). Recording freshness (§2.16d). Passive DNS not built (no key; within the brief) | Cassettes recorded live once, 2026-12-05; nothing live since |
| 8 Analysis (§7.5 full) | `domain/robots` ≥ 95%; RFC and Google fixtures; property tests | `domain/robots` 98%; fixture and property tests in the passing full suite | **Issue 34:** Content-Signal `use` is not parsed into a field (§2.22a), so "§7.5 full" is met except this. **Issue 31:** all 20 bot catalogue entries `verified: false` (§2.19) | Fixtures only; protego is a second implementation, not ground truth |

**Not part of this acceptance:**
- Stage 10 acceptance itself;
- any live validation (P7a, P7b and P7c are accepted as "Not executed");
- any change to the open issues' status.
