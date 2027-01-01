# Real-site testing — procedure and scope template

**No real website has been tested.** Every result so far comes from loopback fixtures or
recorded cassettes. This document is the procedure to follow once the owner authorises a scope.
Until a filled-in scope exists and is approved, live testing does not start.

## 1. Scope template (the owner fills this in and approves it)

```
Scope ID:            RST-YYYY-MM-DD-NN
Approved by / date:  <owner name>, <date>
Purpose:             <what the run must show, e.g. ladder stop on a real challenge>
Origins (exact):     https://<host>[:port]    one per line; no wildcards
                     Each is a site whose owner agreed, or one the operator owns.
Paths requested:     /robots.txt only (redirects within scope, max 5 hops)
Adapters enabled:    http / curl_cffi / playwright / camoufox   (tick each)
browser_allowed_hosts: <hosts above that may use a browser rung>
User-Agent:          RobotsIntelligenceBot/1.0 (+https://<owned-domain>/<bot-page>)   (no placeholder)
Rate:                <= 1 request/s per host (default); Retry-After honoured
Discovery / history: off | on (input origins only; archives' own servers)
Window:              <start> to <end>, <time zone>
Egress:              <network / region; no proxy, no VPN switching during the window>
Stop conditions:     any challenge, 401/403 or 429 is recorded and the origin is not retried
                     in the window; any request other than robots.txt aborts the whole run
Data handling:       stored in <database>; reports kept for <period>
```

## 2. Procedure

1. **Before.**
   - Confirm the UA is not the placeholder: `/readyz` shows no placeholder warning.
   - Set `retrieval.browser_allowed_hosts` to the approved browser hosts only. This step matters
     more since ADR 0036: with the list empty, both browser methods may try any public host.
   - Turn off every method that is not ticked (`retrieval.enable_<method>=false`): all are on by
     default.
   - Use a separate database (`ROBOTS_INTEL__DATABASE__URL`), never `var/robots_intel.db`.
   - Keep `allow_private_addresses` off.
2. **Dry check.** Run `uv run robots-intel adapters` and `uv run robots-intel egress`. Both are
   read-only and send nothing to the targets.
3. **Run.** Use `uv run robots-intel analyse <origin>` for each approved origin, or one
   dashboard run with exactly the approved list.
4. **Verify scope.** From the structured logs, check that every `retrieval_answered` and
   `retrieval_failed` line names `/robots.txt` on an approved host. Abort and report if any
   line does not.
5. **Record.** For each origin, record:
   - the final status and the outcome class;
   - the attempts, with their adapter, reason and timing;
   - the `cf-ray` and `cf-mitigated` values.

   Record them in a dated report under `docs/reports/`. Never present a fixture result as a
   live one, or the reverse.
6. **After.** Restore the default settings. Keep the scope document with the report.

## 3. Never, whatever the scope says

The following are outside every scope (CLAUDE.md "No circumvention"):

- any page other than robots.txt, and any sitemap fetch;
- CAPTCHA solving or a challenge workaround;
- proxy, VPN or User-Agent rotation;
- fingerprint changes, cookie or token replay;
- retrying an origin that refused.
