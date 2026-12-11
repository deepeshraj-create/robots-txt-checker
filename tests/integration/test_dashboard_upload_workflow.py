"""The dashboard's file-upload journey, end to end, against loopback fixtures only.

Upload → validation → review → explicit start → queued processing → run status → origin tabs
(retrieval attempts, parsed groups and rules, sitemaps listed but never fetched, warnings) →
export download. Then every way an upload can be wrong: type, MIME, size, emptiness, encoding,
syntax, file name (Unicode, traversal, control characters), a cut-off multipart body and an
origin that cannot be reached.

An upload is read in memory and never written to disk: only its rows and a cleaned source name
are kept, with the run. So a file name cannot place a file anywhere.
"""

from __future__ import annotations

import io
import re
import socket
from pathlib import Path

import httpx
import pytest

from robots_intel.interfaces.composition import Container
from tests.fixtures.server import FixtureServer
from tests.integration.test_dashboard import (
    assert_secured,
    check_a_csv_export,
    check_every_tab,
    dash,
    drain,
    hidden,
    start,
    token,
)

__all__ = ["dash"]  # the fixture, imported so pytest finds it here

pytestmark = pytest.mark.anyio


async def upload(
    client: httpx.AsyncClient, name: str, data: bytes, content_type: str = "application/octet-stream"
) -> httpx.Response:
    csrf = await token(client)
    return await client.post(
        "/dashboard/new/review",
        data={"csrf": csrf, "urls": "", "parser_profile": "rfc9309"},
        files={"file": (name, data, content_type)},
    )


async def run_count(container: Container) -> int:
    async with container.unit_of_work() as uow:
        return len((await uow.runs.list(cursor=None, limit=50)).items)


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def listing(directory: Path) -> list[str]:
    """Everything under the test's scratch directory (where the run's database lives)."""
    return sorted(str(path.relative_to(directory)) for path in directory.rglob("*"))


def closed_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


async def test_the_upload_journey_from_file_to_export(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    new = await dash.get("/dashboard/new")
    assert new.status_code == 200
    assert 'type="file"' in new.text
    assert 'enctype="multipart/form-data"' in new.text

    csv = f"url\n{fixture_server.origin}\nnot a url\n{fixture_server.origin}/\n".encode()
    reviewed = await upload(dash, "sites.csv", csv, "text/csv")
    assert reviewed.status_code == 200, reviewed.text
    assert_secured(reviewed)
    assert hidden(reviewed.text, "source") == "sites.csv"
    assert "not a url" in reviewed.text, "a rejected row is shown with its reason"
    assert fixture_server.log.paths == (), "an upload sends nothing"
    assert await run_count(local_container) == 0, "an upload never starts a run"

    started = await start(dash, reviewed.text)
    assert started.status_code == 303, started.text
    run_url = started.headers["location"]
    queued = await dash.get(run_url)
    assert queued.status_code == 200
    await drain(local_container)
    assert set(fixture_server.log.paths) == {"/robots.txt"}, "only robots.txt was requested"

    run_page = await dash.get(run_url)
    assert "completed" in run_page.text
    assert "sites.csv" in run_page.text
    assert "not a url" in run_page.text
    origin_link = re.search(r'href="(/dashboard/origins/[^"]+)"', run_page.text)
    assert origin_link is not None
    origin_url = origin_link.group(1)
    await check_every_tab(dash, origin_url)

    retrieval = await dash.get(f"{origin_url}?tab=retrieval")
    assert "First configured method" in retrieval.text
    assert "success" in retrieval.text
    groups = await dash.get(f"{origin_url}?tab=groups")
    assert "User-agent" in groups.text or "user-agent" in groups.text.lower()
    sitemaps = await dash.get(f"{origin_url}?tab=sitemaps")
    assert "never fetched" in sitemaps.text
    await check_a_csv_export(dash, run_url)
    assert set(fixture_server.log.paths) == {"/robots.txt"}, "nothing else was ever requested"


def _xlsx(values: list[str]) -> bytes:
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["url"])
    for value in values:
        sheet.append([value])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize(
    ("name", "content_type", "build"),
    [
        ("list.txt", "text/plain", lambda o: f"# comment\n{o}\n".encode()),
        ("list.csv", "text/csv", lambda o: f"origin\n{o}\n".encode()),
        ("list.json", "application/json", lambda o: f'["{o}"]'.encode()),
        ("list.yaml", "application/yaml", lambda o: f"- {o}\n".encode()),
        ("list.yml", "application/octet-stream", lambda o: f"- {o}\n".encode()),
        ("list.xlsx", XLSX_MIME, lambda o: _xlsx([o])),
    ],
)
async def test_every_supported_format_is_reviewed(
    dash: httpx.AsyncClient, name: str, content_type: str, build: object
) -> None:
    origin = "https://example.com"
    reviewed = await upload(dash, name, build(origin), content_type)  # type: ignore[operator]
    assert reviewed.status_code == 200, reviewed.text[:400]
    assert "example.com" in reviewed.text
    assert hidden(reviewed.text, "source") == name


