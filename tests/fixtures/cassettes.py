"""Recorded HTTP answers, replayed through ``httpx`` (the brief's Gate 7: "VCR-style cassettes").

A cassette is a JSON file of ``interactions``: the request (method and URL) and
the response (status, a few headers, the body as text). ``CassetteTransport``
replays them; a request with no recording raises, so a test can never reach the
network by accident or pass on an answer nobody recorded.

Recording is a separate, deliberate act: ``tests/live/test_record_discovery_cassettes.py``,
marked ``live`` and never run by default or in CI, wraps a real transport in
``RecordingTransport`` and writes the file. Only ``content-type`` and
``retry-after`` are kept from the response headers, so no cookie or other
server-set value is stored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx

__all__ = ["CASSETTES", "CassetteTransport", "RecordingTransport", "UnrecordedRequestError"]

CASSETTES = Path(__file__).resolve().parents[1] / "cassettes"
KEPT_HEADERS = ("content-type", "retry-after")


class UnrecordedRequestError(AssertionError):
    """A test asked for something the cassette does not hold."""


def _key(method: str, url: str) -> tuple[str, str, str, tuple[tuple[str, str], ...]]:
    parts = urlsplit(url)
    return method.upper(), parts.netloc.lower(), parts.path, tuple(sorted(parse_qsl(parts.query)))


@dataclass
class CassetteTransport(httpx.AsyncBaseTransport):
    path: Path
    requests: list[str] = field(default_factory=list)
    _answers: dict[Any, dict[str, Any]] = field(default_factory=dict)
    recorded_at: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        document = json.loads(self.path.read_text(encoding="utf-8"))
        self.recorded_at = document["recorded_at"]
        self.note = document.get("note", "")
        for interaction in document["interactions"]:
            request = interaction["request"]
            self._answers[_key(request["method"], request["url"])] = interaction["response"]

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(url)
        answer = self._answers.get(_key(request.method, url))
        if answer is None:
            msg = f"{request.method} {url} is not in {self.path.name}"
            raise UnrecordedRequestError(msg)
        return httpx.Response(
            answer["status"],
            headers=[tuple(pair) for pair in answer["headers"]],
            content=answer["body"].encode("utf-8"),
            request=request,
        )


@dataclass
class RecordingTransport(httpx.AsyncBaseTransport):
    """Passes requests to ``inner`` and keeps what came back. Live use only."""

    inner: httpx.AsyncBaseTransport
    interactions: list[dict[str, Any]] = field(default_factory=list)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self.inner.handle_async_request(request)
        body = await response.aread()
        self.interactions.append(
            {
                "request": {"method": request.method, "url": str(request.url)},
                "response": {
                    "status": response.status_code,
                    "headers": [[k, v] for k, v in response.headers.items() if k.lower() in KEPT_HEADERS],
                    "body": body.decode("utf-8", errors="replace"),
                },
            }
        )
        # The body is already decoded, so the encoding and length headers would lie.
        headers = [
            (k, v)
            for k, v in response.headers.items()
            if k.lower() not in {"content-encoding", "content-length"}
        ]
        return httpx.Response(response.status_code, headers=headers, content=body, request=request)

    async def aclose(self) -> None:
        await self.inner.aclose()

    def save(self, path: Path, *, note: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        document = {
            "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "note": note,
            "interactions": self.interactions,
        }
        path.write_text(
            json.dumps(document, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
