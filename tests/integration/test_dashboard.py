"""Stage 9d: the dashboard workflow, its escaping, CSRF and session handling (ADR 0006, ADR 0024).

Driven through the ASGI app with a real container and the local fixture
server. Three properties are checked throughout: every response carries the
CSP; text from a hostile robots.txt is displayed, never interpreted; and
nothing reaches a website before the explicit Start, or after it except the
one robots.txt.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from robots_intel.application.use_cases.run_control import RunRequest
from robots_intel.config import ServerSettings, Settings
from robots_intel.domain.status import AdapterName
from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.api.middleware import dashboard_session_token
from robots_intel.interfaces.composition import Container
from robots_intel.interfaces.dashboard.views import TABS
from tests.fixtures import server as fixture_module
from tests.fixtures.server import FixtureServer

pytestmark = pytest.mark.anyio

KEY = "k3y-for-tests-only-" + "D7wQ2nRt5Yx8Lp3Kv6Zc1Mb4"  # pragma: allowlist secret
HOSTILE = (
    b"User-agent: *\n"
    b"Disallow: /<script>alert(1)</script>\n"
    b'Allow: /"><img src=x onerror=alert(2)>\n'
    b"Sitemap: javascript:alert(3)\n"
    b"X-Evil: <b onmouseover=alert(4)>hi</b>\n"
    b"# <iframe src=//evil.invalid></iframe>\n"
)
CSP = "default-src 'self'; script-src 'self'"


@pytest.fixture
async def dash(local_container: Container, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    analysis = local_container.settings.analysis.model_copy(update={"export_dir": str(tmp_path / "exports")})
    local_container.settings = local_container.settings.model_copy(update={"analysis": analysis})
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


@pytest.fixture
async def keyed(local_container: Container) -> AsyncIterator[httpx.AsyncClient]:
    settings: Settings = local_container.settings.model_copy(
        update={"server": ServerSettings(api_key=SecretStr(KEY), run_worker=False)}
    )
    local_container.settings = settings
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


def hidden(page: str, name: str) -> str:
    found = re.search(rf'name="{name}" value="([^"]*)"', page)
    assert found is not None, f"no hidden field {name}"
    return html.unescape(found.group(1))


async def token(client: httpx.AsyncClient, path: str = "/dashboard/new") -> str:
    page = await client.get(path)
    assert page.status_code == 200, page.text
    return hidden(page.text, "csrf")


def assert_secured(response: httpx.Response) -> None:
    assert response.headers["content-security-policy"].startswith(CSP), response.request.url
    assert "unsafe-inline" not in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "same-origin"
    assert response.headers["x-frame-options"] == "DENY"


async def review(client: httpx.AsyncClient, csrf: str, urls: str, **options: str) -> httpx.Response:
    return await client.post(
        "/dashboard/new/review",
        data={"csrf": csrf, "urls": urls, "parser_profile": "rfc9309", "adapters": "http", **options},
        files={"file": ("", b"", "application/octet-stream")},
    )


async def start(client: httpx.AsyncClient, reviewed: str) -> httpx.Response:
    form = {
        "csrf": hidden(reviewed, "csrf"),
        "rows_json": hidden(reviewed, "rows_json"),
        "source": hidden(reviewed, "source"),
        "parser_profile": hidden(reviewed, "parser_profile"),
        "probe_paths": hidden(reviewed, "probe_paths"),
        "adapters": re.findall(r'name="adapters" value="([^"]+)"', reviewed) or ["http"],
    }
    for name in ("discover_hosts", "include_history"):
        if f'name="{name}" value="on"' in reviewed:
            form[name] = "on"
    return await client.post("/dashboard/runs", data=form)


async def drain(container: Container) -> None:
    worker = container.job_worker(owner="test")
    while await worker.run_once():
        pass


async def check_every_tab(dash: httpx.AsyncClient, origin_url: str) -> None:
    origin_id = origin_url.rsplit("/", 1)[-1]
    for key, label in TABS:
        tab = await dash.get(f"{origin_url}?tab={key}")
        assert tab.status_code == 200, (key, tab.text[:300])
        assert html.escape(label) in tab.text
        assert_secured(tab)
        fragment = await dash.get(f"/dashboard/origins/{origin_id}/tab/{key}")
        assert fragment.status_code == 200
        assert fragment.text.lstrip().startswith('<section id="tab-panel"'), key
    sitemaps = await dash.get(f"{origin_url}?tab=sitemaps")
    assert "never fetched" in sitemaps.text


async def check_a_csv_export(dash: httpx.AsyncClient, run_url: str) -> None:
    exports_url = f"{run_url}/exports"
    csrf = await token(dash, exports_url)
    created = await dash.post(
        exports_url, data={"csrf": csrf, "report_format": "csv", "include_diagnostics": "on"}
    )
    assert created.status_code == 303
    listed = await dash.get(exports_url)
    download = re.search(r'href="(/dashboard/runs/[^"]+/download)"', listed.text)
    assert download is not None
    got = await dash.get(download.group(1))
    assert got.status_code == 200
    assert got.headers["content-disposition"].startswith("attachment")
    assert got.content[:2] == b"PK", "csv is a zip of tables"
    assert_secured(got)


async def test_the_whole_workflow_from_input_to_export(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    overview = await dash.get("/dashboard")
    assert overview.status_code == 200
    assert_secured(overview)
    assert "No runs yet" in overview.text

    csrf = await token(dash)
    reviewed = await review(dash, csrf, f"{fixture_server.origin}\nnot a url\n{fixture_server.origin}")
    assert reviewed.status_code == 200, reviewed.text
    assert "Nothing has been requested yet" in reviewed.text
    assert fixture_server.log.paths == (), "reviewing sends nothing"
    async with local_container.unit_of_work() as uow:
        assert (await uow.runs.list(cursor=None, limit=5)).items == (), "reviewing starts no run"

    started = await start(dash, reviewed.text)
    assert started.status_code == 303, started.text
    run_url = started.headers["location"]
    assert run_url.startswith("/dashboard/runs/")
    await drain(local_container)
    assert set(fixture_server.log.paths) == {"/robots.txt"}, "only the robots.txt was requested"

    run_page = await dash.get(run_url)
    assert run_page.status_code == 200
    assert "completed" in run_page.text
    assert "not a url" in run_page.text, "the rejected row is listed"
    assert '<meta http-equiv="refresh"' not in run_page.text, "a closed run does not reload"
    origin_link = re.search(r'href="(/dashboard/origins/[^"]+)"', run_page.text)
    assert origin_link is not None
    origin_url = origin_link.group(1)
    await check_every_tab(dash, origin_url)

    progress = await dash.get(f"{run_url}/progress")
    assert progress.text.lstrip().startswith('<section id="progress"')
    assert "hx-trigger" not in progress.text, "a closed run stops polling"

    await check_a_csv_export(dash, run_url)
    assert set(fixture_server.log.paths) == {"/robots.txt"}, "exporting sends nothing"

    system = await dash.get("/dashboard/system")
    assert system.status_code == 200
    for component in (
        "Database",
        "Job worker",
        "Master Agent",
        "http",
        "curl_cffi",
        "playwright",
        "camoufox",
    ):
        assert component in system.text


async def test_hostile_robots_txt_renders_inert_in_every_tab(
    dash: httpx.AsyncClient,
    local_container: Container,
    fixture_server: FixtureServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(fixture_module.ROBOTS_BODIES, "/robots.txt", HOSTILE)
    csrf = await token(dash)
    reviewed = await review(dash, csrf, fixture_server.origin)
    started = await start(dash, reviewed.text)
    await drain(local_container)
    run_page = await dash.get(started.headers["location"])
    origin_url = re.search(r'href="(/dashboard/origins/[^"]+)"', run_page.text)
    assert origin_url is not None
    seen_escaped = False
    for key, _ in TABS:
        page = (await dash.get(f"{origin_url.group(1)}?tab={key}")).text
        assert "<script>alert" not in page, key
        assert "<img src=x" not in page, key
        assert "<b onmouseover" not in page, key
        assert "<iframe" not in page, key
        assert 'href="javascript:' not in page, key
        seen_escaped = seen_escaped or "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert seen_escaped, "the hostile text is shown, escaped"
    raw = (await dash.get(f"{origin_url.group(1)}?tab=raw")).text
    assert 'class="line-unknown"' in raw, "the unknown X-Evil line is highlighted by a server-chosen class"


async def test_a_form_without_the_csrf_token_or_from_another_origin_is_refused(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    csrf = await token(dash)
    reviewed = await review(dash, csrf, fixture_server.origin)
    form = {"rows_json": hidden(reviewed.text, "rows_json"), "adapters": "http"}
    missing = await dash.post("/dashboard/runs", data=form)
    assert missing.status_code == 403
    wrong = await dash.post("/dashboard/runs", data={**form, "csrf": "x" * 43})
    assert wrong.status_code == 403
    cross = await dash.post(
        "/dashboard/runs", data={**form, "csrf": csrf}, headers={"Origin": "http://evil.invalid"}
    )
    assert cross.status_code == 403
    assert_secured(cross)
    opaque = await dash.post("/dashboard/runs", data={**form, "csrf": csrf}, headers={"Origin": "null"})
    assert opaque.status_code == 403, "an opaque origin is not this origin"
    async with local_container.unit_of_work() as uow:
        assert (await uow.runs.list(cursor=None, limit=5)).items == ()
    assert fixture_server.log.paths == ()


async def test_discovery_and_history_switches_are_recorded_with_the_queued_run(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    """Open issue 38, resolved (ADR 0029): the switches are no longer refused; they start a
    run that records them, and the worker runs them later (``test_queued_run.py``)."""
    csrf = await token(dash)
    reviewed = await review(dash, csrf, fixture_server.origin, discover_hosts="on", include_www_variant="on")
    assert "Options that cannot run" not in reviewed.text
    assert not re.search(r'id="start-run"\s+disabled', reviewed.text)
    form = {
        "csrf": hidden(reviewed.text, "csrf"),
        "rows_json": hidden(reviewed.text, "rows_json"),
        "source": hidden(reviewed.text, "source"),
        "parser_profile": "rfc9309",
        "probe_paths": "/",
        "adapters": "http",
        "discover_hosts": hidden(reviewed.text, "discover_hosts"),
        "include_www_variant": hidden(reviewed.text, "include_www_variant"),
    }
    started = await dash.post("/dashboard/runs", data=form)
    assert started.status_code == 303, started.text[:300]
    async with local_container.unit_of_work() as uow:
        (run,) = (await uow.runs.list(cursor=None, limit=5)).items
    recorded = json.loads(run.options)["discovery"]
    assert recorded["enabled"] is True
    assert recorded["www_variant"] is True
    assert recorded["scheme_variant"] is False
    assert json.loads(run.options)["history"]["enabled"] is False
    assert fixture_server.log.paths == (), "nothing is requested until the worker runs"


async def test_an_upload_is_reviewed_and_never_starts_a_run(
    dash: httpx.AsyncClient, local_container: Container
) -> None:
    csrf = await token(dash)
    reviewed = await dash.post(
        "/dashboard/new/review",
        data={"csrf": csrf, "urls": "", "adapters": "http"},
        files={"file": ("sites.csv", b"url\nexample.com\nnot a url\n", "text/csv")},
    )
    assert reviewed.status_code == 200, reviewed.text
    assert "sites.csv" in reviewed.text
    assert "example.com" in reviewed.text
    both = await dash.post(
        "/dashboard/new/review",
        data={"csrf": csrf, "urls": "example.org", "adapters": "http"},
        files={"file": ("sites.csv", b"example.com\n", "text/csv")},
    )
    assert both.status_code == 400
    assert "not both" in both.text
    bad = await dash.post(
        "/dashboard/new/review",
        data={"csrf": csrf, "urls": "", "adapters": "http"},
        files={"file": ("sites.exe", b"MZ", "application/octet-stream")},
    )
    assert bad.status_code == 415
    assert_secured(bad)
    async with local_container.unit_of_work() as uow:
        assert (await uow.runs.list(cursor=None, limit=5)).items == ()


async def test_start_refuses_tampered_or_empty_input(dash: httpx.AsyncClient) -> None:
    csrf = await token(dash)
    tampered = await dash.post("/dashboard/runs", data={"csrf": csrf, "rows_json": '{"a": 1}'})
    assert tampered.status_code == 400
    nothing = await dash.post(
        "/dashboard/runs", data={"csrf": csrf, "rows_json": '[[1, "not a url"]]', "adapters": "http"}
    )
    assert nothing.status_code == 422
    assert "nothing to run" in nothing.text


async def test_result_filters_are_checked_not_dropped(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    csrf = await token(dash)
    started = await start(dash, (await review(dash, csrf, fixture_server.origin)).text)
    await drain(local_container)
    run_url = started.headers["location"]
    needs_bot = await dash.get(f"{run_url}?bot_verdict=fully_blocked")
    assert needs_bot.status_code == 422
    assert "needs the bot" in needs_bot.text
    unknown = await dash.get(f"{run_url}?policy_status=wide_open")
    assert unknown.status_code == 422
    matched = await dash.get(f"{run_url}?policy_status=rules_apply")
    assert matched.status_code == 200
    assert "/dashboard/origins/" in matched.text
    none = await dash.get(f"{run_url}?policy_status=full_disallow")
    assert "No origin matches" in none.text
    by_bot = await dash.get(f"{run_url}?bot=GPTBot&bot_verdict=allowed")
    assert by_bot.status_code == 200


async def test_missing_things_are_pages_not_tracebacks(dash: httpx.AsyncClient) -> None:
    for path, code in (
        ("/dashboard/runs/none", 404),
        ("/dashboard/runs/none/progress", 404),
        ("/dashboard/runs/none/exports", 404),
        ("/dashboard/runs/none/exports/x/download", 404),
        ("/dashboard/origins/none", 404),
        ("/dashboard/origins/none/tab/nope", 404),
        ("/dashboard?cursor=garbage", 400),
    ):
        response = await dash.get(path)
        assert response.status_code == code, path
        assert response.headers["content-type"].startswith("text/html"), path
        assert_secured(response)
    css = await dash.get("/dashboard/static/app.css")
    assert css.status_code == 200
    assert_secured(css)


async def test_login_sets_a_strict_session_cookie_that_is_not_the_key(keyed: httpx.AsyncClient) -> None:
    redirected = await keyed.get("/dashboard", follow_redirects=False)
    assert redirected.status_code == 303
    assert redirected.headers["location"] == "/dashboard/login"
    assert_secured(redirected)

    form = await keyed.get("/dashboard/login")
    assert form.status_code == 200
    csrf = hidden(form.text, "csrf")
    wrong = await keyed.post("/dashboard/login", data={"csrf": csrf, "api_key": "wrong"})
    assert wrong.status_code == 401
    assert "not valid" in wrong.text
    no_token = await keyed.post("/dashboard/login", data={"api_key": KEY})
    assert no_token.status_code == 403

    signed_in = await keyed.post(
        "/dashboard/login", data={"csrf": csrf, "api_key": KEY}, follow_redirects=False
    )
    assert signed_in.status_code == 303
    cookie = signed_in.headers["set-cookie"]
    assert cookie.startswith(f"ri_session={dashboard_session_token(KEY)}")
    assert KEY not in cookie
    lowered = cookie.lower()
    assert "httponly" in lowered
    assert "samesite=strict" in lowered
    assert "path=/dashboard" in lowered

    page = await keyed.get("/dashboard")
    assert page.status_code == 200
    assert KEY not in page.text
    assert "Sign out" in page.text
    api = await keyed.get("/api/v1/runs")
    assert api.status_code == 401, "the dashboard session is not an API credential"

    out = await keyed.post(
        "/dashboard/logout", data={"csrf": hidden(page.text, "csrf")}, follow_redirects=False
    )
    assert out.status_code == 303
    keyed.cookies.delete("ri_session", path="/dashboard")
    after = await keyed.get("/dashboard", follow_redirects=False)
    assert after.status_code == 303


async def test_an_active_run_reloads_without_javascript_and_can_be_cancelled(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    csrf = await token(dash)
    started = await start(dash, (await review(dash, csrf, fixture_server.origin)).text)
    run_url = started.headers["location"]
    page = await dash.get(run_url)
    assert '<meta http-equiv="refresh" content="5">' in page.text, "progress refreshes without JavaScript"
    cancelled = await dash.post(f"{run_url}/cancel", data={"csrf": hidden(page.text, "csrf")})
    assert cancelled.status_code == 303
    again = await dash.post(f"{run_url}/cancel", data={"csrf": hidden(page.text, "csrf")})
    assert again.status_code == 409
    await drain(local_container)
    assert fixture_server.log.paths == (), "a cancelled run requests nothing"


async def test_retrieval_is_automatic_and_the_run_records_the_sequence(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    """ADR 0032: the dashboard offers no method selection. Every run is automatic — the
    configured ladder in its fixed order. http answers the fixture, so only http is attempted,
    and the run records the whole automatic sequence it may use."""
    sequence = [a.value for a in local_container.configured_adapters()]
    new_page = await dash.get("/dashboard/new")
    assert 'id="automatic-retrieval"' in new_page.text
    assert 'name="adapters"' not in new_page.text, "no method checkboxes"
    assert 'name="adapter_order"' not in new_page.text, "no order field"

    csrf = hidden(new_page.text, "csrf")
    reviewed = await review(dash, csrf, fixture_server.origin)
    assert reviewed.status_code == 200, reviewed.text[:400]
    assert "Retrieval is automatic" in reviewed.text
    assert 'name="adapters"' not in reviewed.text, "no manual list carried forward"
    assert "Options that cannot run" not in reviewed.text
    started = await start(dash, reviewed.text)
    assert started.status_code == 303, started.text[:400]
    await drain(local_container)
    run_page = await dash.get(started.headers["location"])
    assert f'id="run-methods">{" → ".join(sequence)}<' in run_page.text
    async with local_container.unit_of_work() as uow:
        run = (await uow.runs.list(cursor=None, limit=1)).items[0]
        origin = (await uow.origins.list_for_run(run.run_id, cursor=None, limit=1)).items[0]
        attempts = await uow.attempts.list_for_origin(origin.origin_id)
    assert [str(a.execution.adapter) for a in attempts] == ["http"], "stopped at the first success"
    assert list(fixture_server.log.paths) == ["/robots.txt"]


async def test_a_stale_manual_adapter_field_is_ignored_not_honoured(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    """A tampered or stale form that still submits adapters/adapter_order must not control
    execution (ADR 0032, PART 5): the run is automatic and starts with http regardless."""
    csrf = await token(dash)
    reviewed = await dash.post(
        "/dashboard/new/review",
        data={
            "csrf": csrf,
            "urls": fixture_server.origin,
            "parser_profile": "rfc9309",
            "adapters": ["camoufox"],
            "adapter_order": "camoufox, playwright",
        },
        files={"file": ("", b"", "application/octet-stream")},
    )
    assert reviewed.status_code == 200, reviewed.text[:400]
    started = await start(dash, reviewed.text)
    assert started.status_code == 303
    await drain(local_container)
    async with local_container.unit_of_work() as uow:
        run = (await uow.runs.list(cursor=None, limit=1)).items[0]
        origin = (await uow.origins.list_for_run(run.run_id, cursor=None, limit=1)).items[0]
        attempts = await uow.attempts.list_for_origin(origin.origin_id)
    assert [str(a.execution.adapter) for a in attempts] == ["http"]
    assert list(fixture_server.log.paths) == ["/robots.txt"]


async def test_pages_declare_an_inline_icon_so_no_favicon_is_requested(dash: httpx.AsyncClient) -> None:
    page = await dash.get("/dashboard")
    assert '<link rel="icon" href="data:,">' in page.text
    assert "img-src 'self' data:" in page.headers["content-security-policy"]


async def test_change_the_input_returns_every_row_and_option_to_the_form(
    dash: httpx.AsyncClient, fixture_server: FixtureServer
) -> None:
    """Review defect (2026-12-10): "Change the input" emptied the form. Now the reviewed rows,
    rejected ones included, and the options come back to be corrected. Nothing is requested."""
    csrf = await token(dash)
    urls = f"{fixture_server.origin}\nnot a url at all"
    reviewed = await review(dash, csrf, urls, probe_paths="/admin\n/private", discover_hosts="on")
    assert 'formaction="/dashboard/new/edit"' in reviewed.text
    form = {
        "csrf": hidden(reviewed.text, "csrf"),
        "rows_json": hidden(reviewed.text, "rows_json"),
        "source": hidden(reviewed.text, "source"),
        "parser_profile": hidden(reviewed.text, "parser_profile"),
        "probe_paths": hidden(reviewed.text, "probe_paths"),
        "discover_hosts": "on",
        "adapters": "http",
    }
    edited = await dash.post("/dashboard/new/edit", data=form)
    assert edited.status_code == 200
    textarea = re.search(r'<textarea id="urls"[^>]*>([^<]*)</textarea>', edited.text)
    assert textarea is not None
    assert html.unescape(textarea.group(1)).splitlines() == [fixture_server.origin, "not a url at all"]
    assert re.search(r'name="discover_hosts" checked', edited.text)
    assert ">/admin\n/private</textarea>" in edited.text
    tampered = await dash.post("/dashboard/new/edit", data={**form, "rows_json": "{}"})
    assert tampered.status_code == 400
    refused = await dash.post("/dashboard/new/edit", data={**form, "csrf": "wrong"})
    assert refused.status_code == 403
    assert fixture_server.log.paths == ()


async def test_an_origin_whose_every_method_was_skipped_is_listed_with_the_reason(
    dash: httpx.AsyncClient, local_container: Container
) -> None:
    """When every method is skipped for an origin (here Camoufox alone for a non-loopback host
    with no allow-list, through the legacy programmatic override — the dashboard itself is
    automatic now), the run page lists the origin with the reason instead of leaving only a
    failed count. Found by the live dashboard run of 2026-12-10; the render is what this checks."""
    run_id, _ = await local_container.start_run()(
        RunRequest(
            rows=((1, "https://shop.example"),),
            source="dashboard",
            adapters=(AdapterName.CAMOUFOX,),
        )
    )
    await drain(local_container)

    page = await dash.get(f"/dashboard/runs/{run_id}")
    assert page.status_code == 200
    assert 'id="failed-jobs"' in page.text
    section = page.text.split('id="failed-jobs"', 1)[1].split("</section>", 1)[0]
    assert "https://shop.example" in section
    assert "no usable retrieval method" in section
    assert "camoufox:" in section
    assert "<td>1</td>" in section, "tried once: a skip cannot change on a retry"
