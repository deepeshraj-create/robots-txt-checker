"""Retrieval status and our crawler's User-Agent match stay independent, end to end (ADR 0035).

Each case is served from its own loopback server with exact bytes and status. A run is started
through the dashboard, drained by the real worker, and the result is read back three ways: the
Results table, the origin page and the API. The crawler identifies as ``MasterAgentCrawler/3.0``.

| Situation | Retrieval | User-Agent match |
|---|---|---|
| 200, our group | retrieved | matched |
| 200, only Googlebot and Bingbot groups | retrieved | no_match |
| 200, a ``*`` group | retrieved | wildcard |
| 200, empty | empty | not_applicable |
| 404 | not_found | not_applicable |
| 403 | access_denied | not_applicable |
| challenge | challenge_detected | not_applicable |
| nothing listening | connection_failure | not_applicable |

Every server's log must show ``/robots.txt`` and nothing else.
"""

from __future__ import annotations

import re
import socket
import threading
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.composition import Container
from tests.integration.test_dashboard import drain, review, start, token

pytestmark = pytest.mark.anyio

OURS = "MasterAgentCrawler/3.0 (+https://example.invalid/master-agent-crawler)"

GOOGLE_AND_BING = (
    b"User-agent: Googlebot\nDisallow: /private/\n\nUser-agent: Bingbot\nDisallow: /admin/\n"
    b"Sitemap: https://example.invalid/sitemap.xml\n"
)


@dataclass
class Served:
    status: int
    body: bytes
    headers: tuple[tuple[str, str], ...] = ()
    paths: list[str] = field(default_factory=list)
    port: int = 0

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"


@dataclass(frozen=True)
class Case:
    name: str
    status: int | None  # None: nothing listens on the port
    body: bytes
    outcome: str
    match: str
    agent_counts: tuple[int, int]  # (allow, disallow) that apply to us
    file_counts: tuple[int, int, int] | None  # (allow, disallow, sitemaps) in the whole file
    headers: tuple[tuple[str, str], ...] = ()


CASES = [
    Case(
        "ours",
        200,
        b"User-agent: Googlebot\nDisallow: /g/\n\n"
        b"User-agent: MasterAgentCrawler\nAllow: /\nDisallow: /tmp/\n",
        "retrieved",
        "matched",
        (1, 1),
        (1, 2, 0),
    ),
    Case("no-match", 200, GOOGLE_AND_BING, "retrieved", "no_match", (0, 0), (0, 2, 1)),
    Case("wildcard", 200, b"User-agent: *\nDisallow: /w/\n", "retrieved", "wildcard", (0, 1), (0, 1, 0)),
    Case("empty", 200, b"", "empty", "not_applicable", (0, 0), (0, 0, 0)),
    Case("not-found", 404, b"no such file", "not_found", "not_applicable", (0, 0), None),
    Case("denied", 403, b"Forbidden", "access_denied", "not_applicable", (0, 0), None),
    Case(
        "challenge",
        403,
        b"<html><title>Just a moment...</title></html>",
        "challenge_detected",
        "not_applicable",
        (0, 0),
        None,
        (("cf-mitigated", "challenge"), ("Server", "cloudflare")),
    ),
    Case("down", None, b"", "connection_failure", "not_applicable", (0, 0), None),
]


