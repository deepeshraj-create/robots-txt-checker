# Cloudflare Verified Bots — requirements and current status

**Status (2026-12-11): not verified.** Nothing below has been created, registered or simulated:
no keys, no key directory, no DNS or reverse-DNS records, no account submission. The honest,
fixed User-Agent does **not** make this bot verified. Sources: ADR 0033 §Verified Bots, which
summarises Cloudflare's bot documentation as read on 2026-12-10.

## What verification would and would not change

- A verified bot is one Cloudflare has confirmed is transparent about who it is.
- Verification does not pass a challenge by itself. A site owner may *choose* to allow verified
  bots in their rules. This platform still stops on every challenge (ADR 0032, ADR 0033).

## Prerequisites, all owner-side

1. **A real identity page.** This is an owned domain with a public page describing the bot:
   - its robots.txt-only scope;
   - its rate (≤ 1 request/s per host, Retry-After honoured);
   - its User-Agent;
   - a contact address.

   Then set `ROBOTS_INTEL__RETRIEVAL__USER_AGENT` to
   `RobotsIntelligenceBot/1.0 (+https://<owned-domain>/<bot-page>)`. The validator
   (`_user_agent_must_be_honest`) refuses browser-like values, and `/readyz` stops warning once
   the placeholder is gone.
2. **One verification method**, either A or B:
   - **A. Web Bot Auth:**
     - an Ed25519 key pair, with the private key held by the operator and never in this tree;
     - a JWKS published at `https://<owned-domain>/.well-known/http-message-signatures-directory`;
     - `Signature-Agent`, `Signature-Input` and `Signature` headers on every request.
   - **B. IP validation:**
     - a fixed egress IP list used only by this bot, published by the operator; or
     - reverse DNS with PTR records under the owned domain that resolve forward again.
3. **Registration.** Submit through the Bot Submission Form in an organisation's Cloudflare
   dashboard, with the UA pattern and the chosen method.
4. **Policy.** Honour robots.txt and crawl-delay, keep reasonable rates, and never evade owner
   preferences. The platform already enforces all three. A violation can revoke all of an
   organisation's bots.

## Code-side readiness

| Item | State |
|---|---|
| One fixed, honest UA on all four rungs, configurable, validated | done (ADR 0003, issue 35) |
| UA identical on the wire for browser rungs | done; tested in `tests/nocrawl` and `browser_modes_check.py` |
| Placeholder warning in `/readyz` and the System page | done |
| No proxy or ambient egress changes (stable egress for IP validation) | done (`trust_env=False`, ADR 0033) |
| Request signing (Web Bot Auth) | **not built**. It needs the owner's key and a new ADR: a signer port in `application/ports`, an adapter that reads the key from a path named in `config.py` (never the key itself in the environment or the tree), signing in all four rungs, and tests with a test-only key generated at test time |

Request signing was deliberately not built ahead of an owner decision. It would add a
dependency and a key-handling surface that has no use until the owner chooses method A.
