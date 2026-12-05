"""The FastAPI application: the /api/v1 contract.

Stage 3 commits the contract, not the behaviour: every route is declared with
its real request and response models so ``docs/api/openapi.json`` is a usable
specification and the contract tests can be written against it, and a handler
returns 501 until its stage implements it.

Stage 4 implements the three operational routes — ``/healthz``, ``/readyz`` and
``/metrics`` — and introduces the lifespan that builds the composition root.
``create_app()`` stays constructible without a database so the OpenAPI document
can be exported offline; the container is built on startup, not at import.

Errors are RFC 9457 problem+json throughout. Listings are cursor-paged.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, NoReturn

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, PlainTextResponse

from robots_intel.application.use_cases.history_changes import UnknownVersionError
from robots_intel.config import Settings
from robots_intel.domain.errors import DomainError
from robots_intel.infrastructure.observability.metrics import CONTENT_TYPE_LATEST
from robots_intel.interfaces.api.schemas import (
    AdapterStatusOut,
    AnalysisOut,
    AttemptOut,
    BotPolicyOut,
    CreateRunIn,
    ExportOut,
    ExportRequestIn,
    HistoryDiffOut,
    HistorySnapshotOut,
    InputValidationOut,
    OriginOut,
    OriginPage,
    Problem,
    ReadyzOut,
    RunOut,
    RunPage,
    WarningOut,
)
from robots_intel.interfaces.composition import Container, build_container

__all__ = ["create_app"]

API_PREFIX = "/api/v1"

PROBLEM_RESPONSES: dict[int | str, dict[str, object]] = {
    400: {"model": Problem, "description": "The request or an input was rejected."},
    401: {"model": Problem, "description": "Missing or invalid API key."},
    404: {"model": Problem, "description": "No such resource."},
    409: {"model": Problem, "description": "Conflicts with the resource's current state."},
    422: {"model": Problem, "description": "The request failed schema validation."},
    501: {"model": Problem, "description": "Declared but not yet implemented."},
}


def _not_implemented(stage: str, **inputs: object) -> NoReturn:
    """Refuse a declared-but-unbuilt route.

    ``inputs`` names the arguments the real handler will consume. They are
    accepted and discarded here so the signature is the contract and the
    linter can still flag a parameter the finished handler forgets to use.
    """
    del inputs
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=f"Declared in Stage 3; implemented in {stage}.",
    )


# --------------------------------------------------------------------------- #
# Runs
# --------------------------------------------------------------------------- #

runs = APIRouter(prefix=f"{API_PREFIX}/runs", tags=["runs"], responses=PROBLEM_RESPONSES)


@runs.post("", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED, summary="Start an analysis run")
async def create_run(payload: CreateRunIn) -> RunOut:
    """Normalise the inputs, create the run and enqueue one job per origin.

    Invalid inputs are reported in ``rejected`` and never abort the batch.
    """
    _not_implemented("Stage 9", payload=payload)


@runs.get("", response_model=RunPage, summary="List runs, newest first")
async def list_runs(
    *,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> RunPage:
    _not_implemented("Stage 9", cursor=cursor, limit=limit)


@runs.get("/{run_id}", response_model=RunOut, summary="Get one run")
async def get_run(run_id: str) -> RunOut:
    _not_implemented("Stage 9", run_id=run_id)


@runs.post("/{run_id}/cancel", response_model=RunOut, summary="Cancel a run")
async def cancel_run(run_id: str) -> RunOut:
    """Stop claiming new jobs and let in-flight work drain."""
    _not_implemented("Stage 9", run_id=run_id)


@runs.post("/{run_id}/resume", response_model=RunOut, summary="Resume an interrupted run")
async def resume_run(run_id: str) -> RunOut:
    """Pick up whatever is unfinished. Jobs are idempotent, so nothing is redone."""
    _not_implemented("Stage 9", run_id=run_id)


@runs.get("/{run_id}/origins", response_model=OriginPage, summary="Origins in a run")
async def list_run_origins(
    run_id: str,
    *,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    policy_status: Annotated[str | None, Query()] = None,
    provider: Annotated[str | None, Query()] = None,
    bot_verdict: Annotated[str | None, Query()] = None,
) -> OriginPage:
    _not_implemented(
        "Stage 9",
        run_id=run_id,
        cursor=cursor,
        limit=limit,
        policy_status=policy_status,
        provider=provider,
        bot_verdict=bot_verdict,
    )


# --------------------------------------------------------------------------- #
# Inputs
# --------------------------------------------------------------------------- #

inputs = APIRouter(prefix=f"{API_PREFIX}/inputs", tags=["inputs"], responses=PROBLEM_RESPONSES)


@inputs.post("/validate", response_model=InputValidationOut, summary="Dry-run an input list")
async def validate_inputs(payload: CreateRunIn) -> InputValidationOut:
    """Show what the list would become, without starting a run."""
    _not_implemented("Stage 9", payload=payload)


@inputs.post("/upload", response_model=InputValidationOut, summary="Upload TXT, CSV, XLSX, YAML or JSON")
async def upload_input() -> InputValidationOut:
    """Size, row-count, extension and MIME are all checked; macros are refused."""
    _not_implemented("Stage 9")


# --------------------------------------------------------------------------- #
# Origins and attempts
# --------------------------------------------------------------------------- #

origins = APIRouter(prefix=f"{API_PREFIX}/origins", tags=["origins"], responses=PROBLEM_RESPONSES)


@origins.get("/{origin_id}", response_model=OriginOut, summary="Get one origin")
async def get_origin(origin_id: str) -> OriginOut:
    _not_implemented("Stage 9", origin_id=origin_id)


@origins.get("/{origin_id}/attempts", response_model=list[AttemptOut], summary="Every retrieval attempt")
async def list_attempts(origin_id: str) -> list[AttemptOut]:
    """The full ladder in order, so the escalation path is auditable."""
    _not_implemented("Stage 9", origin_id=origin_id)


@origins.get("/{origin_id}/analysis", response_model=AnalysisOut, summary="Full robots.txt analysis")
async def get_analysis(
    origin_id: str,
    profile: Annotated[str | None, Query(description="Override the parser profile.")] = None,
) -> AnalysisOut:
    _not_implemented("Stage 9", origin_id=origin_id, profile=profile)


@origins.get("/{origin_id}/bots", response_model=list[BotPolicyOut], summary="Per-bot verdicts")
async def get_bot_policies(origin_id: str) -> list[BotPolicyOut]:
    _not_implemented("Stage 9", origin_id=origin_id)


@origins.get("/{origin_id}/warnings", response_model=list[WarningOut], summary="Anomalies found")
async def get_warnings(origin_id: str) -> list[WarningOut]:
    _not_implemented("Stage 9", origin_id=origin_id)


@origins.get(
    "/{origin_id}/raw",
    summary="Download the stored robots.txt exactly as received",
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/plain": {"schema": {"type": "string"}}}}},
)
async def get_raw_document(origin_id: str) -> PlainTextResponse:
    """Served as ``text/plain; charset=utf-8`` with ``nosniff``.

    The bytes are immutable and content-addressed, so the SHA-256 in the
    attempt record identifies exactly what is returned.
    """
    _not_implemented("Stage 9", origin_id=origin_id)


@origins.post("/{origin_id}/reanalyse", response_model=AnalysisOut, summary="Reparse from stored bytes")
async def reanalyse(origin_id: str) -> AnalysisOut:
    """Reparse the stored document with the current parser. No network access."""
    _not_implemented("Stage 9", origin_id=origin_id)


# --------------------------------------------------------------------------- #
# History
# --------------------------------------------------------------------------- #

history = APIRouter(prefix=f"{API_PREFIX}/origins", tags=["history"], responses=PROBLEM_RESPONSES)


def _unknown_origin(origin_id: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No origin {origin_id!r}.")


@history.get("/{origin_id}/history", response_model=list[HistorySnapshotOut], summary="Archived copies")
async def list_snapshots(request: Request, origin_id: str) -> list[HistorySnapshotOut]:
    """The stored archive snapshots, oldest first. Reads storage only; makes no request.

    Opt-in at collection time (``history.enabled``). A historical copy never
    overrides the live result. An origin with no history is an empty list.
    """
    container = _container(request)
    async with container.unit_of_work() as uow:
        if await uow.origins.get(origin_id) is None:
            raise _unknown_origin(origin_id)
        stored = await uow.origins.list_snapshots(origin_id)
    return [
        HistorySnapshotOut(
            archive=s.ref.archive,
            timestamp=s.ref.timestamp,
            original_url=s.ref.original_url,
            archive_url=s.ref.archive_url,
            status=s.ref.status,
            digest=s.ref.digest,
            raw_sha256=s.raw_sha256,
            truncated=s.truncated,
            error=s.error,
        )
        for s in stored
    ]


@history.get("/{origin_id}/history/diff", response_model=HistoryDiffOut, summary="Diff two snapshots")
async def diff_snapshots(
    request: Request,
    origin_id: str,
    from_sha256: Annotated[str, Query()],
    to_sha256: Annotated[str, Query()],
    agent: Annotated[list[str] | None, Query(description="Bot token to compare for; repeatable")] = None,
) -> HistoryDiffOut:
    """Diff two of the origin's versions, each named by the SHA-256 of its bytes.

    Either may be an archived snapshot's ``raw_sha256`` or the live body's. A
    hash that is not one of this origin's versions is a 404. Reads storage only.
    """
    container = _container(request)
    try:
        explain = container.explain_history(agents=tuple(agent or ("*",)))
        diff = await explain.between(origin_id, from_sha256, to_sha256)
    except UnknownVersionError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Not a stored version of origin {origin_id!r}: {error}",
        ) from error
    if diff is None:
        raise _unknown_origin(origin_id)
    return HistoryDiffOut(
        from_timestamp=diff.from_time,
        to_timestamp=diff.to_time,
        readable=diff.readable,
        added_rules=tuple(rule.describe() for rule in diff.added_rules),
        removed_rules=tuple(rule.describe() for rule in diff.removed_rules),
        changed_bots=diff.changed_bots,
        bots=tuple(change.describe() for change in diff.bots),
    )


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #

exports = APIRouter(prefix=f"{API_PREFIX}/runs", tags=["exports"], responses=PROBLEM_RESPONSES)


@exports.post("/{run_id}/exports", response_model=ExportOut, status_code=status.HTTP_202_ACCEPTED)
async def create_export(run_id: str, payload: ExportRequestIn) -> ExportOut:
    """Build a JSON, CSV, XLSX or TXT report. Large reports stream."""
    _not_implemented("Stage 9", run_id=run_id, payload=payload)


@exports.get("/{run_id}/exports", response_model=list[ExportOut], summary="List a run's exports")
async def list_exports(run_id: str) -> list[ExportOut]:
    _not_implemented("Stage 9", run_id=run_id)


# --------------------------------------------------------------------------- #
# Adapters and health
# --------------------------------------------------------------------------- #

system = APIRouter(tags=["system"], responses=PROBLEM_RESPONSES)


@system.get(f"{API_PREFIX}/adapters", response_model=list[AdapterStatusOut], summary="Adapter status")
async def list_adapters(
    check_health: Annotated[bool, Query(description="Run each adapter's local self-test.")] = False,
) -> list[AdapterStatusOut]:
    """Availability always; health only when asked, and only against the local fixture server."""
    _not_implemented("Stage 5b", check_health=check_health)


@system.get("/healthz", summary="Liveness", include_in_schema=True)
async def healthz() -> dict[str, str]:
    """Liveness only: the process is up. No dependency is touched.

    Deliberately separate from ``/readyz``. If liveness touched the database, a
    database blip would make an orchestrator restart every healthy instance,
    which turns a recoverable dependency failure into an outage.
    """
    return {"status": "ok"}


@system.get("/readyz", response_model=ReadyzOut, summary="Readiness")
async def readyz(request: Request, response: Response) -> ReadyzOut:
    """Database reachable, schema at the migration head, job worker present.

    503 when not ready, so a load balancer takes the instance out rather than
    sending it traffic it cannot serve correctly.
    """
    container = _container(request)
    state = await container.readiness()
    if not state.ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadyzOut(
        ready=state.ready,
        database=state.database,
        migrations_at_head=state.schema.at_head,
        job_worker=state.job_worker,
        warnings=state.warnings,
    )


@system.get(
    "/metrics",
    summary="Prometheus metrics",
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/plain": {"schema": {"type": "string"}}}}},
)
async def metrics(request: Request) -> Response:
    """Prometheus text format.

    404 when metrics are switched off, rather than an empty 200 that a scraper
    would record as a healthy target reporting nothing.
    """
    container = _container(request)
    payload = container.metrics.render()
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Metrics are disabled (observability.metrics_enabled is false).",
        )
    return Response(content=payload, media_type=CONTENT_TYPE_LATEST)


# --------------------------------------------------------------------------- #
# Application factory
# --------------------------------------------------------------------------- #


def _container(request: Request) -> Container:
    """The process container, or a 503 if the app was mounted without one.

    Reached through ``app.state`` rather than a module global so two apps in one
    test process do not share a database handle.
    """
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The application is starting: no container is bound yet.",
        )
    if not isinstance(container, Container):  # pragma: no cover - defensive
        msg = f"app.state.container is {type(container)!r}, not a Container"
        raise TypeError(msg)
    return container


def create_app(*, settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    """Build the API.

    Importable and constructible with no database and no network, so
    ``scripts/export_openapi.py`` can render the specification offline. The
    composition root is built by the lifespan on startup, or injected by a test
    with ``container=``; either way nothing is wired at import time.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        built = container or build_container(settings)
        app.state.container = built
        try:
            yield
        finally:
            app.state.container = None
            if container is None:
                # Only dispose what this lifespan created; an injected container
                # belongs to the caller, which may still be using it.
                await built.aclose()

    app = FastAPI(
        lifespan=lifespan,
        title="Robots.txt Intelligence Platform",
        version="0.1.0",
        summary="Retrieves and analyses robots.txt only, and diagnoses why a retrieval failed.",
        description=(
            "This service requests **only** `scheme://host[:port]/robots.txt`, validated redirect "
            "targets of such a URL, and approved archive endpoints. It never requests homepages, "
            "product pages, login pages, sitemap XML or any other site content: `Sitemap:` "
            "declarations are parsed and never fetched. It contains no crawling code.\n\n"
            "It does not circumvent anything. There is no CAPTCHA solving, challenge bypass, proxy "
            "rotation, cookie replay or fingerprint randomisation; one fixed documented client "
            "profile is used with an honest identifying User-Agent, and a challenge or an explicit "
            "refusal ends work on that origin.\n\n"
            "An unreadable robots.txt is reported as `unknown`, never as permission to crawl."
        ),
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
    )

    @app.exception_handler(DomainError)
    async def _domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
        """Map a domain error to problem+json, preserving its stable code."""
        http_status = _STATUS_FOR_CODE.get(exc.code, status.HTTP_400_BAD_REQUEST)
        problem = Problem(
            title=type(exc).__name__,
            status=http_status,
            detail=str(exc),
            code=exc.code,
            instance=str(request.url),
            request_id=request.headers.get("x-request-id"),
        )
        return JSONResponse(
            status_code=http_status,
            content=problem.model_dump(mode="json"),
            media_type="application/problem+json",
        )

    for router in (runs, inputs, origins, history, exports, system):
        app.include_router(router)

    return app


_STATUS_FOR_CODE: dict[str, int] = {
    "input_rejected": status.HTTP_400_BAD_REQUEST,
    "url_normalization_failed": status.HTTP_400_BAD_REQUEST,
    "unsafe_upload": status.HTTP_413_CONTENT_TOO_LARGE,
    "out_of_scope_url": status.HTTP_403_FORBIDDEN,
    "ssrf_blocked": status.HTTP_403_FORBIDDEN,
    "too_many_redirects": status.HTTP_502_BAD_GATEWAY,
    "policy_violation": status.HTTP_403_FORBIDDEN,
    "retrieval_policy_error": status.HTTP_500_INTERNAL_SERVER_ERROR,
    "configuration_error": status.HTTP_500_INTERNAL_SERVER_ERROR,
    "adapter_unavailable": status.HTTP_503_SERVICE_UNAVAILABLE,
    "unknown_parser_profile": status.HTTP_400_BAD_REQUEST,
}
