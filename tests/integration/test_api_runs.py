"""Stage 9b: the authenticated API, end to end against the local fixture server.

Each test checks three things where they apply: the HTTP answer (status,
problem+json, request id), what was stored, and what the fixture server was
asked for. Only ``POST /runs`` may lead to a request, and only for
``/robots.txt``; validating, uploading, reading and reanalysing send nothing.
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from robots_intel.application.ports.jobs import JobState
from robots_intel.application.use_cases.check_egress import CheckEgress
from robots_intel.domain.status import RunState
from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer
from tests.integration.test_queued_run import _the_job
from tests.unit.test_egress import DOWN, FakeInterfaces, FakeIp

pytestmark = pytest.mark.anyio

PROBLEM = "application/problem+json"


@pytest.fixture
async def api(local_container: Container) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(container=local_container)
    app.state.container = local_container  # ASGITransport runs no lifespan, so no worker either
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


def requested(server: FixtureServer) -> tuple[str, ...]:
    """What the fixture server was asked for so far (a call, so each check reads it afresh)."""
    return tuple(server.log.paths)


async def drain(container: Container) -> int:
    worker = container.job_worker(owner="test-worker")
    processed = 0
    while await worker.run_once():
        processed += 1
    return processed


def assert_problem(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith(PROBLEM)
    body: dict[str, Any] = response.json()
    assert body["status"] == status
    assert body["code"] == code
    assert body["request_id"] == response.headers["x-request-id"]
    return body


async def start_run(api: httpx.AsyncClient, *urls: str, note: str | None = None) -> dict[str, Any]:
    response = await api.post("/api/v1/runs", json={"urls": list(urls), "note": note})
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


# --------------------------------------------------------------------------- #
# The whole lifecycle
# --------------------------------------------------------------------------- #


async def check_raw_and_reanalyse(
    api: httpx.AsyncClient, origin_id: str, sha256: str, groups: list[Any]
) -> None:
    raw = await api.get(f"/api/v1/origins/{origin_id}/raw")
    assert raw.status_code == 200
    assert raw.headers["content-type"] == "text/plain; charset=utf-8"
    assert raw.headers["x-content-type-options"] == "nosniff"
    assert raw.headers["content-disposition"].startswith("attachment")
    assert raw.headers["x-content-sha256"] == sha256
    assert b"User-agent" in raw.content or b"user-agent" in raw.content.lower()

    reanalysed = await api.post(f"/api/v1/origins/{origin_id}/reanalyse")
    assert reanalysed.status_code == 200
    assert reanalysed.json()["groups"] == groups


async def test_a_run_through_the_api_reads_back_on_every_route(
    api: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    validated = await api.post("/api/v1/inputs/validate", json={"urls": [fixture_server.origin, "not a url"]})
    assert validated.status_code == 200
    assert len(validated.json()["accepted_origins"]) == 1
    assert validated.json()["rejected"][0]["row"] == 2
    assert requested(fixture_server) == (), "validating must not request anything"

    run = await start_run(api, fixture_server.origin, "not a url", note="first run")
    assert run["state"] == "pending"
    assert run["origin_count"] == 1
    assert run["note"] == "first run"
    assert [r["original"] for r in run["rejected"]] == ["not a url"]
    assert requested(fixture_server) == (), "creating a run only enqueues; the worker fetches"

    assert await drain(local_container) == 1
    assert requested(fixture_server) == ("/robots.txt",)
    assert fixture_server.log.bait_hits() == ()

    run_id = run["run_id"]
    got = (await api.get(f"/api/v1/runs/{run_id}")).json()
    assert got["state"] == str(RunState.COMPLETED)
    assert (got["completed_count"], got["failed_count"]) == (1, 0)
    assert got["rejected"][0]["code"]

    listed = (await api.get("/api/v1/runs")).json()
    assert [r["run_id"] for r in listed["items"]] == [run_id]

    origins = (await api.get(f"/api/v1/runs/{run_id}/origins")).json()["items"]
    assert len(origins) == 1
    origin_id = origins[0]["origin_id"]
    assert origins[0]["retrieval_status"] == "success"
    assert origins[0]["policy_status"] == "rules_apply"

    filtered = await api.get(f"/api/v1/runs/{run_id}/origins", params={"policy_status": "full_allow"})
    assert filtered.json()["items"] == []

    origin = (await api.get(f"/api/v1/origins/{origin_id}")).json()
    assert origin["content_validity"] == "valid_robots"

    attempts = (await api.get(f"/api/v1/origins/{origin_id}/attempts")).json()
    assert len(attempts) == 1
    assert attempts[0]["requested_url"].endswith("/robots.txt")
    assert attempts[0]["raw_sha256"]

    analysis = (await api.get(f"/api/v1/origins/{origin_id}/analysis")).json()
    assert analysis["policy_status"] == "rules_apply"
    assert analysis["groups"], "the fixture's robots.txt has groups"
    assert all(s["url"] for s in analysis["sitemaps"])
    assert analysis["bots"], "the catalogue's bots are judged"

    google = await api.get(f"/api/v1/origins/{origin_id}/analysis", params={"profile": "google"})
    assert google.status_code == 200
    assert_problem(
        await api.get(f"/api/v1/origins/{origin_id}/analysis", params={"profile": "nonsense"}),
        400,
        "unknown_parser_profile",
    )

    bots = (await api.get(f"/api/v1/origins/{origin_id}/bots")).json()
    assert {b["policy_status"] for b in bots} == {"rules_apply"}
    warnings = await api.get(f"/api/v1/origins/{origin_id}/warnings")
    assert warnings.status_code == 200

    await check_raw_and_reanalyse(api, origin_id, attempts[0]["raw_sha256"], analysis["groups"])

    assert requested(fixture_server) == ("/robots.txt",), "reading and reanalysing send nothing"


async def test_bot_verdict_filter_needs_a_bot(
    api: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    run = await start_run(api, fixture_server.origin)
    await drain(local_container)
    url = f"/api/v1/runs/{run['run_id']}/origins"

    assert_problem(await api.get(url, params={"bot_verdict": "allowed"}), 422, "bot_required")
    assert_problem(await api.get(url, params={"bot_verdict": "maybe", "bot": "x"}), 422, "validation_failed")

    origin_id = (await api.get(url)).json()["items"][0]["origin_id"]
    bots = (await api.get(f"/api/v1/origins/{origin_id}/bots")).json()
    token, verdict = bots[0]["token"], bots[0]["verdict"]
    other = "fully_blocked" if verdict != "fully_blocked" else "allowed"

    matching = (await api.get(url, params={"bot_verdict": verdict, "bot": token})).json()["items"]
    assert [o["origin_id"] for o in matching] == [origin_id]
    assert (await api.get(url, params={"bot_verdict": other, "bot": token})).json()["items"] == []


async def test_unsupported_run_options_are_refused_not_ignored(
    api: httpx.AsyncClient, fixture_server: FixtureServer
) -> None:
    refused: tuple[dict[str, object], ...] = (
        {"adapters": []},
        {"adapters": ["http", "http"]},
    )
    for options in refused:
        response = await api.post("/api/v1/runs", json={"urls": [fixture_server.origin], "options": options})
        body = assert_problem(response, 422, "option_not_supported_on_queued_run")
        assert next(iter(options)) in str(body["detail"])

    assert (await api.get("/api/v1/runs")).json()["items"] == [], "a refused run is not created"
    assert requested(fixture_server) == ()


async def test_cancel_and_resume_follow_the_run_state(
    api: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    run_id = (await start_run(api, fixture_server.origin))["run_id"]

    cancelled = await api.post(f"/api/v1/runs/{run_id}/cancel")
    assert cancelled.json()["state"] == "cancelled"
    assert await drain(local_container) == 0, "a cancelled job is not claimed"
    assert requested(fixture_server) == ()
    assert_problem(await api.post(f"/api/v1/runs/{run_id}/cancel"), 409, "run_state_conflict")

    resumed = await api.post(f"/api/v1/runs/{run_id}/resume")
    assert resumed.json()["state"] == "pending"
    assert await drain(local_container) == 1
    assert requested(fixture_server) == ("/robots.txt",)
    assert (await api.get(f"/api/v1/runs/{run_id}")).json()["state"] == "completed"

    assert_problem(await api.post(f"/api/v1/runs/{run_id}/resume"), 409, "run_state_conflict")


async def test_unknown_resources_and_bad_cursors_are_problems(api: httpx.AsyncClient) -> None:
    assert_problem(await api.get("/api/v1/runs/nope"), 404, "run_not_found")
    assert_problem(await api.post("/api/v1/runs/nope/cancel"), 404, "run_not_found")
    assert_problem(await api.post("/api/v1/runs/nope/resume"), 404, "run_not_found")
    assert_problem(await api.get("/api/v1/runs/nope/origins"), 404, "run_not_found")
    for path in ("", "/attempts", "/analysis", "/bots", "/warnings", "/raw"):
        assert_problem(await api.get(f"/api/v1/origins/nope{path}"), 404, "origin_not_found")
    assert_problem(await api.post("/api/v1/origins/nope/reanalyse"), 404, "origin_not_found")
    assert_problem(await api.get("/api/v1/runs", params={"cursor": "%%%"}), 400, "invalid_cursor")
    assert_problem(await api.get("/api/v1/no-such-route"), 404, "not_found")
    assert_problem(await api.delete("/api/v1/runs"), 405, "method_not_allowed")
    body = assert_problem(await api.post("/api/v1/runs", json={"urls": []}), 422, "validation_failed")
    assert body["errors"], "the failing field is named"


async def test_validation_problems_never_echo_the_rejected_value(api: httpx.AsyncClient) -> None:
    secret = "sk-this-is-a-pasted-secret-0123456789abcdef"  # pragma: allowlist secret
    response = await api.post("/api/v1/runs", json={"urls": "x", "note": {"k": secret}})
    assert response.status_code == 422
    assert secret not in response.text


async def test_exports_of_an_unknown_run_are_a_404(api: httpx.AsyncClient) -> None:
    assert_problem(await api.get("/api/v1/runs/any/exports"), 404, "run_not_found")


async def test_adapters_lists_every_rung_without_a_request(api: httpx.AsyncClient) -> None:
    response = await api.get("/api/v1/adapters")
    assert response.status_code == 200
    by_name = {a["adapter"]: a for a in response.json()}
    assert set(by_name) == {"http", "curl_cffi", "playwright", "camoufox"}
    assert by_name["http"]["usable"] is True
    assert by_name["http"]["healthy"] is None, "health is only checked when asked"


async def test_adapter_health_for_plain_rungs_is_reported_as_not_run(api: httpx.AsyncClient) -> None:
    response = await api.get("/api/v1/adapters", params={"check_health": "true"})
    assert response.status_code == 200
    http = next(a for a in response.json() if a["adapter"] == "http")
    assert http["healthy"] is None
    assert "not run" in http["reason"]


# --------------------------------------------------------------------------- #
# Uploads: parsed and planned, never run
# --------------------------------------------------------------------------- #


def xlsx(rows: list[list[object]]) -> bytes:
    import openpyxl  # noqa: PLC0415

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


async def upload(
    api: httpx.AsyncClient, name: str, data: bytes, mime: str = "application/octet-stream"
) -> httpx.Response:
    return await api.post("/api/v1/inputs/upload", files={"file": (name, data, mime)})


async def test_every_supported_format_is_planned_and_none_starts_a_run(
    api: httpx.AsyncClient, fixture_server: FixtureServer
) -> None:
    origin = fixture_server.origin
    files = {
        "list.txt": f"# comment\n{origin}\n\nexample.invalid nonsense\n".encode(),
        "list.csv": f"name,url\nfixture,{origin}\nbad,\n".encode(),
        "list.json": json.dumps({"urls": [origin, 42]}).encode(),
        "list.yaml": f"urls:\n  - {origin}\n".encode(),
        "list.xlsx": xlsx([["url"], [origin], ['=HYPERLINK("http://x")']]),
    }
    for name, data in files.items():
        response = await upload(api, name, data)
        assert response.status_code == 200, (name, response.text)
        body = response.json()
        assert len(body["accepted_origins"]) == 1, name

    xlsx_body = (await upload(api, "list.xlsx", files["list.xlsx"])).json()
    assert xlsx_body["rejected"][0]["original"].startswith("="), "a formula is text, never evaluated"
    json_body = (await upload(api, "list.json", files["list.json"])).json()
    assert json_body["rejected"][0]["row"] == 2

    assert (await api.get("/api/v1/runs")).json()["items"] == [], "uploading never creates a run"
    assert requested(fixture_server) == (), "uploading never requests anything"


async def test_unsafe_uploads_are_refused(api: httpx.AsyncClient) -> None:
    assert_problem(await upload(api, "list.exe", b"x"), 415, "unsupported_upload_type")
    assert_problem(await upload(api, "list.txt", b"x", "application/pdf"), 415, "unsupported_upload_type")
    assert_problem(await upload(api, "book.xlsm", b"PK"), 413, "unsafe_upload")
    assert_problem(await upload(api, "list.txt", b"\xff\xfe\x00bad"), 400, "unreadable_upload")
    assert_problem(await upload(api, "list.txt", b""), 400, "unreadable_upload")
    assert_problem(await upload(api, "list.json", b"{"), 400, "unreadable_upload")
    assert_problem(await upload(api, "list.yaml", b"!!python/object:os.system x"), 400, "unreadable_upload")
    deep = "[" * 20 + "]" * 20
    assert_problem(await upload(api, "list.json", deep.encode()), 413, "unsafe_upload")
    assert_problem(await upload(api, "list.xlsx", b"not a zip"), 400, "unreadable_upload")

    macro = io.BytesIO()
    with zipfile.ZipFile(macro, "w") as archive:
        archive.writestr("xl/vbaProject.bin", b"\x00" * 10)
    assert_problem(await upload(api, "book.xlsx", macro.getvalue()), 413, "unsafe_upload")

    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", b"\x00" * 5_000_000)
    assert_problem(await upload(api, "bomb.xlsx", bomb.getvalue()), 413, "unsafe_upload")


async def test_too_many_rows_is_refused_not_truncated(
    local_container: Container, api: httpx.AsyncClient
) -> None:
    limit = local_container.settings.analysis.max_input_rows
    data = "\n".join(f"https://h{i}.example" for i in range(limit + 1)).encode()
    body = assert_problem(await upload(api, "many.txt", data), 413, "unsafe_upload")
    assert "refused rather than truncated" in str(body["detail"])


async def test_an_oversized_body_is_refused_before_any_route(
    local_container: Container, api: httpx.AsyncClient
) -> None:
    limit = local_container.settings.analysis.max_upload_bytes
    response = await upload(api, "big.txt", b"a" * (limit + 10))
    assert_problem(response, 413, "payload_too_large")


# --------------------------------------------------------------------------- #
# Egress region (ADR 0030), with fake interfaces and a fake IP provider
# --------------------------------------------------------------------------- #


def require_us(container: Container, interfaces: FakeInterfaces, ip: FakeIp) -> None:
    container._egress = CheckEgress(
        interfaces=interfaces,
        ip_intelligence=ip,
        clock=container.clock,
        required_country="US",
        require_tunnel=True,
        egress_ip="198.51.100.7",
        cache_seconds=0,
    )


async def test_an_unverified_egress_refuses_the_run_and_sends_nothing(
    api: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    require_us(local_container, FakeInterfaces(answer=DOWN), FakeIp())
    response = await api.post("/api/v1/runs", json={"urls": [fixture_server.origin]})
    body = assert_problem(response, 409, "egress_not_verified")
    assert "disconnected" in str(body["detail"])
    assert (await api.get("/api/v1/runs")).json()["items"] == []
    assert requested(fixture_server) == ()


async def test_a_dropped_tunnel_mid_run_defers_the_origin_and_sends_nothing(
    api: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    interfaces = FakeInterfaces()
    require_us(local_container, interfaces, FakeIp())
    started = await start_run(api, fixture_server.origin)
    async with local_container.unit_of_work() as uow:
        run = await uow.runs.get(started["run_id"])
    assert run is not None
    recorded = json.loads(run.options)["egress"]
    assert recorded["status"] == "verified"
    assert recorded["required_country"] == "US"
    assert "198.51.100.7" not in run.options, "the run records the verdict, not the address"

    interfaces.answer = DOWN  # the VPN disconnects before the worker reaches the origin
    await drain(local_container)
    assert requested(fixture_server) == ()
    async with local_container.unit_of_work() as uow:
        assert (await uow.runs.get(started["run_id"])).state is not RunState.COMPLETED  # type: ignore[union-attr]
    job = await _the_job(local_container, started["run_id"])
    assert job.state is JobState.PENDING
    assert job.attempts == 0
    assert "egress disconnected" in (job.last_error or "")
