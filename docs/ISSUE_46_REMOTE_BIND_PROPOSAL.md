# Issue 46: the loopback-only rule is not applied to the real bind address — proposed fix

- **Status:** PROPOSAL, 2026-12-10. **Not implemented.** This changes a security boundary, so it
  waits for the user's review and explicit approval. Nothing in `src/` or `tests/` has changed.
- **Severity:** medium. The defaults are safe; exposure needs an operator to pass a non-loopback
  `--host` to uvicorn on purpose. But then the documented protection silently does not apply.
- **Related:** [ADR 0005](adr/0005-api-authentication.md) (API authentication),
  [ADR 0022](adr/0022-the-authenticated-api.md) §1 (the middleware), open issue 39 (one process).

## 1. Root cause

ADR 0005 decides: "Binding to any other address requires both a configured `api_key` of
≥ 32 characters and `allow_remote_bind=true`. Startup validation refuses to boot otherwise."

That validation exists, but it validates a **setting**, not the **socket**:

- `src/robots_intel/config.py`, `ServerSettings._remote_bind_needs_a_key` (lines 166–182) refuses
  a non-loopback `server.host` without `allow_remote_bind` and a key.
- **Nothing reads `server.host` or `server.port` to bind.** `grep` over `src/` finds them only in
  that validator. There is no `serve` command in the CLI (`interfaces/cli/main.py` has `analyse`,
  `version` and `adapters`).
- The server is started by uvicorn directly
  (`uv run uvicorn robots_intel.interfaces.api.app:create_app --factory`, in `CLAUDE.md`,
  `tasks.ps1` `run`/`serve`, `Makefile` `run`, `docs/api/GUIDE.md` §2). Uvicorn's own `--host`
  flag decides the socket, and the application never learns it: the ASGI lifespan carries no bind
  address.
- `src/robots_intel/interfaces/api/middleware.py` `RequestContextMiddleware` enforces the key
  **only when one is configured** (`_refusal`, line 262: `if configured is None: return None`).
  It never looks at where a request came from.

## 2. Why the current start command bypasses the protection

1. Uvicorn 0.55.0 defaults to `--host 127.0.0.1`, and `tasks.ps1` and the `Makefile` pass
   `--host 127.0.0.1` explicitly, so the **default** path is loopback-only. That is why this was
   not seen.
2. But `tasks.ps1 run -- --host 0.0.0.0` (via `@Rest`), `make run ARGS="--host 0.0.0.0"`, or a
   hand-typed `uvicorn … --host 0.0.0.0` binds every interface, while `Settings()` still sees the
   default `server.host=127.0.0.1` and passes validation.
3. With no key configured, the middleware lets every request through.

**Evidence** (in process, no socket opened; scratch script `bind_check.py`, 2026-12-10): with no
key and default settings, an ASGI request whose scope has `server=("0.0.0.0", 8000)` and
`client=("192.168.1.77", 51515)` answered **200** on `GET /api/v1/runs`.

The opposite mismatch is also possible but harmless: `server.host=0.0.0.0` with
`allow_remote_bind=true` and a key validates, yet uvicorn still binds `127.0.0.1`.

## 3. Affected files

| File | Role today | Change proposed |
|---|---|---|
| `src/robots_intel/interfaces/api/middleware.py` | API key, request ID, body cap | **Add** the client-address guard (§4.1) |
| `src/robots_intel/config.py` | `ServerSettings` validator, `is_loopback` | Reuse; **add** an `ipaddress`-based `is_loopback_address()` helper (pure) |
| `src/robots_intel/interfaces/cli/main.py` | `analyse`, `version`, `adapters` | **Add** a `serve` command that binds `server.host`/`server.port` (§4.2) |
| `tasks.ps1`, `Makefile` | `run`, `serve` call uvicorn | Call `robots-intel serve` instead (parity test updated) |
| `CLAUDE.md`, `docs/api/GUIDE.md`, `docs/WINDOWS.md` | start commands | Document `robots-intel serve` |
| `docs/adr/0005-api-authentication.md` | the rule | Addendum: how the rule is enforced on the real socket |
| tests (§6) | – | New tests, written first |

