"""The FastAPI application: the /api/v1 contract (Stage 9b, ADR 0022).

Stage 3 declared the contract; Stage 4 the operational routes and the lifespan;
Stage 9b implements the rest. Every route is thin: it maps HTTP to one
application use case and the result to a response model
(:mod:`robots_intel.interfaces.api.presenters`). No route makes a request to a
website itself — only a run's job worker does, through ``AnalyseOrigin``.

* **Authentication, request IDs, body cap** — :class:`RequestContextMiddleware`,
  before any route or body parsing (ADR 0005, ADR 0022).
* **Errors** — RFC 9457 problem+json on every path (:mod:`.errors`).
* **Worker** — started in the lifespan when ``server.run_worker`` is true and
  drained on shutdown (decision 2 of the Stage 9 authorisation).
* **Uploading or validating never starts a run** (decision 4). ``POST /runs``
  is the one route that leads to requests.
* **Exports** (Stage 9c, ADR 0023) are built from storage, recorded, and
  downloaded by id.

``create_app()`` stays constructible without a database so the OpenAPI document
can be exported offline; the container is built on startup, not at import.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path, PurePosixPath
from typing import Annotated

from fastapi import APIRouter, FastAPI, Form, Query, Request, Response, Security, UploadFile, status
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from robots_intel.application.ports.repositories import ExportRecord
from robots_intel.application.use_cases.export_run import ExportOptions
from robots_intel.application.use_cases.history_changes import UnknownVersionError
from robots_intel.application.use_cases.run_control import RunRequest
from robots_intel.application.use_cases.stored_results import StoredOrigin
from robots_intel.config import Settings
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.status import (
    BotVerdict,
    EffectivePolicyStatus,
    ParserProfile,
    ProviderName,
)
from robots_intel.infrastructure.inputs.upload import UploadLimits, read_upload
from robots_intel.infrastructure.observability.logging import get_logger
from robots_intel.infrastructure.observability.metrics import CONTENT_TYPE_LATEST
from robots_intel.interfaces.api.errors import ApiError, install_error_handlers
from robots_intel.interfaces.api.middleware import RequestContextMiddleware
from robots_intel.interfaces.api.presenters import (
    adapter_out,
    analysis_out,
    attempt_out,
    bot_out,
    origin_out,
    plan_out,
    run_out,
    warning_out,
)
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

_log = get_logger(__name__)

PROBLEM_RESPONSES: dict[int | str, dict[str, object]] = {
    400: {"model": Problem, "description": "The request or an input was rejected."},
    401: {"model": Problem, "description": "Missing or invalid API key."},
    404: {"model": Problem, "description": "No such resource."},
    409: {"model": Problem, "description": "Conflicts with the resource's current state."},
    413: {"model": Problem, "description": "The request body or upload exceeds a limit."},
    422: {
        "model": Problem,
        "description": "The request failed validation, or asked for an unsupported option.",
    },
    500: {"model": Problem, "description": "Unexpected error; logged with the request id."},
}

_bearer = HTTPBearer(auto_error=False, description="The API key (ADR 0005). Enforced by middleware.")
_SECURED = [Security(_bearer)]
"""Declares the scheme in OpenAPI. Enforcement is the middleware's, before the body is read."""

_RAW_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cache-Control": "no-store",
}


def _not_found(kind: str, ident: str) -> ApiError:
    return ApiError(status.HTTP_404_NOT_FOUND, f"{kind}_not_found", f"No {kind} {ident!r}.")


def _invalid_cursor(error: ConfigurationError) -> ApiError:
    return ApiError(status.HTTP_400_BAD_REQUEST, "invalid_cursor", f"The cursor is not valid: {error}")


def _profile(value: str | None) -> ParserProfile | None:
    if value is None:
        return None
    try:
        return ParserProfile(value)
    except ValueError as error:
        allowed = ", ".join(p.value for p in ParserProfile)
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "unknown_parser_profile",
            f"Unknown parser profile {value!r}; use one of {allowed}.",
        ) from error


