# ADR 0036 — All four methods on by default, and an interrupted answer is still an answer

- Status: accepted (2027-01-01, uncommitted). The owner asked for the change and its limits.
- Deciders: the owner
- Supersedes: ADR 0013 §4 in part (Camoufox needed a host list). Everything else there stands.

## Context

The ladder (http, curl_cffi, playwright, camoufox) existed, but a fresh installation used only
http. The other three were switched off, and Camoufox, once switched on, served loopback only
until hosts were listed. A review of the automatic sequence on loopback fixtures also found two
defects and two smaller faults:

- **Bug A, interrupted answers.** An origin that sent `403` or `429` and then cut, stalled or never
  sent the body was recorded as `connection_failure` or `timeout` with no HTTP status. Those
  escalate, so the next method was pointed at an origin that had already refused. All rungs.
- **Bug B, leaked browser errors.** A route handler that raised left its exception inside
  Playwright, which throws it from the next call on the same connection. One browser serves many
  sites, so a healthy site was sent no request and recorded as `timeout` (3 rounds in 8).
- **A failed launch was never retried.** `browser_launch_retry_seconds` existed, but the ladder
  also remembered the failure, for the life of the process.
- **Name rebinding on the browser rungs.** They cannot be DNS-pinned, and nothing checked which
  address had been reached (LIMITATIONS §2.5).

## Options for the Camoufox host rule

1. Keep "no list means loopback only". Safe, and the fourth method never runs for a site nobody
   listed, which is what the owner asked to change.
2. Drop the restriction whenever the list is empty. Simple, but an operator who relied on the old
   rule would have no way to keep it.
3. **A named setting, on by default, that lifts the restriction by name only.**

## Decision

1. **All four rungs are on by default**, in the fixed order. `enable_curl_cffi`,
   `enable_playwright` and `enable_camoufox` default to `true`. The command line, the API, the
   dashboard and the job worker all read the same settings. Escalation is unchanged:
   `may_escalate` in `domain/status.py` decides, and a challenge, 401/403 or 429 ends the sequence
   on every rung. A rung that is missing or will not start is skipped and its reason recorded.
2. **`retrieval.camoufox_public_hosts` (default `true`)** lets Camoufox try any *public* host when
   `browser_allowed_hosts` is empty. `false` restores ADR 0013 §4. A non-empty list still binds
   both browser rungs, redirects included, whatever this setting says.
3. **The name list was never the private-network protection.** That is the SSRF guard, which every
   rung asks before every hop and which refuses private, loopback, link-local and metadata
   addresses. It is unchanged, and no setting here touches it.
4. **The browser rungs now check the address they reached** (`_Leash._check_peer`). An answer from
   a non-public address is discarded unread. The address need not be one the guard saw first: a CDN
   may answer a second lookup differently.
5. **The status line decides when the body never finishes.** A refusal, a challenge, a redirect,
   a 4xx or a 5xx keeps its status, headers and `Retry-After`, with a note that the body was
   interrupted. An interrupted 2xx stays a technical failure and may escalate, because its missing
   half could hold a `Disallow`; its partial body is not stored, and its `http_status` is kept. An
   interrupted 200 that is already recognisably HTML stays `invalid_content`.
   - http: the transport error during the body is returned with the response, not raised.
   - curl_cffi: curl's own `TIMEOUT_MS` bounds the transfer, because a cancelled request loses the
     response it had. `asyncio.timeout` stays as a backstop two seconds later.
   - Browsers: `route.fetch` hands over a whole body or nothing. What had arrived is read from
     Playwright's own call log (`answer_in_call_log`). Error texts are stored without that log,
     because it lists header values, cookies included.
6. **A route handler never raises.** It keeps the error on the object that belongs to its attempt,
   and the attempt re-raises it. The navigation's clock runs five seconds longer than the
   request's, so the two no longer race.
7. **A launch failure is remembered by the adapter only** (`AdapterLaunchError`), for
   `browser_launch_retry_seconds`.

## Consequences

- A run against an unreachable origin takes longer: up to four methods try it, one after another.
- On a machine without the browsers the run still works. Each unreachable origin lists the browsers
  as skipped, with the reason.
- Camoufox can now meet a real website without a per-host decision by the operator. It still sends
  our honest User-Agent, asks for `/robots.txt` only, and is never reached after a refusal. An
  operator who wants the old rule sets `camoufox_public_hosts=false`.
- The browser timeout is now one deadline for the whole redirect chain, not one per hop.
- The call-log format is Playwright's, not an API. `tests/integration/test_interrupted_answers.py`
  fails if it changes; the effect would be the old behaviour (a technical failure), not a crash.
- Tests and benchmarks that are about one rung name it, instead of relying on the default.