@pytest.fixture
def served(request: pytest.FixtureRequest) -> Iterator[Served]:
    case: Case = request.param
    if case.status is None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        yield Served(status=0, body=b"", port=port)
        return
    answer = Served(status=case.status, body=case.body, headers=case.headers)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            answer.paths.append(self.path)
            self.send_response(answer.status)
            content_type = "text/html" if answer.body.startswith(b"<html") else "text/plain"
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(answer.body)))
            for name, value in answer.headers:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(answer.body)

        def log_message(self, *args: object) -> None:
            return

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    answer.port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield answer
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture
async def client(local_container: Container, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    retrieval = local_container.settings.retrieval.model_copy(update={"user_agent": OURS})
    analysis = local_container.settings.analysis.model_copy(update={"export_dir": str(tmp_path / "exports")})
    local_container.settings = local_container.settings.model_copy(
        update={"retrieval": retrieval, "analysis": analysis}
    )
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


@pytest.mark.parametrize("served", CASES, indirect=True, ids=[case.name for case in CASES])
async def test_retrieval_and_user_agent_match_are_reported_separately(
    client: httpx.AsyncClient, local_container: Container, served: Served, request: pytest.FixtureRequest
) -> None:
    case: Case = next(c for c in CASES if request.node.callspec.id.endswith(c.name))
    reviewed = await review(client, await token(client), served.origin)
    started = await start(client, reviewed.text)
    assert started.status_code == 303, started.text
    run_url = started.headers["location"]
    run_id = run_url.rsplit("/", 1)[-1]
    await drain(local_container)

    # API: the origin list carries both axes, side by side.
    listed = (await client.get(f"/api/v1/runs/{run_id}/origins")).json()["items"]
    assert len(listed) == 1
    origin = listed[0]
    assert origin["retrieval_outcome"] == case.outcome, origin
    assert origin["agent"]["match"] == case.match, origin
    assert (origin["agent"]["allow"], origin["agent"]["disallow"]) == case.agent_counts
    file_counts = (
        origin["agent"]["file_allow"],
        origin["agent"]["file_disallow"],
        origin["agent"]["file_sitemaps"],
    )
    assert file_counts == (case.file_counts or (None, None, None))

    # API: the analysis explains the match and lists only the rules that apply to us.
    analysis = (await client.get(f"/api/v1/origins/{origin['origin_id']}/analysis")).json()
    own = analysis["own_agent"]
    assert own["user_agent"] == OURS
    assert own["token"] == "masteragentcrawler"
    assert own["match"] == case.match
    assert len(own["rules"]) == sum(case.agent_counts)
    if case.match == "no_match":
        assert "not a refusal" in own["explanation"]
        assert len(analysis["directives"]) >= 4, "the whole file stays available"

    # Results table and origin page.
    results = await client.get(f"/dashboard/results?run={run_id}")
    labels = {
        "matched": "Matched",
        "wildcard": "Matched (*)",
        "no_match": "No match",
        "not_applicable": "N/A",
    }
    row = re.search(r"<tbody>(.*?)</tbody>", results.text, re.S)
    assert row is not None
    assert f">{case.outcome}</span>" in row.group(1)
    assert f'class="chip ua-{case.match}">{labels[case.match]}</span>' in row.group(1)
    assert ">View</a>" in row.group(1)
    page = await client.get(f"/dashboard/origins/{origin['origin_id']}?tab=overview")
    assert 'id="own-agent"' in page.text
    assert OURS in page.text

    # Scope: nothing but /robots.txt was ever requested.
    assert set(served.paths) <= {"/robots.txt"}, served.paths
    if case.status is not None:
        assert served.paths, "the robots.txt was requested"


async def test_the_no_match_example_shows_retrieved_200_and_no_match_in_one_row(
    client: httpx.AsyncClient, local_container: Container
) -> None:
    """The exact example from the requirement: Googlebot and Bingbot groups, our crawler not named."""
    answer = Served(status=200, body=GOOGLE_AND_BING)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            answer.paths.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(answer.body)))
            self.end_headers()
            self.wfile.write(answer.body)

        def log_message(self, *args: object) -> None:
            return

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    answer.port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        reviewed = await review(client, await token(client), answer.origin)
        started = await start(client, reviewed.text)
        await drain(local_container)
        run_id = started.headers["location"].rsplit("/", 1)[-1]
        results = await client.get(f"/dashboard/results?run={run_id}")
    finally:
        httpd.shutdown()
        httpd.server_close()
    row = re.search(r"<tbody>\s*<tr>(.*?)</tr>", results.text, re.S)
    assert row is not None
    cells = [
        re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row.group(1), re.S)
    ]
    # Domain, Retrieval, HTTP, User-Agent match, Allow, Disallow, Sitemaps, ...
    assert cells[1] == "retrieved"
    assert cells[2] == "200"
    assert cells[3] == "No match"
    assert cells[4] == "0 / 0"
    assert cells[5] == "0 / 2"
    assert cells[6] == "1"
    assert cells[-1] == "View"
    assert "access_denied" not in row.group(1)
    assert "blocked" not in cells[1].lower()
    assert answer.paths == ["/robots.txt"]
