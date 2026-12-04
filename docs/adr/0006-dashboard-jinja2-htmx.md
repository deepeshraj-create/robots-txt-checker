# 0006 — Dashboard: server-rendered Jinja2 + HTMX, no JS build

- **Status:** accepted
- **Date:** 2026-12-04

## Context

The dashboard is the **primary** workflow, not a secondary view: 15 per-origin tabs, a run-progress
view that updates live, a filterable results table, a system-health page and an exports page. The
brief's default is server-rendered Jinja2 + HTMX with a small pinned CSS framework, served by the
same FastAPI app, and says to choose a SPA only if the audit shows a strong reason.

The audit does not show one. The legacy dashboards are plain hand-written JavaScript with no build
step at all — `cloudflare-master-agent/public/robots.js` is 40 KB of vanilla DOM code,
`robots_checker_web/public/app.js` is 1,084 lines — and they delivered the same kind of UI. There is
no component library, no state-management problem and no existing front-end toolchain to inherit.

The content is also **untrusted input**: robots.txt bodies, response headers and discovered host
names all come from third parties and are displayed verbatim, including a raw-file view with line
numbers.

## Options considered

1. **Jinja2 + HTMX, server-rendered** (the brief's default).
2. A SPA (React/Vue) with a JS build step against the JSON API.
3. Hand-written vanilla JS, as both legacy apps did.

## Decision

**Option 1.**

- Templates in `interfaces/dashboard/templates/`, static assets in `interfaces/dashboard/static/`,
  served by the same FastAPI app. No Node, no bundler, no `package.json` anywhere in the repository.
- HTMX and the CSS framework are **vendored as pinned files** with their SHA-256 recorded, not
  loaded from a CDN. The CSP therefore needs no third-party origin, and the build is reproducible
  offline.
- **Live updates:** HTMX polling for run progress, at an interval that backs off as a run ages.
  Server-Sent Events are the planned upgrade if polling proves inadequate — the endpoint shape is
  the same, so it is a contained change.
- **Escaping:** Jinja2 autoescape on. The raw robots.txt view renders line by line through the
  template, never with `|safe`, never via `innerHTML`. Highlighting of unknown and invalid lines is
  done with CSS classes chosen server-side from the `RobotsDirective` classification, so no
  attacker-controlled string ever becomes markup.
- **CSP:** `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:;
  object-src 'none'; base-uri 'none'; frame-ancestors 'none'`. No `unsafe-inline`, which HTMX does
  not require. Also `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`.
- The same use cases back the API and the dashboard; dashboard routes return HTML fragments from the
  application layer's results, and hold no business logic.

## Rationale

Server rendering is the shorter path to correctness for this specific UI. The hardest requirement is
not interactivity — it is displaying hostile text safely in 15 dense tabs, and template autoescaping
plus a strict CSP is a far smaller attack surface than client-side rendering of the same data. The
brief also forbids a separate JS build, and a SPA would need one.

The cost is honest: deep client-side interactions (drag-reorder, optimistic updates, complex
client-side filtering) would be awkward. None is required here. Filtering and sorting the results
table are server-side, which is also what lets them work over runs of thousands of origins without
shipping the whole dataset to the browser.

## Consequences

- Each filter or sort is a round trip. Acceptable for a local or LAN tool; the queries are indexed.
- Playwright E2E drives the real dashboard and captures the screenshots the brief requires as
  deliverable 17 — real captures, not mock-ups.
- Vendored assets must be refreshed deliberately; their pinned hashes are checked in CI so a silent
  change fails the build.
- Tests required before Stage 9 closes: a robots.txt body containing `<script>`,
  `"><img onerror=...>` and a `javascript:` URL renders inert in every tab that displays it; the CSP
  header is present on every dashboard response; no template uses `|safe` on third-party content
  (asserted by a static test).
