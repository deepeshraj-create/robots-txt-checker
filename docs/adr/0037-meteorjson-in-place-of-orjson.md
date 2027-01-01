# ADR 0037 — The patched fork `meteorjson` in place of `orjson`

- Status: accepted (2027-01-01)
- Deciders: the owner, who asked for a secure, compatible replacement and approved the merge

## Context

CI's `pip-audit` step reported four vulnerabilities in `orjson` 3.13.0. It is the newest release,
none of the four has a fixed version, and older releases are affected as well.

| Advisory | CVE | Cause |
|---|---|---|
| PYSEC-2026-4403 (GHSA-8w9h-qcf8-jg86) | CVE-2026-111182 | `loads()` caches object keys by a 64-bit hash and never compares the text, so a colliding key comes back as another key |
| PYSEC-2026-4404 (GHSA-gxwc-9pfr-x84p) | CVE-2026-111186 | `dumps()` reserves space for a list once; strings use it up and the numbers after them are written past the buffer |
| PYSEC-2026-4405 (GHSA-xx49-6mph-j9xm) | CVE-2026-111189 | `loads()` reads a `memoryview` that was already released, so it reads freed memory |
| PYSEC-2026-4406 (GHSA-x24x-6cph-g679) | CVE-2026-120506 | `dumps()` writes the closing `]` of nested arrays without checking the space left |

CERT VU#691395 describes the last one as CVE-2026-120505 and uses 120506 for a NumPy `float64`
overflow. The fork fixes both.

**Where orjson came from.** Our own code never imports it. `camoufox` and `fpgen` (which camoufox
needs) import it unconditionally, so it arrived with the `camoufox` extra. `curl_cffi` uses it for
`Response.json()` when it is installed, which we never call. Camoufox uses it for its own
packaged data, its settings and the browser configuration. No call was found that passes it a
website's content, so the practical exposure was low. That is a reading of the code, not a proof.

## Options

1. Ignore the four advisories in `pip-audit`. Leaves the faulty library installed.
2. Downgrade. There is no unaffected release that Camoufox can use.
3. Upgrade Camoufox. Its next release (0.5.11) is a renamed package with a different browser
   launcher, which changes the fourth retrieval method. That is a separate decision.
4. Write our own `orjson` module over the standard library's `json`. No native code, but we would
   own a compatibility layer, and a number formatted differently would miss Camoufox's lookup tables.
5. **`meteorjson`, the fork Trail of Bits published with the disclosure.** Same API, the bugs fixed.

## Decision

Option 5.

- The `camoufox` extra requires `meteorjson[orjson]>=3.13,<4`. The `orjson` extra of that package
  installs a small start-up hook (`meteorjson-orjson`) that answers `import orjson` with the fork.
  It works in every process, so `uv run camoufox fetch` is covered too.
- `[tool.uv] exclude-dependencies = ["orjson"]` keeps the original out of `uv.lock`.
- CI and `tasks.ps1 audit` now run `pip-audit` with `--no-deps --disable-pip`. The export already
  pins every installed package. Without the flags pip resolves the list again, brings orjson back
  in from Camoufox's metadata and reports a package nobody installs. The stricter form still
  fails when orjson is in the lockfile; this was checked.
- No other package changed version.
- `tests/integration/test_json_library.py` reproduces each bug in a child process. All four checks
  fail against orjson 3.13.0 and pass with the fork.

## Consequences

- **The fork is temporary.** Trail of Bits commits to fixing it until 31 May 2027. Before then,
  move to a fixed orjson or to a Camoufox release that does not need it.
- **The fork has three advisories of its own, fixed in its repository but not yet released:**
  GHSA-qqhf-38q8-r27p (dataclass memory leak), GHSA-qrww-563p-hxwh (crash when a time zone object
  raises) and GHSA-42ff-wvjr-wm4m (crash on a crafted NumPy datetime array). Camoufox and fpgen
  were not found to serialise any of these. `>=3.13,<4` allows the next release; `uv.lock` must be
  updated to take it.
- **Only uv honours the exclusion.** Installing the built wheel with plain pip would bring orjson
  back beside the fork. Imports would still reach the fork, but the faulty package would be on disk.
- The start-up hook runs whenever this environment's Python starts.
