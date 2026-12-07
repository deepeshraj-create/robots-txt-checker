"""Opt-in pytest plugin: write every fixture server's request log (Stage 10 P2).

The no-crawl suite asserts, test by test, that only ``/robots.txt`` was
requested. §11.3 asks for more: a report "from request logs" proving it. This
plugin collects those logs. It is loaded only by name, so an ordinary run is
unchanged::

    uv run pytest -m nocrawl -p tests.fixtures.request_log --request-log var/requests.jsonl

One JSON line per test: its node id, file, adapter (the ``name`` parameter
when the test is parametrised by adapter), markers, outcome, skip reason and,
for every :class:`FixtureServer` started during it, every request that server
received. ``RequestLog.history`` is used, not ``entries``, so a test that
clears its log cannot hide what came before. ``benchmarks/nocrawl.py`` turns
the lines into the report.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

import pytest

from tests.fixtures import server as fixture_server_module
from tests.fixtures.server import FixtureServer

OPTION = "--request-log"
PLUGIN_NAME = "robots-intel-request-log"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        OPTION,
        dest="request_log",
        default=None,
        help="write every fixture server's request log, one JSON line per test, to this file",
    )


def pytest_configure(config: pytest.Config) -> None:
    path = config.getoption("request_log")
    if path:
        config.pluginmanager.register(RequestLogRecorder(Path(str(path))), PLUGIN_NAME)


@dataclass
class _Started:
    server: FixtureServer
    origin: str


@dataclass
class RequestLogRecorder:
    path: Path
    _file: IO[str] | None = field(default=None, repr=False)
    _servers: list[_Started] = field(default_factory=list, repr=False)
    _reports: list[pytest.TestReport] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("w", encoding="utf-8")
        fixture_server_module.SERVER_STARTED_HOOKS.append(self._started)

    def _started(self, server: FixtureServer) -> None:
        self._servers.append(_Started(server=server, origin=server.origin))

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_protocol(self, item: pytest.Item, nextitem: pytest.Item | None) -> object:
        del nextitem
        self._servers = []
        self._reports = []
        yield
        self._write(item)
        return None

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self._reports.append(report)

    def pytest_unconfigure(self, config: pytest.Config) -> None:
        del config
        if self._started in fixture_server_module.SERVER_STARTED_HOOKS:
            fixture_server_module.SERVER_STARTED_HOOKS.remove(self._started)
        if self._file is not None:
            self._file.close()
            self._file = None

    def _write(self, item: pytest.Item) -> None:
        assert self._file is not None
        line = {
            "nodeid": item.nodeid,
            "file": item.nodeid.split("::", 1)[0],
            "adapter": _adapter(item),
            "markers": sorted({mark.name for mark in item.iter_markers()}),
            "outcome": _outcome(self._reports),
            "skip_reason": _skip_reason(self._reports),
            "servers": [
                {
                    "origin": started.origin,
                    "root_mode": started.server.root_mode,
                    "root_redirect_to": started.server.root_redirect_to,
                    "requests": [
                        {
                            "method": record.method,
                            "path": record.path,
                            "user_agent": record.headers.get("user-agent", ""),
                        }
                        for record in started.server.log.history
                    ],
                }
                for started in self._servers
            ],
        }
        self._file.write(json.dumps(line, sort_keys=True) + "\n")
        self._file.flush()


def _adapter(item: pytest.Item) -> str | None:
    callspec = getattr(item, "callspec", None)
    if callspec is None:
        return None
    value = callspec.params.get("name")
    return None if value is None else str(value)


def _outcome(reports: list[pytest.TestReport]) -> str:
    """``failed`` if any phase failed, else ``skipped`` if any was skipped, else ``passed``."""
    outcomes = {report.outcome for report in reports}
    if "failed" in outcomes:
        return "failed"
    if "skipped" in outcomes:
        return "skipped"
    return "passed" if outcomes else "not run"


def _skip_reason(reports: list[pytest.TestReport]) -> str | None:
    for report in reports:
        if report.outcome == "skipped" and isinstance(report.longrepr, tuple):
            # First line only: a browser launch error goes on to print the
            # local profile path, which names the user's home directory.
            return str(report.longrepr[2]).splitlines()[0] if report.longrepr[2] else ""
    return None
