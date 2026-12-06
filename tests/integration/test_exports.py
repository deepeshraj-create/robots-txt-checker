"""Stage 9c: exports in four formats, built from storage, recorded and downloaded.

Each test runs a real queued run against the local fixture server, then
exports it. Three things are checked: the file's content against the stored
analysis (nothing invented), the format's own rules (schema, sheets, frozen
headers, autofilter, no formula cells) and that exporting sent nothing.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import jsonschema_rs
import openpyxl
import pytest

from robots_intel.interfaces.api.app import create_app
from robots_intel.interfaces.composition import Container
from tests.fixtures import server as fixture_module
from tests.fixtures.server import FixtureServer

pytestmark = pytest.mark.anyio

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "docs" / "api" / "report.schema.json").read_text(encoding="utf-8")
)
HOSTILE_ROBOTS = (
    b"User-agent: *\n"
    b"Disallow: /admin\n"
    b"Allow: /admin/public\n"
    b'Disallow: =HYPERLINK("http://evil.invalid","x")\n'
    b"Disallow: @SUM(1+1)\n"
    b"# =cmd|' /C calc'!A0\n"
    b"Sitemap: https://example.test/sitemap.xml\n"
)


@pytest.fixture
async def api(local_container: Container, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    analysis = local_container.settings.analysis.model_copy(update={"export_dir": str(tmp_path / "exports")})
    local_container.settings = local_container.settings.model_copy(update={"analysis": analysis})
    app = create_app(container=local_container)
    app.state.container = local_container
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


async def completed_run(api: httpx.AsyncClient, container: Container, *urls: str) -> str:
    created = await api.post("/api/v1/runs", json={"urls": [*urls, "not a url"]})
    assert created.status_code == 202, created.text
    worker = container.job_worker(owner="test")
    while await worker.run_once():
        pass
    run_id: str = created.json()["run_id"]
    return run_id


async def export(
    api: httpx.AsyncClient, run_id: str, fmt: str, **options: bool
) -> tuple[dict[str, Any], bytes]:
    created = await api.post(f"/api/v1/runs/{run_id}/exports", json={"report_format": fmt, **options})
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    download = await api.get(body["download_url"])
    assert download.status_code == 200, download.text
    assert download.headers["content-disposition"].startswith("attachment")
    assert download.headers["x-content-type-options"] == "nosniff"
    assert body["size_bytes"] == len(download.content)
    return body, download.content


async def test_json_export_matches_the_schema_and_the_stored_run(
    api: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    run_id = await completed_run(api, local_container, fixture_server.origin)
    asked = tuple(fixture_server.log.paths)

    record, content = await export(api, run_id, "json")
    document = json.loads(content)
    jsonschema_rs.validate(SCHEMA, document)

    assert document["run"]["run_id"] == run_id
    assert (document["run"]["origin_count"], document["run"]["completed_count"]) == (1, 1)
    assert document["run"]["readable_count"] == 1
    assert document["inputs"]["rejected"][0]["original"] == "not a url"
    assert document["export"]["export_id"] == record["export_id"]
    origin = document["origins"][0]
    assert origin["policy_status"] == "rules_apply"
    assert [s["fetched"] for s in origin["analysis"]["sitemaps"]] == [False]
    assert origin["diagnosis"] is not None
    assert origin["catalogue_bots"], "the catalogue's bots are in the export"
    assert all(b["verified"] is False for b in origin["catalogue_bots"]), "unverified stays unverified"

    analysis = (await api.get(f"/api/v1/origins/{origin['origin_id']}/analysis")).json()
    exported_rules = [r["pattern"] for g in origin["analysis"]["groups"] for r in g["rules"]]
    assert exported_rules == [r["pattern"] for g in analysis["groups"] for r in g["rules"]]

    listed = (await api.get(f"/api/v1/runs/{run_id}/exports")).json()
    assert [e["export_id"] for e in listed] == [record["export_id"]]
    assert tuple(fixture_server.log.paths) == asked, "exporting sends nothing"


async def test_the_cli_report_also_matches_the_schema(local_container: Container) -> None:
    from robots_intel.infrastructure.reporting.json_report import render_json  # noqa: PLC0415

    found = await local_container.stored_results().run_result("missing")
    assert found is None
    # The CLI's in-memory report for an empty plan is schema-valid too.
    from robots_intel.application.inputs import plan_origins  # noqa: PLC0415
    from robots_intel.application.use_cases.analyse_run import RunResult  # noqa: PLC0415
    from robots_intel.domain.status import RunState  # noqa: PLC0415

    empty = RunResult(run_id="r", state=RunState.COMPLETED, analyses=(), plan=plan_origins(["not a url"]))
    jsonschema_rs.validate(SCHEMA, json.loads(render_json(empty, generated_at="2026-12-07T00:00:00+00:00")))


async def test_csv_export_is_a_zip_of_tables_with_defused_cells(
    api: httpx.AsyncClient,
    local_container: Container,
    fixture_server: FixtureServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(fixture_module.ROBOTS_BODIES, "/robots.txt", HOSTILE_ROBOTS)
    run_id = await completed_run(api, local_container, fixture_server.origin)

    _, content = await export(api, run_id, "csv")
    archive = zipfile.ZipFile(io.BytesIO(content))
    names = set(archive.namelist())
    assert names == {
        "origins.csv",
        "rules.csv",
        "bot_policies.csv",
        "warnings.csv",
        "findings.csv",
        "directives.csv",
        "README.txt",
    }, "history.csv only when asked"

    def table(name: str) -> list[dict[str, str]]:
        return list(csv.DictReader(io.StringIO(archive.read(name).decode("utf-8"))))

    origins = table("origins.csv")
    assert len(origins) == 1
    assert origins[0]["policy_status"] == "rules_apply"
    assert origins[0]["sitemaps_declared_never_fetched"] == "https://example.test/sitemap.xml"
    rules = table("rules.csv")
    assert len(rules) == 4
    patterns = [r["pattern"] for r in rules]
    assert '\'=HYPERLINK("http://evil.invalid","x")' in patterns, "a formula is defused"
    assert "'@SUM(1+1)" in patterns
    assert all(not p.startswith(("=", "+", "@")) for p in patterns)
    comments = [d["comment"] for d in table("directives.csv") if d["comment"]]
    assert all(not c.startswith("=") for c in comments)
    bots = table("bot_policies.csv")
    assert {b["bot_verified"] for b in bots} == {"False"}


async def test_xlsx_export_has_the_brief_sheets_frozen_headers_and_no_formulas(
    api: httpx.AsyncClient,
    local_container: Container,
    fixture_server: FixtureServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(fixture_module.ROBOTS_BODIES, "/robots.txt", HOSTILE_ROBOTS)
    run_id = await completed_run(api, local_container, fixture_server.origin)

    _, content = await export(api, run_id, "xlsx")
    workbook = openpyxl.load_workbook(io.BytesIO(content))
    assert workbook.sheetnames == [
        "Summary",
        "Origins",
        "Bot Matrix",
        "Rules",
        "Warnings",
        "Diagnostics",
        "History",
    ]
    for sheet in workbook.worksheets:
        assert sheet.freeze_panes == "A2", sheet.title
        assert sheet.auto_filter.ref, sheet.title
        for row in sheet.iter_rows():
            for cell in row:
                assert cell.data_type != "f", f"formula cell in {sheet.title}!{cell.coordinate}"
    rules = [row[5].value for row in workbook["Rules"].iter_rows(min_row=2)]
    assert '=HYPERLINK("http://evil.invalid","x")' in rules, "kept exactly, as text"
    matrix = workbook["Bot Matrix"]
    header = [c.value for c in next(matrix.iter_rows(max_row=1))]
    assert header[:2] == ["origin", "policy_status"]
    assert len(header) > 2, "one column per catalogued bot"
    history = [c.value for c in next(workbook["History"].iter_rows(min_row=2, max_row=2))]
    assert history[0] == "History was not requested for this export."


async def test_txt_export_is_a_human_summary(
    api: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    run_id = await completed_run(api, local_container, fixture_server.origin)
    _, content = await export(api, run_id, "txt")
    text = content.decode("utf-8")
    assert fixture_server.origin.rstrip("/") in text or "127.0.0.1" in text
    assert "policy: rules_apply" in text
    assert "never confirmed" in text
    assert "sitemaps declared (never fetched): 1" in text
    assert "rejected" in text


async def test_excluding_diagnostics_is_recorded_not_hidden(
    api: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    run_id = await completed_run(api, local_container, fixture_server.origin)
    _, content = await export(api, run_id, "json", include_diagnostics=False)
    document = json.loads(content)
    assert document["export"]["options"] == {"include_history": False, "include_diagnostics": False}
    assert all(o["diagnosis"] is None for o in document["origins"])
    _, zipped = await export(api, run_id, "csv", include_diagnostics=False)
    archive = zipfile.ZipFile(io.BytesIO(zipped))
    assert "findings.csv" not in archive.namelist()
    origins = list(csv.DictReader(io.StringIO(archive.read("origins.csv").decode("utf-8"))))
    assert origins[0]["provider_indicated"] == ""


async def test_an_unreadable_origin_is_exported_as_unknown_never_allowed(
    api: httpx.AsyncClient, local_container: Container
) -> None:
    with FixtureServer(root_mode="challenge") as challenged:
        run_id = await completed_run(api, local_container, challenged.origin)
    _, content = await export(api, run_id, "json")
    document = json.loads(content)
    jsonschema_rs.validate(SCHEMA, document)
    origin = document["origins"][0]
    assert origin["policy_status"] == "unknown"
    assert origin["analysis"] is None
    assert {b["verdict"] for b in origin["catalogue_bots"]} <= {"unknown"}
    assert document["run"]["failed_count"] == 1


async def test_export_errors_are_problems(
    api: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    missing = await api.post("/api/v1/runs/none/exports", json={"report_format": "json"})
    assert missing.status_code == 404
    assert missing.json()["code"] == "run_not_found"
    assert (await api.get("/api/v1/runs/none/exports")).status_code == 404
    bad = await api.post("/api/v1/runs/none/exports", json={"report_format": "pdf"})
    assert bad.status_code == 422

    run_id = await completed_run(api, local_container, fixture_server.origin)
    record, _ = await export(api, run_id, "txt")
    wrong_run = await api.get(f"/api/v1/runs/other/exports/{record['export_id']}/download")
    assert wrong_run.json()["code"] == "export_not_found"

    stored = await _stored_path(local_container, record["export_id"])
    await asyncio.to_thread(Path(stored).unlink)
    gone = await api.get(record["download_url"])
    assert gone.status_code == 410
    assert gone.json()["code"] == "export_file_missing"


async def _stored_path(container: Container, export_id: str) -> str:
    async with container.unit_of_work() as uow:
        record = await uow.exports.get(export_id)
    assert record is not None
    return record.path