No migration, no dependency, no API contract change (`openapi.json` is unchanged: the guard
answers before routing, like the key check).

## 4. Proposed implementation

Two layers. Either alone closes most of the gap; together they fail safe.

### 4.1 Layer 1, always on: refuse a remote client unless remote access is configured

In `RequestContextMiddleware.__call__`, **before** the key check, the body cap and routing:

```python
remote = not _client_is_local(scope.get("client"))
if remote and not _remote_allowed(settings):
    await answer(
        403,
        "remote_access_refused",
        "This server accepts requests from this machine only. "
        "Remote access needs server.allow_remote_bind=true and server.api_key (ADR 0005).",
    )
    return
```

- `_client_is_local(client)`:
  - `client` missing (`None`): a Unix domain socket, which is local → local.
  - the host parses with `ipaddress.ip_address` → local only if `is_loopback`, or if it is an
    IPv4-mapped IPv6 address whose `ipv4_mapped` is loopback (`::ffff:127.0.0.1`).
  - anything else (a host that is not an IP literal) → **not local** (fail closed).
- `_remote_allowed(settings)`: `settings.server.allow_remote_bind is True` **and**
  `settings.server.api_key is not None`. No settings bound (the app is starting) → not allowed.
- It applies to **every** path, `/healthz`, `/readyz` and `/dashboard` included. A remote probe of
  an instance that was never configured for remote access learns nothing.
- When remote access *is* allowed, behaviour is exactly today's: the key is required on
  `/api/v1`, `/metrics` and the dashboard; `/healthz` and `/readyz` stay open.
- `X-Forwarded-For` and `Forwarded` are **not** consulted: they are chosen by the caller. A TLS
  proxy on the same host connects from loopback and passes; that deployment is the operator's
  choice and ADR 0005 already requires a key for it (stated as a residual risk, §8).

### 4.2 Layer 2: a `serve` command that binds the validated setting

`robots-intel serve [--reload]`:

1. builds `Settings()`. A non-loopback `server.host` without `allow_remote_bind` and a key raises
   here, **before any socket exists**, and the command exits non-zero with the validator's
   message;
2. calls `uvicorn.run("robots_intel.interfaces.api.app:create_app", factory=True,
   host=settings.server.host, port=settings.server.port, reload=…)`. There is no `--host` flag:
   the only way to choose the address is the validated setting.

`tasks.ps1 run`/`serve` and `make run` switch to it. Running uvicorn by hand stays possible and is
still covered by Layer 1.

### 4.3 How it fails safe before accepting remote requests

| Situation | Before | After |
|---|---|---|
| `robots-intel serve`, `server.host=0.0.0.0`, no key | (no such command) | **Refuses to start**: settings validation fails before the socket is bound |
| `uvicorn --host 0.0.0.0`, no key | Remote clients get 200 | Process starts, but **every** remote request gets 403 `remote_access_refused` before routing or reading the body. Nothing is served remotely |
| `uvicorn --host 0.0.0.0`, key, `allow_remote_bind=false` | Remote clients need the key | Remote clients get 403: the operator must also confirm `allow_remote_bind` |
| `uvicorn --host 0.0.0.0`, key, `allow_remote_bind=true` | Key required | Unchanged: key required |
| Any bind, loopback client | Unchanged | Unchanged |

Layer 1 cannot stop the socket from being bound when uvicorn is run by hand: the application is
never told the address. It guarantees instead that no remote request is ever answered with
content. Layer 2 gives the operator a start command that cannot bind wrongly at all.

## 5. Backward-compatibility impact

- **Loopback use (every documented command today): no change.** The dashboard, API, CLI,
  benchmarks (which use their own loopback fleet, ADR 0026) and the E2E tests connect from
  `127.0.0.1`.
- **A remote deployment without `allow_remote_bind=true`** that relied on the key alone now gets
  403. That configuration contradicts ADR 0005, so this is the fix, not a regression; the 403
  `detail` names the setting.
- **Starlette `TestClient`** reports its client as the string `"testclient"`, which is not an IP
  and would be refused (fail closed). 18 places in `tests/` use `TestClient`. **Decision needed:**
  (a, recommended) pass `client=("127.0.0.1", 50000)` in those tests (test-only change), or
  (b) treat the literal `"testclient"` as local. (b) is a string a real socket can never produce,
  but it puts a test affordance in production code. `httpx.ASGITransport` already defaults to
  `client=("127.0.0.1", 123)`.
