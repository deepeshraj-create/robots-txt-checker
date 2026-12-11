"""HTMX in the dashboard: the pinned file, its config, and what it swaps (ADR 0006, ADR 0024, ADR 0025).

These tests send the headers HTMX sends (``HX-Request``, and ``Origin`` on a POST),
so the server's side of every HTMX interaction is checked here. The Chromium test
in ``tests/e2e/test_dashboard_browser.py`` drives the real library.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from robots_intel.config import ServerSettings
from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.composition import Container
from robots_intel.interfaces.dashboard import routes
from robots_intel.interfaces.dashboard.views import TABS
from tests.fixtures.server import FixtureServer
from tests.integration.test_dashboard import assert_secured, drain, hidden, review, start, token

pytestmark = pytest.mark.anyio

PUBLISHED_SHA384 = "sha384-2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg"
"""From htmx.org's installation docs for ``htmx.org@2.0.11/dist/htmx.min.js``.

Copied here independently of the code, so a change to the code's constant does not change the test.
"""
LICENCE = routes.STATIC_DIR / "htmx.LICENSE.txt"
ORIGIN = "http://testserver"
HTMX_GET = {"HX-Request": "true", "HX-Current-URL": f"{ORIGIN}/dashboard"}
HTMX_POST = {**HTMX_GET, "Origin": ORIGIN}
ERROR_SWAP = {"hx-retarget": "main", "hx-reselect": "main", "hx-reswap": "outerHTML"}


@pytest.fixture
async def dash(local_container: Container, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    analysis = local_container.settings.analysis.model_copy(update={"export_dir": str(tmp_path / "exports")})
    local_container.settings = local_container.settings.model_copy(update={"analysis": analysis})
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        yield client


async def started_run(dash: httpx.AsyncClient, fixture_server: FixtureServer) -> str:
    csrf = await token(dash)
    started = await start(dash, (await review(dash, csrf, fixture_server.origin)).text)
    assert started.status_code == 303
    location: str = started.headers["location"]
    return location


def htmx_config(page: str) -> dict[str, object]:
    found = re.search(r"<meta name=\"htmx-config\" content='([^']*)'>", page)
    assert found is not None
    config: dict[str, object] = json.loads(html.unescape(found.group(1)))
    return config


# --------------------------------------------------------------------------- #
# The vendored file
# --------------------------------------------------------------------------- #


def test_the_vendored_file_is_the_published_htmx_2_0_11() -> None:
    body = routes.HTMX_FILE.read_bytes()
    digest = "sha384-" + base64.b64encode(hashlib.sha384(body).digest()).decode()
    assert digest == PUBLISHED_SHA384, "the vendored htmx.min.js is not the pinned release"
    assert routes.HTMX_SHA384 == PUBLISHED_SHA384
    assert routes.HTMX_VERSION == "2.0.11"
    assert b'version:"2.0.11"' in body
    assert b"\r" not in body, "a line-ending conversion would change the hash"


def test_the_htmx_licence_is_vendored_beside_it() -> None:
    text = LICENCE.read_text(encoding="utf-8")
    assert text.startswith("Zero-Clause BSD")
    assert "Permission to use, copy, modify, and/or distribute this software" in text


async def test_the_file_is_served_locally_with_the_security_headers(dash: httpx.AsyncClient) -> None:
    served = await dash.get("/dashboard/static/htmx.min.js")
    assert served.status_code == 200
    assert served.headers["content-type"].startswith("text/javascript")
    assert served.content == routes.HTMX_FILE.read_bytes()
    assert_secured(served)


async def test_pages_load_it_from_this_origin_with_integrity_and_a_strict_config(
    dash: httpx.AsyncClient,
) -> None:
    page = await dash.get("/dashboard")
    tag = f'<script src="/dashboard/static/htmx.min.js" integrity="{PUBLISHED_SHA384}" defer></script>'
    assert tag in page.text
    assert re.findall(r"<script[^>]*>", page.text) == [tag.removesuffix("</script>")], "one script, local"
    assert "cdn" not in page.text.lower()
    config = htmx_config(page.text)
    assert config["allowEval"] is False, "the CSP has no unsafe-eval; hx-on and js: stay off"
    assert config["allowScriptTags"] is False, "a swapped fragment never runs a script"
    assert config["includeIndicatorStyles"] is False, "the CSP has no unsafe-inline style"
    assert config["selfRequestsOnly"] is True
    assert config["historyCacheSize"] == 0, "no page, CSRF token included, is copied into sessionStorage"
    assert config["refreshOnHistoryMiss"] is True
    handling = config["responseHandling"]
    assert isinstance(handling, list)
    assert {"code": "[45]..", "swap": True, "error": True} in handling, "errors are shown, not dropped"
    assert "unsafe" not in page.headers["content-security-policy"], "nothing loosened for HTMX"


# --------------------------------------------------------------------------- #
# Run progress
# --------------------------------------------------------------------------- #


async def test_an_active_run_polls_and_reloads_once_when_it_closes(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    run_url = await started_run(dash, fixture_server)
    run_id = run_url.rsplit("/", 1)[-1]
    active = await dash.get(run_url)
    assert f'hx-get="/dashboard/runs/{run_id}/progress"' in active.text
    assert 'hx-trigger="every 3s"' in active.text, "an active run polls"
    assert '<noscript><meta http-equiv="refresh" content="5"></noscript>' in active.text, (
        "without JavaScript the page still reloads itself"
    )
    assert active.text.count('http-equiv="refresh"') == 1

    polled = await dash.get(f"{run_url}/progress", headers=HTMX_GET)
    assert polled.status_code == 200
    assert polled.text.lstrip().startswith('<section id="progress"')
    assert "<html" not in polled.text, "a fragment, not a page"
    assert "hx-refresh" not in polled.headers, "still running: keep polling"
    assert_secured(polled)

    await drain(local_container)
    closed = await dash.get(f"{run_url}/progress", headers=HTMX_GET)
    assert "hx-trigger" not in closed.text, "a closed run stops polling"
    assert closed.headers["hx-refresh"] == "true", "the page reloads once to show the results"
    plain = await dash.get(f"{run_url}/progress")
    assert "hx-refresh" not in plain.headers, "only HTMX is told to refresh"
    finished = await dash.get(run_url)
    assert 'http-equiv="refresh"' not in finished.text
    assert 'id="results"' in finished.text


async def test_a_poll_for_a_missing_run_shows_the_error_in_main(dash: httpx.AsyncClient) -> None:
    missing = await dash.get("/dashboard/runs/none/progress", headers=HTMX_GET)
    assert missing.status_code == 404
    assert {k: missing.headers[k] for k in ERROR_SWAP} == ERROR_SWAP
    assert "<main>" in missing.text
    plain = await dash.get("/dashboard/runs/none/progress")
    assert "hx-retarget" not in plain.headers, "a plain request gets the page as it is"


# --------------------------------------------------------------------------- #
# Tabs and navigation
# --------------------------------------------------------------------------- #


async def test_tabs_swap_the_panel_and_push_the_full_page_url(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    run_url = await started_run(dash, fixture_server)
    await drain(local_container)
    run_page = await dash.get(run_url)
    found = re.search(r'href="(/dashboard/origins/([^"?]+))"', run_page.text)
    assert found is not None
    origin_url, origin_id = found.group(1), found.group(2)
    page = await dash.get(origin_url)
    assert page.text.count('hx-target="#tab-panel"') == len(TABS)
    for key, _ in TABS:
        link = (
            f'href="{origin_url}?tab={key}" hx-get="/dashboard/origins/{origin_id}/tab/{key}" '
            f'hx-target="#tab-panel" hx-swap="outerHTML" hx-push-url="{origin_url}?tab={key}"'
        )
        assert link in page.text, f"tab {key}: a real link first, HTMX on top"
        fragment = await dash.get(f"/dashboard/origins/{origin_id}/tab/{key}", headers=HTMX_GET)
        assert fragment.status_code == 200
        assert fragment.text.lstrip().startswith(f'<section id="tab-panel" class="panel" data-tab="{key}">')
        assert "<html" not in fragment.text
        assert_secured(fragment)
        pushed = await dash.get(f"{origin_url}?tab={key}")
        assert pushed.status_code == 200, "the pushed URL opens the same tab as a whole page"
        assert f'data-tab="{key}"' in pushed.text
        check_the_tab_bar_and_title(fragment.text, pushed.text, origin_url, key)
    unknown = await dash.get(f"/dashboard/origins/{origin_id}/tab/nope", headers=HTMX_GET)
    assert unknown.status_code == 404
    assert unknown.headers["hx-retarget"] == "main"


def selected_tabs(nav: str) -> tuple[list[str], list[str]]:
    """The tab keys marked ``aria-current="page"`` and those with ``class="current"``."""
    links = re.findall(r"<a [^>]*>", nav)
    current = [re.search(r"\?tab=([a-z_-]+)", a) for a in links if 'aria-current="page"' in a]
    styled = [re.search(r"\?tab=([a-z_-]+)", a) for a in links if 'class="current"' in a]
    return [m.group(1) for m in current if m], [m.group(1) for m in styled if m]


def one_nav(text: str) -> str:
    navs = re.findall(r'<nav class="tabs" id="tab-nav"[^>]*>.*?</nav>', text, re.S)
    assert len(navs) == 1, "exactly one tab bar"
    nav: str = navs[0]
    return nav


def check_the_tab_bar_and_title(fragment: str, page: str, origin_url: str, key: str) -> None:
    """M1: the tab bar and the title follow the selected tab, with HTMX and without it."""
    swapped = one_nav(fragment)
    assert swapped.startswith('<nav class="tabs" id="tab-nav" aria-label="Analysis" hx-swap-oob="true">'), (
        "the fragment replaces the tab bar out of band"
    )
    full = one_nav(page)
    assert "hx-swap-oob" not in full, "the full page's tab bar is an ordinary element"
    for nav in (swapped, full):
        assert selected_tabs(nav) == ([key], [key]), f"only {key} is selected"
        assert f'<a href="{origin_url}?tab={key}"' in nav, "each tab is still a real link"
    titles = re.findall(r"<title>([^<]*)</title>", fragment)
    page_title = re.findall(r"<title>([^<]*)</title>", page)
    assert len(titles) == 1, "one <title> at the fragment's top level, which HTMX applies"
    assert titles == page_title, "the swapped title is the full page's title"
    assert html.unescape(titles[0]).endswith(f" · {dict(TABS)[key]} · robots-intel")


# --------------------------------------------------------------------------- #
# HTMX POSTs and CSRF
# --------------------------------------------------------------------------- #


async def test_htmx_posts_are_held_to_the_same_csrf_check(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    run_url = await started_run(dash, fixture_server)
    await drain(local_container)
    exports_url = f"{run_url}/exports"
    page = await dash.get(exports_url)
    assert (
        f'hx-post="{exports_url}" hx-target="#export-panel" hx-select="#export-panel" '
        'hx-swap="outerHTML" hx-disabled-elt="find button"'
    ) in page.text
    assert f'method="post" action="{exports_url}"' in page.text, "the plain form still posts"
    csrf = hidden(page.text, "csrf")
    form = {"report_format": "json", "include_diagnostics": "on"}

    refusals = {
        "no token": ({}, HTMX_POST),
        "wrong token": ({"csrf": "x" * 43}, HTMX_POST),
        "other origin": ({"csrf": csrf}, {**HTMX_GET, "Origin": "http://evil.invalid"}),
        "opaque origin": ({"csrf": csrf}, {**HTMX_GET, "Origin": "null"}),
    }
    for case, (extra, headers) in refusals.items():
        refused = await dash.post(exports_url, data={**form, **extra}, headers=headers)
        assert refused.status_code == 403, case
        assert {k: refused.headers[k] for k in ERROR_SWAP} == ERROR_SWAP, case
        assert "Form expired" in refused.text, case
        assert_secured(refused)
    async with local_container.unit_of_work() as uow:
        run_id = run_url.rsplit("/", 1)[-1]
        assert await uow.exports.list_for_run(run_id) == (), "no refused POST created an export"

    created = await dash.post(exports_url, data={**form, "csrf": csrf}, headers=HTMX_POST)
    assert created.status_code == 303, "HTMX follows the redirect and selects the panel"
    listed = await dash.get(created.headers["location"], headers=HTMX_GET)
    assert re.search(r'<section id="export-panel">.*<table class="data" id="exports">', listed.text, re.S)
    bad = await dash.post(exports_url, data={"csrf": csrf, "report_format": "exe"}, headers=HTMX_POST)
    assert bad.status_code == 422
    problem = r'<section id="export-panel">\s*<p class="problem" role="alert">Choose a format\.'
    assert re.search(problem, bad.text), "the error is inside the panel HTMX swaps"
    assert fixture_server.log.paths == ("/robots.txt",), "exporting fetched nothing"


async def test_the_health_check_swaps_its_section_and_needs_the_token(dash: httpx.AsyncClient) -> None:
    page = await dash.get("/dashboard/system")
    assert (
        'hx-post="/dashboard/system/check" hx-target="#health" hx-select="#health" '
        'hx-swap="outerHTML" hx-disabled-elt="find button"'
    ) in page.text
    refused = await dash.post("/dashboard/system/check", data={}, headers=HTMX_POST)
    assert refused.status_code == 403
    assert refused.headers["hx-retarget"] == "main"
    cross = await dash.post(
        "/dashboard/system/check",
        data={"csrf": hidden(page.text, "csrf")},
        headers={**HTMX_GET, "Origin": "http://evil.invalid"},
    )
    assert cross.status_code == 403
    checked = await dash.post(
        "/dashboard/system/check", data={"csrf": hidden(page.text, "csrf")}, headers=HTMX_POST
    )
    assert checked.status_code == 200
    assert re.search(r'<section id="health">.*Checked just now\..*</section>', checked.text, re.S)


# --------------------------------------------------------------------------- #
# The plain-HTML fallback
# --------------------------------------------------------------------------- #


async def test_without_the_file_every_page_is_plain_html(
    dash: httpx.AsyncClient,
    local_container: Container,
    fixture_server: FixtureServer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(routes, "HTMX_FILE", tmp_path / "absent.js")
    assert (await dash.get("/dashboard/static/htmx.min.js")).status_code == 404
    run_url = await started_run(dash, fixture_server)
    active = await dash.get(run_url)
    assert '<meta http-equiv="refresh" content="5">' in active.text
    assert "<noscript>" not in active.text
    await drain(local_container)
    pages = [
        await dash.get("/dashboard"),
        await dash.get(run_url),
        await dash.get(f"{run_url}/exports"),
        await dash.get("/dashboard/system"),
    ]
    origin = re.search(r'href="(/dashboard/origins/[^"?]+)"', pages[1].text)
    assert origin is not None
    pages.append(await dash.get(origin.group(1)))
    for page in pages:
        assert page.status_code == 200
        assert "<script" not in page.text, page.url
        assert not re.search(r"\shx-[a-z-]+=", page.text), page.url


# --------------------------------------------------------------------------- #
# M2: an expired session during an HTMX request
# --------------------------------------------------------------------------- #

KEY = "k3y-for-tests-only-" + "Hx7Rq2Wm5Tn8Lp3Kv6Zc1Mb4"  # pragma: allowlist secret
LOGIN_REDIRECT = {"hx-redirect": "/dashboard/login"}


@pytest.fixture
async def keyed(local_container: Container, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    analysis = local_container.settings.analysis.model_copy(update={"export_dir": str(tmp_path / "exports")})
    local_container.settings = local_container.settings.model_copy(
        update={"analysis": analysis, "server": ServerSettings(api_key=SecretStr(KEY), run_worker=False)}
    )
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        yield client


async def sign_in(client: httpx.AsyncClient) -> None:
    form = await client.get("/dashboard/login")
    signed_in = await client.post(
        "/dashboard/login", data={"csrf": hidden(form.text, "csrf"), "api_key": KEY}, follow_redirects=False
    )
    assert signed_in.status_code == 303
    assert client.cookies.get("ri_session", path="/dashboard") is not None


def assert_sent_to_login_by_htmx(response: httpx.Response) -> None:
    assert response.status_code == 204, "no 303 for the XHR to follow into a fragment"
    assert {k: response.headers[k] for k in LOGIN_REDIRECT} == LOGIN_REDIRECT
    assert "location" not in response.headers
    assert response.content == b"", "nothing protected is sent"
    assert_secured(response)


async def test_an_expired_session_sends_htmx_to_the_login_page(
    keyed: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    await sign_in(keyed)
    run_url = await started_run(keyed, fixture_server)
    run_id = run_url.rsplit("/", 1)[-1]
    progress = f"{run_url}/progress"
    assert (await keyed.get(progress, headers=HTMX_GET)).status_code == 200, "signed in: the poll works"
    await drain(local_container)
    run_page = await keyed.get(run_url)
    found = re.search(r'href="/dashboard/origins/([^"?]+)"', run_page.text)
    assert found is not None
    tab = f"/dashboard/origins/{found.group(1)}/tab/raw"
    assert (await keyed.get(tab, headers=HTMX_GET)).status_code == 200
    csrf = hidden(run_page.text, "csrf")

    keyed.cookies.delete("ri_session", path="/dashboard")  # the session expires
    assert_sent_to_login_by_htmx(await keyed.get(progress, headers=HTMX_GET))
    assert_sent_to_login_by_htmx(await keyed.get(tab, headers=HTMX_GET))
    export = await keyed.post(
        f"{run_url}/exports", data={"csrf": csrf, "report_format": "json"}, headers=HTMX_POST
    )
    assert_sent_to_login_by_htmx(export)
    async with local_container.unit_of_work() as uow:
        assert await uow.exports.list_for_run(run_id) == (), "the CSRF token alone does not sign in"

    for path in (progress, tab, run_url):
        plain = await keyed.get(path, follow_redirects=False)
        assert plain.status_code == 303, f"{path}: a plain request keeps the 303"
        assert plain.headers["location"] == "/dashboard/login"
        assert "hx-redirect" not in plain.headers
        assert plain.content == b""

    keyed.cookies.set("ri_session", "forged-" + "0" * 57, domain="testserver", path="/dashboard")
    assert_sent_to_login_by_htmx(await keyed.get(tab, headers=HTMX_GET))
    not_htmx = await keyed.get(tab, headers={"HX-Request": "false"}, follow_redirects=False)
    assert not_htmx.status_code == 303, "only HX-Request: true changes the answer"
    assert (await keyed.get("/dashboard/login", headers=HTMX_GET)).status_code == 200, "login stays open"


async def retrieval_tab(dash: httpx.AsyncClient, local_container: Container, server: FixtureServer) -> str:
    run_url = await started_run(dash, server)
    await drain(local_container)
    found = re.search(r'href="/dashboard/origins/([^"?]+)"', (await dash.get(run_url)).text)
    assert found is not None
    fragment = await dash.get(f"/dashboard/origins/{found.group(1)}/tab/retrieval", headers=HTMX_GET)
    assert fragment.status_code == 200
    return fragment.text


async def test_the_retrieval_tab_explains_a_success_and_why_each_method_ran(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    text = await retrieval_tab(dash, local_container, fixture_server)
    assert 'id="retrieval-overview"' in text
    assert "Automatic (no manual method selection)" in text
    assert '<strong id="final-outcome">success</strong>' in text
    assert "(not a success)" not in text
    assert "First configured method." in text
    assert '<th scope="col">Why invoked</th>' in text
    assert fixture_server.log.paths == ("/robots.txt",)


async def test_the_retrieval_tab_never_shows_a_challenge_as_a_success(
    dash: httpx.AsyncClient, local_container: Container
) -> None:
    with FixtureServer(root_mode="challenge") as server:
        text = await retrieval_tab(dash, local_container, server)
        assert server.log.paths == ("/robots.txt",), "a challenge stops: one request, no fallback"
    assert '<strong id="final-outcome">cloudflare_challenge</strong> (not a success)' in text
    guidance = text.split('id="outcome-guidance"', 1)[1].split("</dl>", 1)[0]
    assert "restriction set by the site" in guidance
    assert "<dt>Fallback permitted by this outcome</dt><dd>no</dd>" in guidance
    assert "<dt>Site owner action needed</dt><dd>yes</dd>" in guidance
    assert "<dt>Successful method</dt><dd>none</dd>" in text