# --------------------------------------------------------------------------- #
# Runs
# --------------------------------------------------------------------------- #

runs = APIRouter(
    prefix=f"{API_PREFIX}/runs", tags=["runs"], responses=PROBLEM_RESPONSES, dependencies=_SECURED
)


def _run_request(payload: CreateRunIn) -> RunRequest:
    options = payload.options
    return RunRequest(
        rows=tuple(enumerate(payload.urls, start=1)),
        source="api",
        discover_hosts=options.discover_hosts,
        include_http_variant=options.include_http_variant,
        include_www_variant=options.include_www_variant,
        include_history=options.include_history,
        ignore_cache=options.ignore_cache,
        parser_profile=ParserProfile(options.parser_profile),
        probe_paths=tuple(options.probe_paths),
        adapters=tuple(options.adapters),
        note=payload.note,
    )


@runs.post("", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED, summary="Start an analysis run")
async def create_run(request: Request, payload: CreateRunIn) -> RunOut:
    """Normalise the inputs, create the run and enqueue one job per origin.

    Invalid inputs are reported in ``rejected`` and never abort the batch. An
    option the queued path cannot honour (discovery, variants, history, or an
    adapter list other than the configured ladder) is a 422, never ignored.
    """
    container = _container(request)
    run_id, plan = await container.start_run()(_run_request(payload))
    async with container.unit_of_work() as uow:
        run = await uow.runs.get(run_id)
    if run is None:  # pragma: no cover - just created
        raise _not_found("run", run_id)
    return run_out(run, plan.rejected)


@runs.get("", response_model=RunPage, summary="List runs, newest first")
async def list_runs(
    request: Request,
    *,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> RunPage:
    container = _container(request)
    try:
        async with container.unit_of_work() as uow:
            page = await uow.runs.list(cursor=cursor, limit=limit)
    except ConfigurationError as error:
        raise _invalid_cursor(error) from error
    return RunPage(items=tuple(run_out(r) for r in page.items), next_cursor=page.next_cursor)


@runs.get("/{run_id}", response_model=RunOut, summary="Get one run")
async def get_run(request: Request, run_id: str) -> RunOut:
    """The run, its progress counts and the inputs it rejected."""
    container = _container(request)
    async with container.unit_of_work() as uow:
        run = await uow.runs.get(run_id)
        if run is None:
            raise _not_found("run", run_id)
        rejected = await uow.runs.list_rejected_inputs(run_id)
    return run_out(run, rejected)


@runs.post("/{run_id}/cancel", response_model=RunOut, summary="Cancel a run")
async def cancel_run(request: Request, run_id: str) -> RunOut:
    """Cancel unfinished jobs; a job in flight loses its lease and records nothing. 409 if closed."""
    run = await _container(request).cancel_run()(run_id)
    if run is None:
        raise _not_found("run", run_id)
    return run_out(run)


@runs.post("/{run_id}/resume", response_model=RunOut, summary="Resume an interrupted run")
async def resume_run(request: Request, run_id: str) -> RunOut:
    """Pick up whatever is unfinished. An origin already stored is not fetched again. 409 if complete."""
    run = await _container(request).resume_run()(run_id)
    if run is None:
        raise _not_found("run", run_id)
    return run_out(run)


@runs.get("/{run_id}/origins", response_model=OriginPage, summary="Origins in a run")
async def list_run_origins(
    request: Request,
    run_id: str,
    *,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    policy_status: Annotated[EffectivePolicyStatus | None, Query()] = None,
    provider: Annotated[ProviderName | None, Query(description="The provider *indicated*.")] = None,
    bot_verdict: Annotated[BotVerdict | None, Query(description="Requires `bot`.")] = None,
    bot: Annotated[str | None, Query(max_length=200, description="Bot token for `bot_verdict`.")] = None,
) -> OriginPage:
    """Cursor-paged. ``bot_verdict`` filters on one bot's verdict, so it needs ``bot``.

    ``content_validity`` is not on the stored origin row and is left empty here;
    ``GET /origins/{id}`` fills it.
    """
    if bot_verdict is not None and not (bot or "").strip():
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "bot_required",
            "Filtering by bot_verdict needs the bot it applies to: add ?bot=<token>.",
        )
    container = _container(request)
    try:
        async with container.unit_of_work() as uow:
            if await uow.runs.get(run_id) is None:
                raise _not_found("run", run_id)
            page = await uow.origins.list_for_run(
                run_id,
                cursor=cursor,
                limit=limit,
                policy_status=str(policy_status) if policy_status is not None else None,
                provider=str(provider) if provider is not None else None,
                bot_verdict=(bot.strip(), str(bot_verdict)) if bot_verdict is not None and bot else None,
            )
    except ConfigurationError as error:
        raise _invalid_cursor(error) from error
    return OriginPage(items=tuple(origin_out(r) for r in page.items), next_cursor=page.next_cursor)


