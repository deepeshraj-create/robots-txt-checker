# 0003 — User-Agent and adapter profile policy

- **Status:** accepted
- **Date:** 2026-12-04
- **Supersedes in effect:** the legacy `robots_checker_web/lib/probe.js` behaviour

## Context

Two of the four retrieval adapters can impersonate a browser. `curl_cffi` reproduces a real
browser's TLS/JA3 fingerprint and header order; Camoufox presents a generated device identity
(navigator, screen, canvas, fonts). Used freely, both turn a diagnostic tool into a circumvention
tool.

The legacy system crossed that line. `robots_checker_web/lib/probe.js` retries robots.txt "as Chrome
(curl_cffi: Chrome's TLS fingerprint, headers and user agent)" **after a 403 or a network error**,
and reports `passes_as_browser`. It is off by default, labelled diagnostic, never changes the verdict
and opens no other page — but it is impersonation applied after an explicit refusal, which is
exactly the thing the brief forbids (§4). The legacy Camoufox adapter also offers a `per_launch`
fingerprint mode, i.e. rotation.

Against that, the legacy system also already contains the right instinct: `robotsConfigProblems()`
in `src/robots/config.js` **rejects a `ROBOTS_USER_AGENT` that looks like a browser**
(`/mozilla|chrome\/|safari\/|edg\//i`), and `src/browser/outcome.js` stops on any challenge sign.

## Options considered

1. **Honest identifying UA, one fixed profile per adapter, no escalation past a refusal.**
2. Keep the legacy diagnostic probe, clearly labelled, off by default.
3. Drop `curl_cffi` and Camoufox entirely and ship only `httpx` + Playwright.

## Decision

**Option 1.**

1. **User-Agent.** Default
   `RobotsIntelligenceBot/1.0 (+https://example.invalid/robots-intelligence-bot)`. Configurable via
   `ROBOTS_INTEL__USER_AGENT`, and **validated at startup**: the value is rejected if it matches
   `mozilla|chrome/|safari/|edg/|firefox/|webkit`, or if it lacks either a product token with a
   version or a `+`-prefixed contact URL. The placeholder host `example.invalid` must be replaced
   before any live or production run; `/readyz` reports a warning while it is still in place, and
   `LIMITATIONS.md` records it.
   The same identifying UA is sent by **every** adapter, including the browsers.
2. **One fixed profile per adapter.** `curl_cffi` uses a single documented `impersonate` profile,
   recorded in config and in every `AdapterExecution`. Camoufox uses one fixed profile. **No
   per-request or per-launch rotation**; the legacy `per_launch` fingerprint mode is not ported.
   Changing the profile is a config change, visible in the evidence, not a runtime strategy.
3. **No escalation past a refusal.** `challenge_detected`, `access_denied` and `rate_limited` have
   no outgoing edge in the adapter ladder. Escalation happens only for a technical failure a
   different client could legitimately fix — a TLS/protocol stack incompatibility, or a JS-only
   response that is not a challenge — reusing the legacy `EDGE_ELIGIBLE` error-code list, which
   already excludes DNS failures, private addresses, redirect limits and cancellations.
4. **Nothing else is bypassed.** No CAPTCHA solving, no challenge waiting or clicking, no proxy or
   residential-IP rotation, no cookie replay to pass a challenge, no `navigator.webdriver` override.
   Cookies are never kept. Browser adapters intercept every request and abort anything that is not
   the target robots.txt.
5. **Browsers are used for reach, not for disguise.** The justification for having a browser adapter
   at all is that some origins serve robots.txt through a JS-dependent edge or an exotic TLS stack.
   If the Stage 10 benchmark shows the browser adapters do not earn their cost, the report says so
   plainly.

Why keep `curl_cffi` at all, given it exists to impersonate? Because its value here is a *working*
TLS/HTTP stack for the minority of origins whose servers reject Python's default stack outright, and
with a fixed profile and an honest UA it announces who it is. A server that wishes to refuse
`RobotsIntelligenceBot` can still do so, and we stop when it does. That is the line between
compatibility and evasion.

## Consequences

- Some origins that the legacy probe could read will now be recorded as `access_denied` or
  `challenge_detected` with `EffectivePolicyStatus = unknown`. **This is the correct result**, and
  it will make the new system look less "successful" than the old one on the same input. The
  Cloudflare validation report must state this explicitly so the difference is not mistaken for a
  regression.
- `passes_as_browser` is not reported, because producing it requires doing the thing we refuse.
- Enforced by tests, not just prose: no-escalation-after-challenge is a required test (AUDIT.md
  CF-31); a config test asserts browser-like UAs are rejected; an adapter test asserts the fixed
  profile is recorded in the evidence; a static test asserts no fingerprint-randomisation API is
  called.
- The honest UA will be blocked by some bot-management products. Accepted: the system's job is to
  report that fact with evidence, not to get around it.
