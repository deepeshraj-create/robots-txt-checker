"""Stage 9d: template safety, history diffs and the remaining pages (ADR 0006, ADR 0024).

HTMX itself is tested in ``test_dashboard_htmx.py`` (ADR 0025).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.composition import Container
from robots_intel.interfaces.dashboard import routes
from robots_intel.interfaces.dashboard.views import TABS, line_class
from tests.fixtures.server import FixtureServer
from tests.integration.test_dashboard import drain, hidden, review, start, token
from tests.integration.test_history_run import run_with_history

pytestmark = pytest.mark.anyio

DASHBOARD = Path(routes.__file__).resolve().parent
TEMPLATES = sorted((DASHBOARD / "templates").rglob("*.html"))


@pytest.fixture
async def dash(local_container: Container) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


def test_every_tab_has_a_template_and_the_brief_order() -> None:
    assert len(TABS) == 15
    assert [label for _, label in TABS][:3] == ["Overview", "User-Agent Groups", "Allowed Paths"]
    assert TABS[-1] == ("discovery", "Discovery Evidence")
    for key, _ in TABS:
        assert (DASHBOARD / "templates" / "tabs" / f"{key}.html").is_file(), key


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda p: p.name)
def test_no_template_can_emit_unescaped_or_inline_code(template: Path) -> None:
    """ADR 0006: no ``|safe``, no autoescape switch, nothing a strict CSP would have to allow."""
    text = template.read_text(encoding="utf-8")
    assert "|safe" not in text.replace(" ", "")
    assert "autoescape" not in text
    assert "Markup" not in text
    assert " style=" not in text, "inline styles would need style-src 'unsafe-inline'"
    assert not re.search(r"<script(?![^>]*\ssrc=)", text), "inline script"
    assert not re.search(r"\son[a-z]+\s*=", text), "inline event handler"
    assert "hx-on" not in text
    assert "javascript:" not in text


def test_the_dashboard_code_never_marks_text_safe() -> None:
    for source in DASHBOARD.rglob("*.py"):
        text = source.read_text(encoding="utf-8")
        assert "Markup(" not in text, source
        assert "autoescape=False" not in text, source
    assert routes.templates.autoescape is True


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("unknown", "line-unknown"),
        ("invalid", "line-invalid"),
        ("standard", "line-standard"),
        ("x", "line-unknown"),
    ],
)
def test_line_classes_come_from_a_closed_list(value: str, expected: str) -> None:
    assert line_class(value) == expected


async def test_the_history_tab_diffs_stored_versions_only(local_container: Container) -> None:
    result, _ = await run_with_history(local_container)
    (origin_id,) = result.origin_ids.values()
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as dash:
        tab = await dash.get(f"/dashboard/origins/{origin_id}?tab=history")
        assert tab.status_code == 200
        assert 'id="snapshots"' in tab.text
        versions = re.findall(r'<option value="([0-9a-f]{64})"', tab.text)
        assert len(versions) >= 2
        first, last = versions[0], versions[len(versions) // 2 - 1]
        diffed = await dash.get(
            f"/dashboard/origins/{origin_id}", params={"tab": "history", "from": first, "to": last}
        )
        assert diffed.status_code == 200
        assert 'id="diff"' in diffed.text
        unknown = await dash.get(
            f"/dashboard/origins/{origin_id}", params={"tab": "history", "from": "0" * 64, "to": "1" * 64}
        )
        assert unknown.status_code == 200
        assert "Not a stored version" in unknown.text
        malformed = await dash.get(f"/dashboard/origins/{origin_id}", params={"tab": "history", "from": "x"})
        assert malformed.status_code == 422


async def test_system_health_check_login_and_resume_pages(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    assert (await dash.get("/dashboard/login", follow_redirects=False)).status_code == 303, "no key: no login"
    page = await dash.get("/dashboard/system")
    assert "not checked" in page.text
    refused = await dash.post("/dashboard/system/check", data={})
    assert refused.status_code == 403
    checked = await dash.post("/dashboard/system/check", data={"csrf": hidden(page.text, "csrf")})
    assert checked.status_code == 200
    assert "Checked just now" in checked.text

    csrf = await token(dash)
    started = await start(dash, (await review(dash, csrf, fixture_server.origin)).text)
    run_url = started.headers["location"]
    assert (await dash.post(f"{run_url}/cancel", data={"csrf": csrf})).status_code == 303
    resumed = await dash.post(f"{run_url}/resume", data={"csrf": csrf})
    assert resumed.status_code == 303
    await drain(local_container)
    done = await dash.get(run_url)
    assert "completed" in done.text
    assert (await dash.post("/dashboard/runs/none/resume", data={"csrf": csrf})).status_code == 404
    listed = await dash.get("/dashboard/runs")
    assert run_url.rsplit("/", 1)[-1] in listed.text
