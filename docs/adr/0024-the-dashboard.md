# ADR 0024 — The dashboard: pages, tabs, session, CSRF and HTMX as an enhancement

- **Status:** proposed (Stage 9d, 2026-12-07), awaiting review; implemented in commit `a0457e9`.
  The HTMX update in §7 was committed in `200de55` with [ADR 0025](0025-vendored-htmx.md).
- **Builds on:**
  - [ADR 0006](0006-dashboard-jinja2-htmx.md) — Jinja2 + HTMX, CSP, escaping;
  - [ADR 0005](0005-api-authentication.md) and [ADR 0022](0022-the-authenticated-api.md) — the API key,
    the `ri_session` cookie checked in the middleware;
  - ADR 0023 — exports.
- **Brief §7.9:** Overview; New Analysis; Run Progress; Results Table; Per-Origin Analysis with 15
  tabs; System Health; Exports. All rendered content escaped; a CSP header.

## Decision

1. **One package, thin routes.** `interfaces/dashboard/routes.py` serves `/dashboard/...`
   (excluded from OpenAPI). Each handler calls the use case its API twin calls, and renders the
   API's own response models (`interfaces/api/presenters.py`). The two cannot describe one origin
   differently. `views.py` only selects and groups fields (for example, Allow rules apart from
   Disallow rules), and the templates only print them.
2. **The workflow is explicit.**
   - New analysis: paste or upload, plus options.
   - Review: the accepted origins, rejected rows and duplicates, and every option the queued path
     would refuse (decision 1). The Start button is disabled while any option is refused or no
     origin was accepted.
   - Start: `POST /dashboard/runs`, the only dashboard action that leads to a request to a website.
     Uploading or reviewing never starts a run (decision 4).
   - The reviewed rows travel back as JSON in a hidden field. They are re-validated on Start, so
     tampering can only produce rows that are validated again, or a 400.
3. **The 15 tabs** are `templates/tabs/<key>.html`. The key comes from a closed list (`views.TABS`),
   never from a path the caller names.
   - Raw robots.txt is rendered line by line through autoescape. Each line's CSS class comes from a
     closed mapping of `DirectiveClass`, so a third-party string never becomes markup, a class or an
     attribute.
   - Additional Origins and Discovery Evidence show stored `DiscoveredHost` rows (ADR 0015).
   - Historical Versions diffs only this origin's stored versions, named by SHA-256 (ADR 0018).
4. **Security headers in the middleware.** `DASHBOARD_HEADERS` is applied to every `/dashboard`
   response, including the login redirect, error pages and downloads. It contains:
   - ADR 0006's CSP plus `form-action 'self'`;
   - `nosniff`, `X-Frame-Options: DENY` and `no-store`;
   - `Referrer-Policy: same-origin`, which departs from ADR 0006's `no-referrer`. The Chromium
     end-to-end test found that under `no-referrer` a form POST carries `Origin: null`. The CSRF
     check (§6) must refuse that, so the dashboard's own login was refused. With `same-origin` no
     referrer reaches another site, and the dashboard links to no other site anyway.
5. **Session.** `POST /dashboard/login` compares the key in constant time. It sets `ri_session` to
   the HMAC of the key, never the key itself: `HttpOnly`, `SameSite=Strict`, path `/dashboard`, and
   `Secure` over HTTPS. The cookie is not an API credential, because `/api/v1` still requires the
   Bearer key. With no key configured (loopback only, ADR 0005) there is no login.
6. **CSRF.** Every POST checks a double-submit token: the random `ri_csrf` cookie must equal a hidden
   field, compared in constant time, and the `Origin` header must match when it is present
   (`Origin: null` is refused). It
   applies even without an API key, because a run causes requests. A page on another site must not
   be able to start one through a local dashboard.
7. **HTMX is an enhancement, not a dependency.** Every page works without JavaScript:
   - tabs are links;
   - filters are a GET form;
   - an active run's page reloads itself with `<meta http-equiv="refresh" content="5">`, which the
     CSP allows.

   When `interfaces/dashboard/static/htmx.min.js` exists:
   - pages load it (`script-src 'self'`);
   - the progress block polls every 3 s and stops when the run closes;
   - tabs swap with `hx-get` and `hx-push-url`;
   - the meta refresh stays, inside `<noscript>`, so it applies only when JavaScript is off.
     (The 9d text said it was dropped; ADR 0025 corrected that when HTMX was vendored.)

   `htmx-config` disables eval, script tags and indicator styles.

   **Update, 2026-12-07:** HTMX 2.0.11 is now vendored, with the user's approval, and pinned by
   SHA-384. [ADR 0025](0025-vendored-htmx.md) records the source, the hash and the 0BSD licence, the
   final config, and the two further HTMX interactions (export creation and the health check).
   It also moved the meta refresh into `<noscript>`, as the list above now says.

## Consequences

- No inline script or style anywhere; a static test checks every template for `|safe`,
  autoescape switches, inline handlers, inline styles and `javascript:`.
- The results table is listed in input order and filtered server-side. Sorting is not offered,
  because the repository pages by a stable cursor (§2.27).
- The login form has no attempt limit. The key is at least 32 random characters (config validator),
  so guessing it is not practical, but repeated attempts are not slowed down (§2.27).
- The options the queued path refuses (discovery, variants, history, another ladder) are shown with
  that explanation instead of being hidden, so the UI states what the system cannot do yet.
