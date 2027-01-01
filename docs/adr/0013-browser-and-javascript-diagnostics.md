# 0013 — Browser and JavaScript diagnostics, the browser allow-list and the Camoufox gate

Date: 2026-12-05
Status: accepted
Stage: 6d

## Context

Stage 6d reimplements six legacy capabilities (`docs/AUDIT.md` §5):

| Id | Legacy | New |
|---|---|---|
| CF-23 | `diagnostics/browser.js` `startProbeSite`, `runBrowserDiagnostics` | `infrastructure/retrieval/browser_selftest.py`, `robots-intel adapters --selftest` |
| CF-24 | `diagnostics/browser.js` `JS_CATEGORIES`, `analyzeJavaScript` | `domain/diagnostics/javascript.py` `analyse_capabilities` |
| CF-25 | `diagnose/javascript.js` `jsSignals`, `diagnoseJavaScript` | `domain/diagnostics/javascript.py` `diagnose_javascript` |
| CF-27 | `diagnose/browser.js`, `browser/outcome.js` | `domain/diagnostics/browser.py`; `BrowserCrashedError` in the adapter |
| CF-28 | `browser/manager.js` allow-list and fallback | `retrieval.browser_allowed_hosts`, `host_allowed`, `HostNotAllowedError` |
| CF-29 | `browser/camoufox_adapter.js` `FORBIDDEN_OPTIONS`, `checkCamoufoxPolicy` | `infrastructure/retrieval/camoufox.py` `check_camoufox_options` |

The legacy browser manager existed to drive a browser at *pages* on an
authorized handoff. Here a browser rung only ever fetches one `/robots.txt`,
behind the leash of ADR 0009, so each capability is re-read in that light.

## Decisions

1. **A browser outcome is not a retrieval status.** `BrowserOutcome` keeps the
   legacy vocabulary, but `BROWSER_CRASHED`, `BROWSER_UNAVAILABLE` and
   `HOST_NOT_ALLOWED` are facts about this system, and the origin said nothing.
   The ladder records each as a skipped rung rather than an attempt.
   `test_cf_27_outcomes_about_us_are_never_blamed_on_the_origin`.

2. **A crash mid-attempt is a per-request skip, not a `CONNECTION_FAILURE`.**
   Before this stage, a Playwright "Target page, context or browser has been
   closed" mapped to `CONNECTION_FAILURE`, which is escalatable — so our own
   crash would have taken the ladder to the next rung and been reported as the
   origin's fault. `BrowserCrashedError` (an `AdapterSkippedError`) is raised
   instead; its reason says the origin *may* have received the request.
   `test_cf_27_the_ladder_does_not_escalate_on_our_own_crash_and_does_not_forget_the_rung`.

3. **Two kinds of skip.** `AdapterUnavailableError` is remembered for the run
   (an install does not appear halfway through). `AdapterSkippedError` —
   `HostNotAllowedError`, `BrowserCrashedError` — is per request: an unapproved
   host says nothing about the next one, and one crash does not retire a rung.
   `test_cf_28_the_ladder_records_the_refusal_as_a_skip_and_forgets_it`.

4. **The allow-list is optional for Playwright and mandatory for Camoufox.**
   *(Superseded in part by [ADR 0036](0036-four-methods-by-default-and-interrupted-answers.md),
   2027-01-01: with no list, Camoufox may now try any public host unless
   `retrieval.camoufox_public_hosts` is off. The original text is kept.)*
   `retrieval.browser_allowed_hosts` (`host` or `host:port`, never a URL; a URL
   is refused rather than widened to its host). Empty: Playwright may serve any
   host, Camoufox only loopback. Non-empty: both serve only the listed hosts.
   Loopback is always allowed by name; the SSRF guard still refuses it outside
   a test setup. `BrowserRetrievalAdapter` refuses to construct a Camoufox rung
   with no list at all (`None`), and `enable_camoufox` without hosts is a
   startup warning. The asymmetry is deliberate: Camoufox is the rung that
   presents a generated identity, so its use on a real origin should be an
   operator's recorded decision per host.
   *Options considered:* mandatory for both (a default Playwright rung would do
   nothing until hosts were listed — a regression for a plain compatibility
   fallback); optional for both (Camoufox on any origin by a single flag).

