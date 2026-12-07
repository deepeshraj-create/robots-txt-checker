# ADR 0025 — Vendored HTMX 2.0.11: pin, integrity, config and what it swaps

- **Status:** implemented and committed in `200de55` ("feat(dashboard): vendor htmx 2.0.11",
  2026-12-07), after the user's review and explicit approval of the commit. Proposed and reviewed
  the same day. Formal acceptance is part of the Stage 9 closing review.
- **Builds on:**
  - [ADR 0006](0006-dashboard-jinja2-htmx.md): HTMX is vendored as a pinned file, never loaded from a
    CDN, under a strict CSP;
  - [ADR 0024](0024-the-dashboard.md) §7: HTMX is an enhancement, and every page works without it.
- **Authorised by the user on 2026-12-07:** "Approved. Proceed with vendoring htmx 2.0.11 using the
  SHA-384 hash published by the official htmx.org documentation".

## The file

| | |
|---|---|
| Package | `htmx.org` |
| Version | **2.0.11** |
| Vendored file | `src/robots_intel/interfaces/dashboard/static/htmx.min.js` (52,182 bytes) |
| Licence | **0BSD** (Zero-Clause BSD), vendored beside it as `static/htmx.LICENSE.txt` |
| Source | the npm registry tarball `https://registry.npmjs.org/htmx.org/-/htmx.org-2.0.11.tgz` (217,700 bytes). The file is `package/dist/htmx.min.js` and the licence is `package/LICENSE`. |
| Tarball integrity | `sha512-Thx/WtpeOQqSrqBCw/A1cwGJGg4UrVa3+sW0GmrM3p4gJgO89ecH4qtbnyzDDWFvBTqjnIMCgELTNt636dtamA==`. It matches the registry's published `dist.integrity`. |
| File SHA-384 | `sha384-2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg`. It is the value htmx.org publishes for `htmx.org@2.0.11/dist/htmx.min.js`, on https://htmx.org/docs/ (Installing) and in the quick start on https://htmx.org/. |
| File SHA-256 | `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717` |

**How it was checked.** The file's SHA-384 was computed twice, with `openssl` and with Python's
`hashlib`, before it was copied. Both matched the published value.

A first instruction gave a different value, `H5Srcfyg…cLsK+V`. It does not appear on either
htmx.org page, so the file was not vendored against it. The user then approved the published value.

## Security advisories (checked 2026-12-07)

| Source | Result |
|---|---|
| GitHub Advisory Database API, `GET /advisories?ecosystem=npm&affects=htmx.org` (also `affects=htmx.org@2.0.11` and `affects=htmx`) | 0 advisories. A control query for `lodash` returned 5, so the query works. |
| OSV API, `POST /v1/query` for npm `htmx.org` 2.0.11, and for every version | `{}`, no vulnerabilities. A control query for `lodash` 4.17.15 returned 5. |
| github.com/bigskysoftware/htmx/security (SECURITY.md and advisories) | "There aren't any published security advisories". The supported versions are 4.x, 2.x and 1.9.x. |
| htmx CHANGELOG.md, entries 2.0.9 to 2.0.11 (2.0.11 dated 2026-09-22) | No entry is described as a security fix. 2.0.10 improved the escaping of a selector built during settling (`CSS.escape`, PR 3752). That is hardening, released before 2.0.11. |
| npm registry metadata (`registry.npmjs.org/htmx.org`) | dist-tags: `latest` is 2.0.11 and `next` is 4.0.2. 2.0.11 is the newest 2.x release. |
| htmx.org/docs, Security section | Guidance only, no vulnerability data. This dashboard already follows it: escaping, `selfRequestsOnly`, `allowScriptTags: false`, `allowEval: false`, `historyCacheSize: 0`, CSP and server-side CSRF. |

**Finding:** no published vulnerability affects htmx 2.0.11 or the 2.x line in these sources on
this date. That means none was found, not that none exists. The npm website (403) could not be read;
the registry API gave the same dist-tags.

**Maintenance, not a vulnerability:** htmx 4 is published under the `next` tag. 2.x is still
`latest` and is listed as supported, but a future end of 2.x support would mean re-evaluating.
HTMX was not upgraded.

## Decision

1. **Served from this origin only.** `GET /dashboard/static/htmx.min.js` returns the vendored bytes
   with the dashboard's security headers. No CDN is used at run time, and the CSP is unchanged:
   `script-src 'self'`, no `unsafe-inline` and no `unsafe-eval`.