# --------------------------------------------------------------------------- #
# Inputs
# --------------------------------------------------------------------------- #

inputs = APIRouter(
    prefix=f"{API_PREFIX}/inputs", tags=["inputs"], responses=PROBLEM_RESPONSES, dependencies=_SECURED
)


@inputs.post("/validate", response_model=InputValidationOut, summary="Dry-run an input list")
async def validate_inputs(request: Request, payload: CreateRunIn) -> InputValidationOut:
    """Show what the list would become. Starts nothing and makes no request."""
    plan = _container(request).validate_inputs()(enumerate(payload.urls, start=1), source="api")
    return plan_out(plan)


class UploadIn(BaseModel):
    """The upload form: one file, nothing else (``extra="forbid"`` like every boundary model)."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    file: UploadFile = Field(description="TXT, CSV, XLSX, YAML or JSON; one URL or origin per row.")


def _source_name(filename: str | None) -> str:
    name = PurePosixPath((filename or "upload").replace("\\", "/")).name
    cleaned = "".join(ch for ch in name if ch.isprintable())[:120]
    return cleaned or "upload"


@inputs.post(
    "/upload",
    response_model=InputValidationOut,
    summary="Upload TXT, CSV, XLSX, YAML or JSON",
    responses={415: {"model": Problem, "description": "Unsupported file type or MIME."}},
)
async def upload_input(request: Request, form: Annotated[UploadIn, Form()]) -> InputValidationOut:
    """Size, row-count, extension and MIME are all checked; macros are refused.

    Returns what the file would become, exactly like ``/inputs/validate``. It
    **never** starts a run: send the accepted origins to ``POST /runs`` for that.
    """
    container = _container(request)
    analysis = container.settings.analysis
    limits = UploadLimits(max_bytes=analysis.max_upload_bytes, max_rows=analysis.max_input_rows)
    upload = form.file
    data = await upload.read(limits.max_bytes + 1)
    name = _source_name(upload.filename)
    rows = await asyncio.to_thread(read_upload, name, upload.content_type, data, limits)
    plan = container.validate_inputs()(rows, source=name)
    return plan_out(plan)


# --------------------------------------------------------------------------- #
# Origins and attempts
# --------------------------------------------------------------------------- #

origins = APIRouter(
    prefix=f"{API_PREFIX}/origins", tags=["origins"], responses=PROBLEM_RESPONSES, dependencies=_SECURED
)


async def _stored(request: Request, origin_id: str, *, profile: ParserProfile | None = None) -> StoredOrigin:
    found = await _container(request).stored_results().origin(origin_id, profile=profile)
    if found is None:
        raise _not_found("origin", origin_id)
    return found


@origins.get("/{origin_id}", response_model=OriginOut, summary="Get one origin")
async def get_origin(request: Request, origin_id: str) -> OriginOut:
    container = _container(request)
    async with container.unit_of_work() as uow:
        record = await uow.origins.get(origin_id)
    if record is None:
        raise _not_found("origin", origin_id)
    stored = await container.stored_results().origin(origin_id)
    validity = stored.analysis.content_validity if stored is not None else None
    return origin_out(record, content_validity=validity)


@origins.get("/{origin_id}/attempts", response_model=list[AttemptOut], summary="Every retrieval attempt")
async def list_attempts(request: Request, origin_id: str) -> list[AttemptOut]:
    """The full ladder in order, so the escalation path is auditable."""
    container = _container(request)
    async with container.unit_of_work() as uow:
        if await uow.origins.get(origin_id) is None:
            raise _not_found("origin", origin_id)
        attempts = await uow.attempts.list_for_origin(origin_id)
    return [attempt_out(a) for a in attempts]


@origins.get("/{origin_id}/analysis", response_model=AnalysisOut, summary="Full robots.txt analysis")
async def get_analysis(
    request: Request,
    origin_id: str,
    profile: Annotated[str | None, Query(description="Override the parser profile.")] = None,
) -> AnalysisOut:
    """Rebuilt from the stored bytes; never refetched. An unknown profile is a 400."""
    return analysis_out(await _stored(request, origin_id, profile=_profile(profile)))


@origins.get("/{origin_id}/bots", response_model=list[BotPolicyOut], summary="Per-bot verdicts")
async def get_bot_policies(request: Request, origin_id: str) -> list[BotPolicyOut]:
    """Every catalogued bot's verdict, each beside the origin's policy status."""
    stored = await _stored(request, origin_id)
    return [bot_out(p, stored.analysis) for p in stored.analysis.bots]


@origins.get("/{origin_id}/warnings", response_model=list[WarningOut], summary="Anomalies found")
async def get_warnings(request: Request, origin_id: str) -> list[WarningOut]:
    stored = await _stored(request, origin_id)
    return [warning_out(w) for w in stored.analysis.warnings]


@origins.get(
    "/{origin_id}/raw",
    summary="Download the stored robots.txt exactly as received",
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/plain": {"schema": {"type": "string"}}}}},
)
async def get_raw_document(request: Request, origin_id: str) -> Response:
    """Served as an attachment, ``text/plain; charset=utf-8``, ``nosniff`` and a
    sandboxing CSP, so a browser never renders it as HTML.

    The bytes are immutable and content-addressed; ``X-Content-SHA256`` names
    them. 404 when no attempt received a body.
    """
    container = _container(request)
    async with container.unit_of_work() as uow:
        if await uow.origins.get(origin_id) is None:
            raise _not_found("origin", origin_id)
        attempts = await uow.attempts.list_for_origin(origin_id)
    bodies = [a.execution.body for a in attempts if a.execution.body is not None]
    if not bodies:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "raw_document_not_found",
            f"No body was stored for origin {origin_id!r}.",
        )
    body = bodies[-1]
    headers = {
        **_RAW_SECURITY_HEADERS,
        "Content-Disposition": 'attachment; filename="robots.txt"',
        "X-Content-SHA256": body.sha256,
        "X-Content-Truncated": "true" if body.truncated else "false",
    }
    return Response(content=body.content, media_type="text/plain; charset=utf-8", headers=headers)


@origins.post("/{origin_id}/reanalyse", response_model=AnalysisOut, summary="Reparse from stored bytes")
async def reanalyse(request: Request, origin_id: str) -> AnalysisOut:
    """Reparse the stored document with the current parser and store the result. No network access."""
    found = await _container(request).reanalyse_origin()(origin_id)
    if found is None:
        raise _not_found("origin", origin_id)
    return analysis_out(found)


# --------------------------------------------------------------------------- #
# History
# --------------------------------------------------------------------------- #

history = APIRouter(
    prefix=f"{API_PREFIX}/origins", tags=["history"], responses=PROBLEM_RESPONSES, dependencies=_SECURED
)


@history.get("/{origin_id}/history", response_model=list[HistorySnapshotOut], summary="Archived copies")
async def list_snapshots(request: Request, origin_id: str) -> list[HistorySnapshotOut]:
    """The stored archive snapshots, oldest first. Reads storage only; makes no request.

    Opt-in at collection time (``history.enabled``). A historical copy never
    overrides the live result. An origin with no history is an empty list.
    """
    container = _container(request)
    async with container.unit_of_work() as uow:
        if await uow.origins.get(origin_id) is None:
            raise _not_found("origin", origin_id)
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
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "version_not_found",
            f"Not a stored version of origin {origin_id!r}: {error}",
        ) from error
    if diff is None:
        raise _not_found("origin", origin_id)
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
# Exports (Stage 9c)
# --------------------------------------------------------------------------- #

exports = APIRouter(
    prefix=f"{API_PREFIX}/runs", tags=["exports"], responses=PROBLEM_RESPONSES, dependencies=_SECURED
)

_EXPORT_MEDIA = {
    "json": "application/json",
    "csv": "application/zip",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "txt": "text/plain; charset=utf-8",
}


def _export_out(record: ExportRecord) -> ExportOut:
    return ExportOut(
        export_id=record.export_id,
        run_id=record.run_id,
        report_format=record.report_format,
        created_at=record.created_at,
        size_bytes=record.size_bytes,
        download_url=f"{API_PREFIX}/runs/{record.run_id}/exports/{record.export_id}/download",
    )


@exports.post(
    "/{run_id}/exports",
    response_model=ExportOut,
    status_code=status.HTTP_201_CREATED,
    summary="Build a JSON, CSV, XLSX or TXT report",
)
async def create_export(request: Request, run_id: str, payload: ExportRequestIn) -> ExportOut:
    """Build the report from storage and record it. Nothing is fetched.

    Written as the origins stream past, one at a time; the file is complete
    when this answers (201). ``csv`` is a ZIP of one CSV per table.
    """
    record = await _container(request).export_run()(
        run_id,
        payload.report_format,
        ExportOptions(
            include_history=payload.include_history, include_diagnostics=payload.include_diagnostics
        ),
    )
    if record is None:
        raise _not_found("run", run_id)
    return _export_out(record)


@exports.get("/{run_id}/exports", response_model=list[ExportOut], summary="List a run's exports")
async def list_exports(request: Request, run_id: str) -> list[ExportOut]:
    container = _container(request)
    async with container.unit_of_work() as uow:
        if await uow.runs.get(run_id) is None:
            raise _not_found("run", run_id)
        found = await uow.exports.list_for_run(run_id)
    return [_export_out(r) for r in found]


def _export_file(export_dir: str, stored: str) -> Path | None:
    """The stored path, only if it is a file inside the export directory (a tampered row cannot escape it)."""
    root = Path(export_dir).resolve()
    path = Path(stored).resolve()
    return path if path.is_relative_to(root) and path.is_file() else None


@exports.get(
    "/{run_id}/exports/{export_id}/download",
    summary="Download an export",
    response_class=FileResponse,
    responses={
        200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
async def download_export(request: Request, run_id: str, export_id: str) -> FileResponse:
    """Streamed from disk as an attachment. Looked up by id; a caller never names a path."""
    container = _container(request)
    async with container.unit_of_work() as uow:
        record = await uow.exports.get(export_id)
    if record is None or record.run_id != run_id:
        raise _not_found("export", export_id)
    path = await asyncio.to_thread(_export_file, container.settings.analysis.export_dir, record.path)
    if path is None:
        raise ApiError(
            status.HTTP_410_GONE,
            "export_file_missing",
            f"The file for export {export_id!r} is no longer there.",
        )
    return FileResponse(
        path,
        media_type=_EXPORT_MEDIA.get(record.report_format, "application/octet-stream"),
        filename=f"robots-intel-{run_id}-{export_id}{path.suffix}",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
    )


# --------------------------------------------------------------------------- #
# Adapters and health
# --------------------------------------------------------------------------- #

adapters = APIRouter(tags=["system"], responses=PROBLEM_RESPONSES, dependencies=_SECURED)
system = APIRouter(tags=["system"])


@adapters.get(f"{API_PREFIX}/adapters", response_model=list[AdapterStatusOut], summary="Adapter status")
async def list_adapters(
    request: Request,
    check_health: Annotated[
        bool, Query(description="Launch each present browser once; nothing is fetched.")
    ] = False,
) -> list[AdapterStatusOut]:
    """Availability of every rung, enabled or not, without a request.

    With ``check_health`` a present browser is launched (one check at a time)
    and nothing is requested; a plain rung's health is reported as not run.
    """
    found = await _container(request).report_adapters()(check_health=check_health)
    return [adapter_out(s) for s in found]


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


@adapters.get(
    "/metrics",
    summary="Prometheus metrics",
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/plain": {"schema": {"type": "string"}}}}},
)
async def metrics(request: Request) -> Response:
    """Prometheus text format. Requires the API key when one is configured.

    404 when metrics are switched off, rather than an empty 200 that a scraper
    would record as a healthy target reporting nothing.
    """
    container = _container(request)
    payload = container.metrics.render()
    if not payload:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "metrics_disabled",
            "Metrics are disabled (observability.metrics_enabled is false).",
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
        raise ApiError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "starting",
            "The application is starting: no container is bound yet.",
        )
    if not isinstance(container, Container):  # pragma: no cover - defensive
        msg = f"app.state.container is {type(container)!r}, not a Container"
        raise TypeError(msg)
    return container


WORKER_DRAIN_SECONDS = 30.0


@asynccontextmanager
async def _worker(container: Container) -> AsyncIterator[None]:
    """Run the job worker for the app's lifetime when configured; drain it on shutdown."""
    if not container.settings.server.run_worker:
        yield
        return
    if not await container.schema_at_head():
        # /readyz reports the schema and the missing worker; starting one would only fail.
        _log.warning("api.worker_not_started", reason="database unreachable or not at the migration head")
        yield
        return
    stop = asyncio.Event()
    task = asyncio.create_task(container.job_worker().run(stop), name="robots-intel-job-worker")
    container.worker_running = True
    _log.info("api.worker_started")

    def stopped(done: asyncio.Task[None]) -> None:
        container.worker_running = False
        if not done.cancelled() and done.exception() is not None:
            _log.error("api.worker_failed", error_class=type(done.exception()).__name__)

    task.add_done_callback(stopped)
    try:
        yield
    finally:
        stop.set()
        try:
            await asyncio.wait_for(task, timeout=WORKER_DRAIN_SECONDS)
        except TimeoutError:
            _log.warning("api.worker_drain_timeout", seconds=WORKER_DRAIN_SECONDS)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        except Exception as error:  # already logged by ``stopped``; shutdown must still finish
            _log.debug("api.worker_failed_on_shutdown", error_class=type(error).__name__)
        container.worker_running = False
        _log.info("api.worker_stopped")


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
            async with _worker(built):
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
            "An unreadable robots.txt is reported as `unknown`, never as permission to crawl.\n\n"
            "When an API key is configured every `/api/v1` route and `/metrics` require it as an "
            "HTTP bearer token; `/healthz` and `/readyz` are open. Every error is "
            "`application/problem+json` and carries the request's `X-Request-ID`."
        ),
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    install_error_handlers(app)
    for router in (runs, inputs, origins, history, exports, adapters, system):
        app.include_router(router)
    app.add_middleware(RequestContextMiddleware)
    return app