5. **The host check comes before everything.** Before the SSRF guard resolves
   the name, before the limiter spends a slot, before a browser launches.
   `test_cf_28_a_host_not_on_the_list_is_refused_before_anything_happens`.
   A redirect may not carry a browser off the list either; that is checked in
   the hop loop before the guard resolves the hop.
   `test_cf_28_a_redirect_may_not_carry_the_browser_off_the_list`.

6. **The Camoufox gate is an allow-list of launch options.** The legacy kept a
   deny-list; Camoufox grows options release by release, and a deny-list says
   yes to each new one until somebody remembers. `ALLOWED_LAUNCH_OPTIONS` names
   every option passed; anything else is refused. `FORBIDDEN_LAUNCH_OPTIONS`
   keeps the legacy list with a reason per entry so each has a named test.
   `humanize` and `geoip` must be `False`; the fingerprint must be pinned.
   `check_camoufox_options` runs inside `launch_options`, so no path launches
   with options it has not seen.

7. **`fingerprint` and `i_know_what_im_doing` were forbidden in the legacy and
   are required here.** The legacy let Camoufox rotate its identity per launch
   and forbade overriding it; this tree pins one identity (ADR 0003 §2), which
   needs both. Same goal — no identity chosen to get past anything — reached
   from the opposite side.

8. **The browser self-test has no URL parameter.** It serves its own four
   pages on 127.0.0.1 (OS-chosen port), routes every request and aborts
   anything not addressed to that site, and logs every path served. Two
   witnesses — `outside_requests` and the served-path log — are asserted.
   `test_cf_23_cf_24_chromium_runs_each_probe_page_and_contacts_nothing_else`.
   The probe page reads no fingerprint surface (no automation flag, user agent,
   platform, screen, plugins or GPU). The legacy page read user agent and
   platform; dropped. `test_cf_23_the_probe_page_reads_nothing_a_fingerprint_is_made_of`.

9. **A JavaScript-only answer is never advice to render.** The legacy said
   "render it in a browser for extraction". Whatever a renderer would produce
   from an application shell at `/robots.txt` is site content and never a
   robots.txt, so the remediation is `NOTHING_TO_RENDER`.
   `test_cf_25_the_advice_is_never_to_render_the_page`.

10. **Challenge first, then JavaScript.** `diagnose_javascript` asks
    `challenges.py` before reading a page as an application; a challenge needs
    JavaScript by design and calling it a JavaScript-only site would turn a
    refusal into a rendering problem.
    `test_cf_25_a_challenge_page_is_a_challenge_even_though_it_is_scripted`.

11. **Readable text in linear time.** The markup pattern both `challenges.py`
    and the new module used, `<(script|…)\b.*?</\1>|<[^>]+>`, is quadratic on
    unclosed tags: `gate_page_reason` took **31 s** on 280 KB of
    `<html><script>` repeated (measured), roughly 2 s at the 64 KiB excerpt
    cap — on input the origin chooses. `domain/diagnostics/markup.py`
    `readable_text` walks the body once with `str.find`. An unclosed opaque
    element now ends the readable text, where the regex kept its content; every
    existing challenge test still passes.
    `test_the_gate_page_check_is_linear_on_unclosed_script_tags`.

## Consequences

- `RetrievalSettings` gains `browser_allowed_hosts`; `.env.example` documents it.
- The `adapters` CLI command gains `--selftest`. Because that command enables
  every rung to report on it, it also prints the Camoufox no-hosts warning.
- Not wired: no report yet carries `browser_findings` or `diagnose_javascript`
  output. That is open issue 24's Stage 6e wiring.
- Camoufox still does not launch on the development host; the gate is proven
  by unit tests and by the engine's own options passing it, not by a launch.