2. **Subresource Integrity.** The script tag carries `integrity="sha384-2Oat…Vjg"`
   (`routes.HTMX_SHA384`), so the browser refuses a file that differs. A test recomputes the file's
   hash and compares it with a separate copy of the published value. A changed file fails the build,
   as ADR 0006 requires.
3. **A strict `htmx-config`** in a `<meta>` tag, which htmx reads with `JSON.parse`:
   - `allowEval: false`: no `hx-on`, `js:` or `eval` (the CSP would refuse them anyway);
   - `allowScriptTags: false`: a swapped fragment never runs a script;
   - `includeIndicatorStyles: false`: htmx injects no inline `<style>`;
   - `selfRequestsOnly: true`;
   - `historyCacheSize: 0` and `refreshOnHistoryMiss: true`. No page, and so no CSRF token, is
     copied into `sessionStorage`. Back and Forward reload the page from the server;
   - `responseHandling` swaps 4xx and 5xx responses too. Otherwise htmx would drop them, and a
     refused form would appear to do nothing.
4. **What HTMX does, each with its plain-HTML twin:**

   | Interaction | With HTMX | Without JavaScript |
   |---|---|---|
   | Run progress | `#progress` polls `/runs/{id}/progress` every 3 s. When the run has closed, the poll's response carries `HX-Refresh: true`, so the page reloads once and shows the results. | `<noscript><meta http-equiv="refresh" content="5"></noscript>` |
   | 15 tabs | `hx-get` of `/origins/{id}/tab/{key}` into `#tab-panel`, with `hx-push-url` of the full-page URL | an ordinary link to `?tab={key}` |
   | Create export | `hx-post` and `hx-select` of `#export-panel`; the 303 is followed | a form POST and a 303 |
   | Check browser health | `hx-post` and `hx-select` of `#health` | a form POST |

   Without the file, no page carries a script or an `hx-` attribute, and the run page has the plain
   meta refresh. With JavaScript off, the attributes are inert. The Chromium test runs the whole
   workflow that way too, and checks that HTMX made no request.
5. **Errors under HTMX.** When the request carries `HX-Request: true`, `error_page` adds
   `HX-Retarget: main`, `HX-Reselect: main` and `HX-Reswap: outerHTML`. The error page then replaces
   the page's `<main>`, instead of being put into a fragment's slot.
6. **The tab bar and the title follow the tab (review finding M1, fixed 2026-12-07).** The tab bar
   is `templates/_tab_nav.html`, `<nav class="tabs" id="tab-nav">`. The tab fragment
   (`_tab_fragment.html`) returns three things:
   - the panel;
   - the tab bar again, with `hx-swap-oob="true"`, so HTMX replaces it and `aria-current="page"`
     and `class="current"` move to the selected tab;
   - a top-level `<title>`, which HTMX applies to the document.

   Without JavaScript, the full page renders the same tab bar without `hx-swap-oob`.
7. **An expired session during an HTMX request (review finding M2, fixed 2026-12-07).** Before the
   fix, the middleware sent every request without a valid `ri_session` a 303 to
   `/dashboard/login`. The browser followed that 303 inside the XHR, and HTMX then swapped the
   whole login page into `#progress` or `#tab-panel`.
   - Now, when the request carries `HX-Request: true`, it gets a **204 with
     `HX-Redirect: /dashboard/login`** and an empty body. HTMX handles `HX-Redirect` before any
     swap, and loads the login page as a whole page.
   - A plain request still gets the 303. A 204 is used, not a 401: the dashboard's credential is
     a cookie, so there is no `WWW-Authenticate` scheme to name.
   - Authentication is unchanged: the same session check decides, and only the form of the
     refusal differs. A forged `HX-Request` header gets the same empty refusal.
8. **CSRF is unchanged.** An HTMX POST submits the form, hidden `csrf` field included, and the
   browser sends `Origin`. It goes through the same `csrf_ok` as a plain POST. Tests send HTMX's
   headers and check that a missing token, a wrong token, another origin and `Origin: null` are all
   refused with a 403, and that nothing is created.

## Consequences

- Login, logout, Review and Start, Cancel and Resume, and the results filter stay plain forms. They
  navigate to a new page, so swapping them would add nothing.
- Refreshing HTMX means: download the new release, compare its hash with the one htmx.org publishes,
  update `HTMX_VERSION`, `HTMX_SHA384`, the test's `PUBLISHED_SHA384` and this ADR, and run the
  Chromium test. The test also fails if a line-ending conversion changes the file: `htmx.min.js`
  contains no newline.
- Progress polls at a fixed 3 s; ADR 0006's back-off is not implemented (`docs/LIMITATIONS.md`
  §2.27).
