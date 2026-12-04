# 0001 — Python 3.12 stack, with the legacy Node tree as read-only reference

- **Status:** accepted
- **Date:** 2026-12-04
- **Deciders:** project owner (explicit decision), implementing engineer

## Context

The rebuild brief specifies Python 3.12 managed by uv, FastAPI, SQLAlchemy 2.x with
Alembic, and a Jinja2 + HTMX dashboard. The system being replaced is written in
Node.js:

- `cloudflare-master-agent` v4.0.0 — ~60 ES-module source files (~400 KB) with a robots
  engine (`src/robots/analyze.js` 37 KB, `parser.js`, `fetch.js` 25 KB, `export.js`,
  `inputs.js`), two generations of diagnostics (`src/diagnostics/*`, `src/diagnose/*`),
  Edge and Camoufox browser adapters, an SSRF guard, a JSON file store, an Express API and
  a built dashboard. 20 `*.test.js` files (4,657 lines in `test/`) running **417 tests**.
- `robots_checker_web` v1.0.0 — an earlier app with crawler components that are explicitly
  out of scope for the new system.

Choosing the brief's stack therefore means a reimplementation, not a port. That changes
scope materially, so it was escalated rather than assumed.

## Options considered

1. **Python 3.12 as specified.** Clean-architecture rebuild. The legacy tree becomes
   read-only specification material.
2. **TypeScript / Node, via an ADR overriding section 3.** Reuse the existing parser,
   analyzer and diagnostics; far less work to reach a production-grade result.
3. **Hybrid:** Python core, keep the existing JavaScript dashboard.

## Decision

**Option 1.** The new tree is Python 3.12 + uv (committed `uv.lock`) + FastAPI +
SQLAlchemy 2.x async + Alembic + a Jinja2/HTMX dashboard, with httpx, curl_cffi,
Playwright and Camoufox retrieval adapters, exactly as the brief specifies.

The legacy Node tree is treated as read-only reference material and is **not** discarded
as a source of truth:

- Stage 2 audits the existing parser, analyzer, Cloudflare Master Agent, diagnostics and
  all 35 test files across both apps (499 tests). Done: see [AUDIT.md](../AUDIT.md).
- Existing business logic is reimplemented in Python, preserving behaviour and
  capabilities, rather than redesigned from scratch where the legacy behaviour is correct.
- Existing test cases are converted into Python regression tests, and the old and new
  implementations are compared against identical fixtures.

## Rationale

The requirement set is Python-native in the places that matter most:

- `curl_cffi` has no Node equivalent. Without Python there is no curl_cffi adapter at all,
  and the brief requires one.
- Camoufox is a Python library. The legacy system already reaches it by shelling out to
  `py/camoufox_helper.py` (32 KB) — evidence that the Node side was already paying a
  cross-language tax for this.
- The parser-correctness strategy depends on `hypothesis` property tests and differential
  testing against `protego` and Google's robotstxt library. Those are Python.
- The quality gates the brief enforces (mypy `--strict`, import-linter contracts,
  Alembic migration up/down checks, pip-audit, bandit) are Python tooling.

## Consequences

**Accepted costs**

- The robots parser/analyzer (~42 KB of JS) and the diagnostics suite (~90 KB) are
  rewritten rather than reused. This is the single largest cost of the decision.
- The 35 existing JS test files (499 tests, all passing — AUDIT.md §1) are rewritten as
  Python tests. They are the behavioural baseline, not inherited coverage.
- Reimplementation drift is a real risk. Mitigated by the Stage 2 audit becoming the
  Stage 6 regression checklist, by converting legacy test cases into Python fixtures, and
  by old-vs-new differential runs on identical inputs.
- Two languages remain in the repository root during the transition: the legacy Node tree
  (frozen) and the new Python tree.

**Benefits**

- One language for domain, adapters, API, persistence, jobs, CLI and dashboard; no JS
  build step.
- All four required retrieval adapters become implementable natively.
- The brief's gate structure applies without substitution.

**Guardrails**

- The new tree must not import from, shell out to, or depend on the legacy tree.
- The legacy tree must remain unmodified. A verified backup was taken first (see ADR 0002
  and `backups/PRE_REBUILD_MANIFEST.md`).