@pytest.mark.parametrize(
    "case",
    [
        ("sites.exe", b"MZ\x90\x00", "application/octet-stream", 415, "Unsupported file type"),
        ("sites.html", b"<html></html>", "text/html", 415, "Unsupported file type"),
        ("sites", b"example.com\n", "text/plain", 415, "Unsupported file type"),
        ("sites.csv", b"example.com\n", "application/x-msdownload", 415, "does not match"),
        ("book.xlsm", b"PK\x03\x04", "application/octet-stream", 413, "Macro-enabled"),
        ("empty.txt", b"", "text/plain", 400, "empty"),
        ("latin1.txt", "caf\xe9.example\n".encode("latin-1"), "text/plain", 400, "not UTF-8"),
        ("broken.json", b'["https://example.com",', "application/json", 400, ""),
        ("shape.json", b'{"a": {"b": 1}}', "application/json", 400, ""),
        ("broken.xlsx", b"PK\x03\x04 not a workbook", "application/octet-stream", 400, ""),
    ],
)
async def test_a_bad_upload_is_refused_with_a_reason_and_starts_nothing(
    dash: httpx.AsyncClient, local_container: Container, case: tuple[str, bytes, str, int, str]
) -> None:
    name, data, content_type, status, message = case
    refused = await upload(dash, name, data, content_type)
    assert refused.status_code == status, (name, refused.status_code, refused.text[:300])
    assert_secured(refused)
    assert message in refused.text
    assert "Traceback" not in refused.text
    assert await run_count(local_container) == 0


async def test_an_oversized_upload_is_refused(dash: httpx.AsyncClient, local_container: Container) -> None:
    limit = local_container.settings.analysis.max_upload_bytes
    big = b"https://example.com/\n" * (limit // 20 + 10)
    assert len(big) > limit
    refused = await upload(dash, "big.txt", big, "text/plain")
    assert refused.status_code == 413, refused.text[:300]
    assert await run_count(local_container) == 0


@pytest.mark.parametrize(
    ("submitted", "kept"),
    [
        ("../../etc/passwd.csv", "passwd.csv"),
        ("..\\..\\Windows\\system32\\sites.csv", "sites.csv"),
        ("C:\\Users\\someone\\Desktop\\sites.csv", "sites.csv"),
        ("/srv/uploads/../sites.csv", "sites.csv"),
        ("sités-日本語.csv", "sités-日本語.csv"),
    ],
)
async def test_a_file_name_is_reduced_to_a_plain_name_and_nothing_is_written(
    dash: httpx.AsyncClient, tmp_path: Path, submitted: str, kept: str
) -> None:
    before = listing(tmp_path)
    reviewed = await upload(dash, submitted, b"url\nhttps://example.com\n", "text/csv")
    assert reviewed.status_code == 200, reviewed.text[:300]
    assert hidden(reviewed.text, "source") == kept
    assert listing(tmp_path) == before, "an upload is never written to disk"


async def test_the_same_file_name_twice_gives_two_separate_runs(
    dash: httpx.AsyncClient, local_container: Container, fixture_server: FixtureServer
) -> None:
    run_urls = []
    for _ in range(2):
        reviewed = await upload(dash, "sites.txt", f"{fixture_server.origin}\n".encode(), "text/plain")
        started = await start(dash, reviewed.text)
        assert started.status_code == 303
        run_urls.append(started.headers["location"])
    await drain(local_container)
    assert run_urls[0] != run_urls[1]
    for url in run_urls:
        page = await dash.get(url)
        assert "completed" in page.text
        assert "sites.txt" in page.text


def multipart(boundary: str, csrf: str, filename: bytes, data: bytes, *, close: bool = True) -> bytes:
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="csrf"\r\n\r\n{csrf}\r\n'.encode()
        + f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="'.encode()
        + filename
        + b'"\r\nContent-Type: text/csv\r\n\r\n'
        + data
    )
    return body + f"\r\n--{boundary}--\r\n".encode() if close else body


async def test_control_characters_in_a_raw_file_name_are_dropped(dash: httpx.AsyncClient) -> None:
    # httpx percent-encodes these, so the multipart body is written by hand.
    boundary = "----robots-intel-test"
    body = multipart(boundary, await token(dash), b"tab\tand\x00null\x1b.csv", b"url\nhttps://example.com\n")
    reviewed = await dash.post(
        "/dashboard/new/review",
        content=body,
        headers={"content-type": f"multipart/form-data; boundary={boundary}"},
    )
    assert reviewed.status_code == 200, reviewed.text[:300]
    assert hidden(reviewed.text, "source") == "tabandnull.csv"


async def test_a_cut_off_multipart_body_is_a_client_error_not_a_crash(
    dash: httpx.AsyncClient, local_container: Container
) -> None:
    csrf = await token(dash)
    boundary = "----robots-intel-test"
    body = multipart(boundary, csrf, b"sites.csv", b"url\nhttps://exam", close=False)
    cut = await dash.post(
        "/dashboard/new/review",
        content=body,
        headers={"content-type": f"multipart/form-data; boundary={boundary}"},
    )
    assert cut.status_code == 400, (cut.status_code, cut.text[:300])
    assert "Upload incomplete" in cut.text
    assert "https://exam" not in cut.text, "the partial file was not reviewed"
    assert "Traceback" not in cut.text
    assert await run_count(local_container) == 0


async def test_an_unreachable_origin_is_a_recorded_failure_with_its_attempts(
    dash: httpx.AsyncClient, local_container: Container
) -> None:
    origin = f"http://127.0.0.1:{closed_port()}"
    reviewed = await upload(dash, "down.txt", f"{origin}\n".encode(), "text/plain")
    started = await start(dash, reviewed.text)
    assert started.status_code == 303
    await drain(local_container)
    run_page = await dash.get(started.headers["location"])
    assert run_page.status_code == 200
    origin_link = re.search(r'href="(/dashboard/origins/[^"]+)"', run_page.text)
    assert origin_link is not None
    retrieval = await dash.get(f"{origin_link.group(1)}?tab=retrieval")
    assert retrieval.status_code == 200
    assert "connection_failure" in retrieval.text or "connection failure" in retrieval.text.lower()
    assert "Traceback" not in retrieval.text
