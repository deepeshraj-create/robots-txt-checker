"""Closing a browser engine whose Playwright driver is already gone.

Found 2026-12-10 when the review dashboard was stopped with Ctrl-C: the driver
process received the Ctrl-C too, ``Browser.close`` raised ``Connection closed
while reading from the driver``, and uvicorn reported "Application shutdown
failed", skipping every later adapter and the database.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from robots_intel.infrastructure.retrieval.browser import ChromiumEngine, close_browser
from robots_intel.infrastructure.retrieval.camoufox import CamoufoxEngine


@dataclass
class _Gone:
    """A browser or driver whose close/stop fails as a dead driver does."""

    calls: list[str] = field(default_factory=list)

    async def close(self) -> None:
        self.calls.append("close")
        msg = "Connection closed while reading from the driver"
        raise Exception(msg)  # noqa: TRY002 - Playwright raises a bare Exception here

    async def stop(self) -> None:
        self.calls.append("stop")
        msg = "driver already exited"
        raise OSError(msg)


@dataclass
class _Fine:
    calls: list[str] = field(default_factory=list)

    async def close(self) -> None:
        self.calls.append("close")

    async def stop(self) -> None:
        self.calls.append("stop")


async def test_a_dead_driver_is_reported_and_both_steps_still_run() -> None:
    browser, driver = _Gone(), _Gone()
    problems = await close_browser(browser, driver)  # type: ignore[arg-type]
    assert browser.calls == ["close"]
    assert driver.calls == ["stop"], "the driver is stopped even though the browser close failed"
    assert problems == [
        "browser.close: Exception: Connection closed while reading from the driver",
        "driver.stop: OSError: driver already exited",
    ]


async def test_a_clean_close_reports_nothing() -> None:
    browser, driver = _Fine(), _Fine()
    assert await close_browser(browser, driver) == []  # type: ignore[arg-type]
    assert (browser.calls, driver.calls) == (["close"], ["stop"])


async def test_nothing_to_close_is_not_an_error() -> None:
    assert await close_browser(None, None) == []


@pytest.mark.parametrize("engine_type", [ChromiumEngine, CamoufoxEngine])
async def test_an_engine_closes_without_raising_and_forgets_its_browser(
    engine_type: type[ChromiumEngine] | type[CamoufoxEngine],
) -> None:
    engine = engine_type()
    browser, driver = _Gone(), _Gone()
    engine._browser = browser  # type: ignore[assignment]
    engine._driver = driver  # type: ignore[assignment]
    await engine.aclose()
    assert engine._browser is None
    assert engine._driver is None
    assert (browser.calls, driver.calls) == (["close"], ["stop"])
