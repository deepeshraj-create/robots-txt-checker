"""Operational visibility of the browser rungs (ADR 0034 follow-up).

The system page tells the operator how the browsers are configured, where opt-in diagnostics go
and what keeping them costs. The public API answers the same adapter questions without handing
out this machine's filesystem layout: launch errors carry Playwright call logs and the MSIX hint,
both of which name absolute paths.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from robots_intel.application.ports.retrieval import AdapterAvailability
from robots_intel.application.use_cases.adapter_status import AdapterStatus
from robots_intel.domain.status import AdapterName
from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.api.presenters import adapter_out, redact_local_paths
from robots_intel.interfaces.composition import Container

pytestmark = pytest.mark.anyio

WINDOWS = (
    r"Error: spawn UNKNOWN - <launching> C:\Users\someone\AppData\Local\camoufox\camoufox.exe -no-remote"
)
POSIX = "Executable doesn't exist at /home/someone/.cache/ms-playwright/chromium-1234/chrome"
HINT = r"found: C:\Users\someone\AppData\Local\Packages\App_x\LocalCache\Local\camoufox\camoufox.exe."


@pytest.mark.parametrize("text", [WINDOWS, POSIX, HINT])
def test_absolute_paths_are_redacted(text: str) -> None:
    redacted = redact_local_paths(text)
    assert "someone" not in redacted
    assert "<local path>" in redacted


def test_text_without_paths_is_unchanged() -> None:
    text = "Error: BrowserType.launch: Timeout 30000ms exceeded; see https://playwright.dev/docs"
    assert redact_local_paths(text) == text


def test_the_api_presenter_redacts_but_the_dashboard_keeps_the_path() -> None:
    status = AdapterStatus(
        availability=AdapterAvailability(
            adapter=AdapterName.CAMOUFOX, installed=True, browser_present=True, reason=None
        ),
        enabled=True,
        healthy=False,
        health_detail=WINDOWS,
        profile="camoufox-stub",
    )
    assert "someone" not in (adapter_out(status, redact_paths=True).reason or "")
    assert "someone" in (adapter_out(status).reason or "")


@pytest.fixture
async def dash(local_container: Container, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    retrieval = local_container.settings.retrieval.model_copy(
        update={
            "browser_headless": False,
            "browser_launch_timeout_seconds": 45.0,
            "browser_launch_retry_seconds": 120.0,
            "browser_diagnostics_dir": str(tmp_path / "diag"),
        }
    )
    local_container.settings = local_container.settings.model_copy(update={"retrieval": retrieval})
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


async def test_the_system_page_explains_the_browser_configuration(
    dash: httpx.AsyncClient, tmp_path: Path
) -> None:
    page = await dash.get("/dashboard/system")
    assert page.status_code == 200
    section = page.text.split('id="browser-config"', 1)[1].split("</section>", 1)[0]
    assert "visible (headed)" in section
    assert "45 s" in section
    assert "120 s" in section
    assert "on" in section
    assert str(tmp_path / "diag") in section
    assert "never deleted" in section
    assert "requests nothing" in section


async def test_diagnostics_off_is_said_plainly(local_container: Container) -> None:
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        page = await c.get("/dashboard/system")
    section = page.text.split('id="browser-config"', 1)[1].split("</section>", 1)[0]
    assert "headless" in section
    assert "off: nothing is written" in section


async def test_the_system_page_states_the_identity_and_that_it_is_not_verified(
    dash: httpx.AsyncClient,
) -> None:
    page = await dash.get("/dashboard/system")
    row = page.text.split('id="identity"', 1)[1].split("</tr>", 1)[0]
    assert "RobotsIntelligenceBot/1.0" in row
    assert "placeholder contact" in row
    assert "Not Cloudflare-verified" in row
