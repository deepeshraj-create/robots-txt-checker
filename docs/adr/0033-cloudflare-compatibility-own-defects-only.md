# ADR 0033 — Cloudflare compatibility: fix our own mistakes, never theirs

- Status: accepted (2026-12-11, uncommitted)
- Context: master task "Cloudflare Compatibility Improvements Using Existing Research"
- Related: ADR 0003 (honest identity), 0009 (ladder and browser leash), 0010 (confirmation
  discipline), 0012 (HTTP behaviour), 0014 (Master Agent), 0030 (egress), 0032 (automatic retrieval)

## Context

The task asked for higher legitimate retrieval success through fixes to avoidable technical
problems, with the bot's identity kept honest and every access control respected. It ruled out
User-Agent, IP or proxy rotation, TLS or browser fingerprint impersonation, disabled certificate
verification, cookie or challenge-token replay, and any escalation past a challenge.

The work started by mapping the existing research (`docs/reports/CLOUDFLARE_VALIDATION.md`,
`ADAPTER_BENCHMARK.md`, `SECURITY_SUMMARY.md`, `REGIONAL_TESTING.md`, ADRs 0003–0032) onto the
code. Most of what was asked already existed and is tested. The gaps found were:

1. **A confirmed challenge outside 403/429/503 was misclassified.** `classify_outcome` looked
   for a challenge only on those three statuses. A 404 carrying `cf-mitigated: challenge` became
   `NOT_FOUND`, which RFC 9309 reads as full allow. A 200 carrying it became `INVALID_CONTENT`.
   The Master Agent's own defect catalogue (`domain/diagnostics/defects.py`) names both mistakes
   (`CHALLENGE_TREATED_AS_MISSING_ROBOTS`, `CHALLENGE_PARSED_AS_CONTENT`), and
   `CLOUDFLARE_VALIDATION.md` shows challenge samples ending as `invalid_content`,
   `access_denied` and `server_error`.
2. **An ambient proxy variable rerouted every request.** httpx (`trust_env`) and libcurl read
   `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`. A VPN client or a shell profile could send the bot
   through a proxy nobody chose: another egress, and an address the SSRF guard never approved.
   Reproduced with a test before the fix: both the HTTP and the curl_cffi rungs connected to the
   proxy.
3. **Logs did not name the identity**, and no successful answer was logged with its `cf-ray`
   and `cf-mitigated`.
4. **The dashboard did not say why each method ran,** when it started, or what the final
   outcome means: whether the site or the network was at fault, whether another method was
   eligible, whether a retry is permitted, and whether the owner must act.

## Decision

1. `cf-mitigated: challenge` (a token list, any case) is `CHALLENGE_DETECTED` at **any** status.
   It is read by one shared rule, `confirms_challenge` in `domain/diagnostics/challenges.py`,
   used by the Master Agent and by `evidence.confirmed_challenge`, so retrieval and diagnosis
   cannot disagree. A forged header can only make the system stop, the safe direction. Body
   markers alone still count only on 403/429/503, because a real robots.txt behind Cloudflare
   commonly contains `Disallow: /cdn-cgi/challenge-platform/`. A bare 403 stays `ACCESS_DENIED`.
2. Every outbound client ignores ambient proxy settings: `trust_env=False` on the httpx
   retrieval, discovery and IP-intelligence clients, and `CURLOPT_NOPROXY="*"` with
   `trust_env=False` on the curl_cffi rung. The browsers already ran with no proxy option
   (`camoufox.py` refuses one).
3. `ExecutionBuilder` carries the request's User-Agent. `retrieval_failed` names it, and a new
   `retrieval_answered` line records the adapter, the UA, the status, the HTTP status, the content
   type, `cf-ray` and `cf-mitigated`.
4. `domain/diagnostics/outcome.py` maps every final status onto the twelve operator classes
   (success, Cloudflare challenge, CAPTCHA, access denied, rate limited, DNS, TLS, connection,
   timeout, server error, invalid content, adapter unavailable), plus not-found and
   policy-refused. It explains each one: what happened, restriction or technical, whether a
   fallback is eligible (exactly `may_escalate`), the retry terms, and whether the owner must act.
   Every text is checked against `safety.py`'s refused vocabulary.
5. The retrieval tab shows a retrieval overview (automatic, methods attempted, successful method,
   total duration, final status and outcome, with "(not a success)" when it was not) and the
   guidance. Each attempt shows why it was invoked and when it started. The invocation reason is
   derived from the order and `may_escalate`, so no migration was needed. A reason that
   `may_escalate` would not permit is shown as "Unexpected", not explained away.

### Verified Bots (investigated, not implemented)

Cloudflare's documentation (developers.cloudflare.com/bots/concepts/bot/verified-bots/,
…/reference/bot-verification/ip-validation/, …/web-bot-auth/; read 2026-12-10) says:

- A verified bot is one Cloudflare has confirmed is transparent about who it is and what it does.
- Verification needs **Web Bot Auth** or **IP validation**:
  - Web Bot Auth requires an Ed25519 key, a signed JWKS at
    `/.well-known/http-message-signatures-directory` on a domain the operator controls, and
    `Signature-Agent`/`Signature-Input`/`Signature` headers on every request.
  - IP validation requires a fixed, published IP list used only by the bot, or reverse DNS with
    PTR records under the operator's domain.
  - Both are paired with a User-Agent pattern. Generic UAs are rejected.
- Registration is through the Bot Submission Form in the Cloudflare dashboard.
- Policy: honour robots.txt and crawl-delay, keep reasonable rates, never evade owner
  preferences. Violations can revoke all of an organisation's bots.
- The pages give no traffic-volume threshold, and they do not say whether low-volume or new
  bots are excluded.

What follows for this project:

- The User-Agent alone does **not** make this bot verified.
- Being verified does not by itself pass a challenge. A site owner may *choose* to allow
  verified bots in their rules.
- Applying needs infrastructure this project does not have:
  - a real contact domain (the default UA uses `example.invalid`);
  - either a published static egress or a signing key with a hosted key directory;
  - an organisation account to submit the form.

That is new external infrastructure, owner registration and possibly cost. Under the task's
rules it needs the owner's approval, so nothing was built. The contact URL is already
configurable (`ROBOTS_INTEL__RETRIEVAL__USER_AGENT`, validated by `_user_agent_must_be_honest`).

## Consequences

- Fewer false "no robots.txt" and "invalid content" reports: a challenged 404 or 200 is now
  reported as a challenge, policy `unknown`, and the ladder stops there as for any challenge.
  On those origins the system looks *less* successful. That is correct.
- A VPN or shell proxy can no longer silently change the bot's egress or bypass the SSRF pin.
  An operator who genuinely needs a proxy gets none: that is deliberate (CLAUDE.md "No
  circumvention").
- No change to the escalation rule, the adapter order, the browser leash, the UA, rate limiting
  or Retry-After handling. Those were reviewed and are already covered by tests:
  `test_escalation.py`, `test_rate_limit*`, `test_http_layer.py` and `tests/nocrawl`.
- Not done (no evidence of a defect, or it needs approval): Verified Bots registration, Web Bot
  Auth signing, a per-domain circuit breaker (the challenge stop plus the per-host rate limiter
  already prevent repeat launches against a blocked endpoint), and real-site testing.
