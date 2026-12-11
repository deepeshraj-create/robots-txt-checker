# 0005 — API authentication: local-only by default, API key to leave the loopback

- **Status:** accepted
- **Date:** 2026-12-04

## Context

The brief asks for "simple API-key or local-only auth, configurable, with an ADR for the choice".
The system is an operator tool, not a multi-tenant service: one or a few people submit origins and
read analyses. But it is also an **SSRF-shaped** application — it takes a URL from a caller and makes
a request — so an exposed instance is a more attractive target than its feature set suggests.

Both legacy apps had something here, worth learning from:

- `cloudflare-master-agent` required a Bearer `API_TOKEN` of at least 24 characters, rejected the
  `.env.example` placeholder, and **refused to bind to a non-loopback address** unless
  `ALLOW_REMOTE_BIND=1` was set explicitly (`src/config.js` `configProblems`). That combination of
  defaults is good and is kept.
- `robots_checker_web` had a full share mode with users, hashed passwords and session cookies
  (`lib/auth.js`). That is more than this system needs.

## Options considered

1. **Local-only by default; a static API key required to bind beyond loopback.**
2. Always require an API key, even on loopback.
3. Full user accounts with sessions, as `robots_checker_web` had.
4. OIDC / SSO.

## Decision

**Option 1.**

- **Default bind is `127.0.0.1`.** On loopback, no credential is required and the dashboard is
  usable immediately — the common case is one operator on one machine.
- **Binding to any other address requires both** a configured `api_key` of ≥ 32 characters **and**
  `allow_remote_bind=true`. Startup validation refuses to boot otherwise, with a message naming the
  two settings. A placeholder-looking key (containing `example`, `changeme`, `replace`) is rejected.
- **When a key is configured it is enforced on every route**, loopback included, so the deployed and
  local configurations do not diverge. Transport: `Authorization: Bearer <key>`, compared with
  `secrets.compare_digest`.
- **Always unauthenticated:** `/healthz` and `/readyz` (liveness and readiness, no payload detail).
  **Always authenticated when a key is set:** `/metrics`, and every `/api/v1` route and dashboard
  page.
- **Not our job:** TLS. The documentation states plainly that a remote deployment belongs behind a
  reverse proxy that terminates TLS; the app does not serve HTTPS.
- **CSRF.** The dashboard is HTMX over same-origin requests; state-changing dashboard routes require
  a `SameSite=Strict` double-submit token. The JSON API is exempt because it is Bearer-authenticated
  and not cookie-authenticated.
- **The key is never logged.** It joins the logger's redaction list alongside cookie and
  authorization values.

## Rationale

The threat that matters is an accidentally exposed instance being used as an SSRF proxy, and the
mitigation for that is the bind default plus the refusal to open up without a key — not a login
form. Adding user accounts would mean password storage, session management, lockout policy and a
user-admin UI: a large security surface for a tool with one operator, and the brief explicitly
scopes it out. Requiring a key even on loopback (option 2) would add friction to the primary
workflow for no real gain, since anything that can reach loopback can usually read the config file
holding the key.

## Consequences

- A shared-team deployment gets one shared key with no per-user attribution. If per-operator
  attribution is ever wanted, that is a new ADR, and `robots_checker_web/lib/auth.js` is the
  reference.
- There is no rate limiting of API callers themselves, only of outbound requests per origin. An
  authenticated caller can queue a large run; that is intended for an operator tool.
- Tests required before Stage 9 closes: a non-loopback bind without a key is refused; a placeholder
  key is refused; every `/api/v1` route returns 401 without the key when one is set; `/healthz` and
  `/readyz` stay open; the key never appears in logs.

## Addendum 2026-12-10: enforcing the rule on the real socket (open issue 46)

The decision above was implemented as a validator on the `server.host` *setting*. Nothing used that
setting to bind: the server was started with uvicorn, whose own `--host` flag picks the socket and
is never visible to the application. `uvicorn … --host 0.0.0.0` with no key therefore served the
whole API to the network, unauthenticated, while the setting still read `127.0.0.1`.

The rule is now enforced in two places:

1. **On every request** (`interfaces/api/middleware.py`, `client_is_local`): a request whose ASGI
   peer is not a loopback address gets 403 `remote_access_refused` on every path, `/healthz`
   included, before the key check, the body cap or routing, unless `server.allow_remote_bind` is
   true **and** an API key is configured. Loopback means an IPv4 or IPv6 loopback literal, or an
   IPv4-mapped IPv6 loopback; no peer at all is a Unix socket and local. A host name or a malformed
   value is not local. `X-Forwarded-For`, `Forwarded` and the like are never consulted. When remote
   access is configured, behaviour is unchanged: the key is required as before.
2. **At start-up** (`robots-intel serve`): it binds exactly `server.host`/`server.port` after
   `Settings()` validated them, so a non-loopback host without both settings refuses to start
   before any socket exists. It has no `--host` flag. `./tasks.ps1 run`/`serve` and `make run` use
   it. It also passes `proxy_headers=False`: uvicorn's proxy-header middleware is on by default and
   rewrites the ASGI client from `X-Forwarded-For` for any peer in `FORWARDED_ALLOW_IPS`. With that
   variable set to `*`, a remote request claiming `X-Forwarded-For: 127.0.0.1` passed the guard
   (found in review 2026-12-10; reproduced on a real loopback socket by
   `tests/integration/test_serve_socket.py` before the fix).

Residual: a reverse proxy on the same machine connects from loopback and looks local; anyone who
puts one in front must configure the key. Starlette's `TestClient` reports its peer as the string
`"testclient"`, which is refused; tests pass `client=("127.0.0.1", 50000)` rather than production
code trusting that string. Tests: `tests/integration/test_remote_access_guard.py`,
`tests/unit/test_cli_serve.py`, `tests/integration/test_serve_socket.py`.