- **New problem code** `remote_access_refused` (403). `openapi.json` lists per-route problem
  responses; whether to add 403 to `PROBLEM_RESPONSES` (a contract change, regenerated with
  `export_openapi.py`) is part of the review.
- **New CLI command** `serve`; `tasks.ps1`/`Makefile` change, so the parity test
  (`tests/benchmarks/test_task_parity.py`) is updated in the same change.

## 6. Tests (written first; each must fail before the fix)

**Middleware, pure ASGI scopes, no socket** (`tests/unit/test_remote_access_guard.py`, new):

| Case | Settings | Scope `client` | Expected |
|---|---|---|---|
| Loopback IPv4 | no key | `("127.0.0.1", 5)` | 200 on `/api/v1/runs`, `/healthz` |
| Loopback IPv6 | no key | `("::1", 5)` | 200 |
| IPv4-mapped loopback | no key | `("::ffff:127.0.0.1", 5)` | 200 |
| Unix socket | no key | `None` | 200 |
| **Remote, no key** | no key | `("192.168.1.77", 5)` | **403 `remote_access_refused`** on `/api/v1/runs`, `/healthz`, `/readyz`, `/dashboard`, `/metrics`; body never read (a receive that raises proves it) |
| Remote, key, `allow_remote_bind=false` | key | `("192.168.1.77", 5)` | 403 `remote_access_refused` even with the right bearer |
| **Remote, key, `allow_remote_bind=true`** | key + allow | `("192.168.1.77", 5)` | 401 `auth_missing` without the bearer; 200 with it; `/healthz` 200 without it |
| Non-IP client | no key | `("testclient", 5)` | 403 (fail closed) |
| Public IPv6 | no key | `("2001:db8::1", 5)` | 403 |
| Forged forwarding header | no key | `("192.168.1.77", 5)` + `X-Forwarded-For: 127.0.0.1` | 403 (header ignored) |
| Request ID | any refused case | – | the 403 carries `X-Request-ID` and `request_id` |

**`serve` command** (`tests/unit/test_cli_serve.py`, new; `uvicorn.run` replaced by a recorder, so
no socket):

| Case | Settings | Expected |
|---|---|---|
| Default | – | `uvicorn.run` called with `host="127.0.0.1"`, `port=8000`, `factory=True` |
| Remote, no key | `SERVER__HOST=0.0.0.0` | exit code ≠ 0, the validator's message; `uvicorn.run` **never called** |
| Remote, key, no allow | host + key | exit ≠ 0; never called |
| Remote, key, allow | host + key + allow | called with `host="0.0.0.0"` |
| No `--host` flag exists | – | `serve --host 0.0.0.0` is an argparse error |

**One real-socket check** (`tests/integration/`, loopback only): start `robots-intel serve` on an
ephemeral loopback port, `GET /healthz` is 200. No test binds a non-loopback interface.

**Gates after the change:** the full suite, `-m nocrawl`, coverage (85% / 95%), `mypy --strict`,
ruff, `lint-imports`, `export_openapi --check`, bandit.

## 7. Order of work, once approved

1. Write the §6 tests; run them and record that they fail on the current code.
2. Layer 1 in `middleware.py` (+ the helper in `config.py`); the TestClient decision from §5.
3. Layer 2 `serve`; `tasks.ps1`, `Makefile`, the parity test.
4. Docs: ADR 0005 addendum, `CLAUDE.md`, `docs/api/GUIDE.md` §2, `docs/WINDOWS.md`,
   `docs/LIMITATIONS.md` §2.38 closed, `docs/PROGRESS.md` issue 46 resolved with the commands.
5. Full gates; one commit on approval.

## 8. Residual risk after the fix

- A reverse proxy on the same host that forwards remote users to a loopback-bound app without a key
  looks local to the app. The app cannot tell; ADR 0005 already requires a key for any remote
  deployment, and the guide says so.
- Layer 1 runs inside the application: a different ASGI app mounted in front of it is outside this
  protection.
