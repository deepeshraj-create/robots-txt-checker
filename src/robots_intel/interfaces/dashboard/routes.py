"""The dashboard: server-rendered Jinja2 pages with HTMX enhancement (Stage 9d, ADR 0006, ADR 0024).

The workflow is the brief's §7.9, in order:

1. **New analysis** — paste URLs or upload a file, choose options;
2. **Review** — the accepted origins, the rejected rows and every option the
   queued path would refuse, shown *before* anything starts. Uploading or
   reviewing never starts a run (Stage 9 decision 4);
3. **Start** — one explicit button, the only dashboard action that leads to
   requests to a website;
4. **Run progress** — polled by HTMX while the run is active;
5. **Results** — filterable by policy status, indicated provider and one bot's
   verdict (which needs the bot, decision 3);
6. **Per-origin analysis** — the 15 tabs;
7. **Exports** and **System health**.

Each handler calls the same use case as the matching API route and renders the
API's own response models. There is no business logic here or in the
templates: they select and print. Every page works without JavaScript; HTMX
(vendored and pinned, ADR 0025) only swaps fragments.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, Final

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from sqlalchemy.engine import make_url
from starlette.datastructures import FormData, UploadFile

from robots_intel.application.use_cases.export_run import REPORT_FORMATS, ExportOptions
from robots_intel.application.use_cases.history_changes import UnknownVersionError
from robots_intel.application.use_cases.run_control import RunRequest, unsupported_options
from robots_intel.domain.errors import (
    ConfigurationError,
    DomainError,
    InputRejectedError,
    RunStateConflictError,
    UnsupportedRunOptionError,
)
from robots_intel.domain.status import (
    BotVerdict,
    EffectivePolicyStatus,
    ParserProfile,
    ProviderName,
    RetrievalStatus,
)
from robots_intel.infrastructure.inputs.upload import UploadLimits, read_upload
from robots_intel.interfaces.api.downloads import find_export_file
from robots_intel.interfaces.api.errors import DOMAIN_STATUS
from robots_intel.interfaces.api.middleware import SESSION_COOKIE, dashboard_session_token, key_matches
from robots_intel.interfaces.api.presenters import (
    adapter_out,
    analysis_out,
    attempt_out,
    history_diff_out,
    origin_out,
    plan_out,
    run_out,
    snapshot_out,
)
from robots_intel.interfaces.composition import Container
from robots_intel.interfaces.dashboard.security import (
    CSRF_FIELD,
    csrf_ok,
    csrf_token,
    set_csrf_cookie,
    set_session_cookie,
)
from robots_intel.interfaces.dashboard.views import (
    ACTIVE_STATES,
    RETRIEVAL_CAUSES,
    TABS,
    DiscoveredOut,
    OriginPage,
    ResponseDetail,
    line_class,
    tab_label,
)

__all__ = ["HTMX_FILE", "router", "templates"]

_HERE: Final = Path(__file__).resolve().parent
STATIC_DIR: Final = _HERE / "static"
HTMX_FILE: Final = STATIC_DIR / "htmx.min.js"
"""Vendored, pinned HTMX (ADR 0006, ADR 0025). If the file is absent, the pages work without it."""
HTMX_VERSION: Final = "2.0.11"
HTMX_SHA384: Final = "sha384-2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg"
"""The SHA-384 htmx.org publishes for ``htmx.org@2.0.11/dist/htmx.min.js``.

The script tag carries it as Subresource Integrity, so the browser refuses a file that differs.
A test checks the vendored file against it.
"""

templates: Final = Environment(
    loader=FileSystemLoader(_HERE / "templates"),
    autoescape=True,
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)
templates.globals.update(
    tabs=TABS, line_class=line_class, htmx_integrity=HTMX_SHA384, retrieval_causes=RETRIEVAL_CAUSES
)

router = APIRouter(prefix="/dashboard", include_in_schema=False)

PAGE_SIZE: Final = 50
OVERVIEW_RUNS: Final = 6
ACTIVITY_DAYS: Final = 14
_SOURCE_LIMIT: Final = 120


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def _container(request: Request) -> Container | None:
    container = getattr(request.app.state, "container", None)
    return container if isinstance(container, Container) else None


def _auth_enabled(request: Request) -> bool:
    container = _container(request)
    settings = container.settings if container is not None else getattr(request.app.state, "settings", None)
    return settings is not None and settings.server.api_key is not None


def render(
    request: Request, template: str, context: dict[str, Any] | None = None, *, status_code: int = 200
) -> HTMLResponse:
    """Render a page with the CSRF token and the shared flags; security headers come from the middleware."""
    token, fresh = csrf_token(request)
    body = templates.get_template(template).render(
        csrf=token,
        csrf_field=CSRF_FIELD,
        auth_enabled=_auth_enabled(request),
        htmx=HTMX_FILE.is_file(),
        path=request.url.path,
        **(context or {}),
    )
    response = HTMLResponse(body, status_code=status_code)
    if fresh:
        set_csrf_cookie(response, request, token)
    return response


def _from_htmx(request: Request) -> bool:
    return request.headers.get("hx-request") == "true"


def error_page(request: Request, status_code: int, title: str, detail: str) -> HTMLResponse:
    """An error page. For an HTMX request, the error replaces the page's ``<main>``.

    Without this, the error would be swapped into a fragment's slot, or not shown at all.
    """
    response = render(request, "error.html", {"title": title, "detail": detail}, status_code=status_code)
    if _from_htmx(request):
        response.headers.update({"HX-Retarget": "main", "HX-Reselect": "main", "HX-Reswap": "outerHTML"})
    return response


def _unavailable(request: Request) -> HTMLResponse:
    return error_page(request, 503, "Starting", "The application is starting: no container is bound yet.")


def _see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)


async def _form(request: Request, container: Container | None = None) -> FormData:
    limit = container.settings.analysis.max_upload_bytes if container is not None else 1024 * 1024
    return await request.form(max_files=1, max_fields=64, max_part_size=limit)


async def _cut_off_multipart(request: Request) -> bool:
    """Whether a multipart body stops before its closing boundary (an interrupted upload).

    The multipart parser accepts such a body and keeps whatever part it had begun, so a cut-off
    file would otherwise be reviewed as if it were the whole file. The body is already bounded by
    the request-size middleware, and Starlette caches it for the form parser that follows.
    """
    content_type = request.headers.get("content-type", "")
    if not content_type.lower().startswith("multipart/form-data"):
        return False
    boundary = ""
    for parameter in content_type.split(";")[1:]:
        name, _, value = parameter.strip().partition("=")
        if name.lower() == "boundary":
            boundary = value.strip().strip('"')
    if not boundary:
        return True
    body = await request.body()
    return not body.rstrip(b"\r\n").endswith(b"--" + boundary.encode("latin-1") + b"--")


def _forbidden(request: Request) -> HTMLResponse:
    return error_page(
        request,
        403,
        "Form expired",
        "The form's security token did not match. Reload the page and submit it again.",
    )


# --------------------------------------------------------------------------- #
# Static files and login
# --------------------------------------------------------------------------- #


@router.get("/static/app.css")
async def stylesheet() -> FileResponse:
    return FileResponse(STATIC_DIR / "app.css", media_type="text/css; charset=utf-8")


@router.get("/static/htmx.min.js", response_model=None)
async def htmx_script() -> Response:
    if not HTMX_FILE.is_file():
        return Response(status_code=404)
    return FileResponse(HTMX_FILE, media_type="text/javascript; charset=utf-8")


@router.get("/login", response_model=None)
async def login_form(request: Request) -> Response:
    if not _auth_enabled(request):
        return _see_other("/dashboard")
    return render(request, "login.html", {"error": None})


@router.post("/login", response_model=None)
async def login(request: Request) -> Response:
    """Exchange the API key for a session cookie. The key itself is never stored in the browser."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    form = await _form(request)
    if not csrf_ok(request, form.get(CSRF_FIELD)):
        return _forbidden(request)
    secret = container.settings.server.api_key
    if secret is None:
        return _see_other("/dashboard")
    presented = form.get("api_key")
    configured = secret.get_secret_value()
    if not isinstance(presented, str) or not key_matches(presented.strip(), configured):
        return render(request, "login.html", {"error": "That key is not valid."}, status_code=401)
    response = _see_other("/dashboard")
    set_session_cookie(response, request, SESSION_COOKIE, dashboard_session_token(configured))
    return response


@router.post("/logout", response_model=None)
async def logout(request: Request) -> Response:
    form = await _form(request)
    if not csrf_ok(request, form.get(CSRF_FIELD)):
        return _forbidden(request)
    response = _see_other("/dashboard/login" if _auth_enabled(request) else "/dashboard")
    set_session_cookie(response, request, SESSION_COOKIE, None)
    return response


# --------------------------------------------------------------------------- #
# Overview
# --------------------------------------------------------------------------- #


@router.get("", response_model=None)
async def overview(request: Request, cursor: Annotated[str | None, Query(max_length=200)] = None) -> Response:
    """Headline figures, activity and health, every number read from storage (ADR 0028)."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    try:
        async with container.unit_of_work() as uow:
            page = await uow.runs.list(cursor=cursor, limit=OVERVIEW_RUNS)
    except ConfigurationError:
        return error_page(request, 400, "Invalid page", "That page cursor is not valid.")
    state = await container.readiness()
    stats = container.statistics()
    adapters = [adapter_out(s) for s in await container.report_adapters()(check_health=False)]
    return render(
        request,
        "overview.html",
        {
            "runs": [run_out(r) for r in page.items],
            "next_cursor": page.next_cursor,
            "ready": state.ready,
            "worker": state.job_worker,
            "database": state.database,
            "at_head": state.schema.at_head,
            "warnings": state.warnings,
            "summary": await stats.summary(),
            "breakdown": await stats.breakdown(),
            "activity": await stats.daily_activity(now=container.clock.now(), days=ACTIVITY_DAYS),
            "recent": await stats.recent_attempts(limit=8),
            "needs": await stats.needs_attention(),
            "adapters": adapters,
            "configured": [str(a) for a in container.configured_adapters()],
        },
    )


# --------------------------------------------------------------------------- #
# New analysis, review and start
# --------------------------------------------------------------------------- #


def _defaults(container: Container) -> dict[str, Any]:
    retrieval = container.settings.retrieval
    return {
        "profiles": [p.value for p in ParserProfile],
        "configured": [a.value for a in container.configured_adapters()],
        "browser_hosts": retrieval.browser_allowed_hosts,
        "camoufox_public": retrieval.camoufox_public_hosts,
        "private_allowed": retrieval.allow_private_addresses,
        "max_rows": container.settings.analysis.max_input_rows,
        "max_bytes": container.settings.analysis.max_upload_bytes,
        "kept": None,
    }


@router.get("/new", response_model=None)
async def new_analysis(request: Request) -> Response:
    container = _container(request)
    if container is None:
        return _unavailable(request)
    return render(request, "new.html", {**_defaults(container), "error": None, "text": ""})


def _options(form: FormData) -> tuple[dict[str, Any], list[str]]:
    """The options as submitted, and why any of them could not be read."""
    problems: list[str] = []
    profile = str(form.get("parser_profile") or ParserProfile.RFC9309.value)
    if profile not in {p.value for p in ParserProfile}:
        problems.append(f"Unknown parser profile {profile[:40]!r}.")
        profile = ParserProfile.RFC9309.value
    # Retrieval method selection was removed from the dashboard (ADR 0032): every run is
    # automatic. The orchestrator always walks the configured ladder in its fixed order and
    # escalates only on a no-answer status (``may_escalate``). Any ``adapters``/``adapter_order``
    # field a stale form still submits is ignored here, never read into the request.
    probes_text = str(form.get("probe_paths") or "/")
    probes = [line.strip() for line in probes_text.splitlines() if line.strip()][:20]
    options = {
        "discover_hosts": form.get("discover_hosts") == "on",
        "include_http_variant": form.get("include_http_variant") == "on",
        "include_www_variant": form.get("include_www_variant") == "on",
        "include_history": form.get("include_history") == "on",
        "parser_profile": profile,
        "probe_paths": probes or ["/"],
        "note": str(form.get("note") or "")[:500] or None,
    }
    return options, problems


def _run_request(rows: list[tuple[int, str]], source: str, options: dict[str, Any]) -> RunRequest:
    return RunRequest(
        rows=tuple(rows),
        source=source,
        discover_hosts=options["discover_hosts"],
        include_http_variant=options["include_http_variant"],
        include_www_variant=options["include_www_variant"],
        include_history=options["include_history"],
        parser_profile=ParserProfile(options["parser_profile"]),
        probe_paths=tuple(options["probe_paths"]),
        adapters=None,  # automatic: StartRun uses the configured ladder in its fixed order (ADR 0032)
        note=options["note"],
    )


def _source_name(filename: str) -> str:
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in name if ch.isprintable())[:_SOURCE_LIMIT]
    return cleaned or "upload"


async def _rows_from_form(form: FormData, container: Container) -> tuple[list[tuple[int, str]], str]:
    """The submitted rows and their source name. Raises a domain error for a bad upload."""
    upload = form.get("file")
    text = str(form.get("urls") or "")
    has_file = isinstance(upload, UploadFile) and bool(upload.filename)
    if has_file and text.strip():
        msg = "Paste URLs or upload a file, not both."
        raise InputRejectedError(msg)
    if isinstance(upload, UploadFile) and upload.filename:
        analysis = container.settings.analysis
        limits = UploadLimits(max_bytes=analysis.max_upload_bytes, max_rows=analysis.max_input_rows)
        data = await upload.read(limits.max_bytes + 1)
        name = _source_name(upload.filename)
        import asyncio  # noqa: PLC0415 - only the upload path needs it

        rows = await asyncio.to_thread(read_upload, name, upload.content_type, data, limits)
        return list(rows), name
    lines = text.splitlines()
    if len(lines) > container.settings.analysis.max_input_rows:
        msg = f"More than {container.settings.analysis.max_input_rows} rows were pasted."
        raise InputRejectedError(msg)
    return list(enumerate(lines, start=1)), "dashboard"


def _review(
    request: Request,
    container: Container,
    rows: list[tuple[int, str]],
    source: str,
    options: dict[str, Any],
    *,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    plan = container.validate_inputs()(rows, source=source)
    refused = unsupported_options(_run_request(rows, source, options), container.configured_adapters())
    return render(
        request,
        "review.html",
        {
            "plan": plan_out(plan),
            "refused": refused,
            "options": options,
            "configured": [a.value for a in container.configured_adapters()],
            "options_json": json.dumps(options, sort_keys=True),
            "rows_json": json.dumps(rows, ensure_ascii=False),
            "source": source,
            "error": error,
        },
        status_code=status_code,
    )


@router.post("/new/edit", response_model=None)
async def edit_input(request: Request) -> Response:
    """Back from the review to the form with every reviewed row and option kept.

    Rejected rows come back too, one per line, so they can be corrected or removed. The rows
    are the review's own (``rows_json``); nothing is requested.
    """
    container = _container(request)
    if container is None:
        return _unavailable(request)
    form = await _form(request, container)
    if not csrf_ok(request, form.get(CSRF_FIELD)):
        return _forbidden(request)
    rows = _decode_rows(form.get("rows_json"), container.settings.analysis.max_input_rows)
    if rows is None:
        return error_page(request, 400, "Review again", "The reviewed input was not readable. Start again.")
    options, _ = _options(form)
    text = "\n".join(value for _, value in sorted(rows))
    context = {**_defaults(container), "error": None, "text": text[:100_000], "kept": options}
    return render(request, "new.html", context)


@router.post("/new/review", response_model=None)
async def review(request: Request) -> Response:
    """Validate pasted or uploaded input and show the plan. Never starts a run."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    if await _cut_off_multipart(request):
        return error_page(
            request,
            400,
            "Upload incomplete",
            "The upload ended before the file did, so nothing was read. Choose the file and submit it again.",
        )
    form = await _form(request, container)
    try:
        return await _review_form(request, container, form)
    finally:
        await form.close()  # an uploaded file's spooled temporary file


async def _review_form(request: Request, container: Container, form: FormData) -> Response:
    if not csrf_ok(request, form.get(CSRF_FIELD)):
        return _forbidden(request)
    options, problems = _options(form)
    text = str(form.get("urls") or "")
    try:
        rows, source = await _rows_from_form(form, container)
    except DomainError as error:
        return render(
            request,
            "new.html",
            {**_defaults(container), "error": str(error), "text": text[:100_000]},
            status_code=DOMAIN_STATUS.get(error.code, 400),
        )
    if problems:
        return render(
            request,
            "new.html",
            {**_defaults(container), "error": " ".join(problems), "text": text[:100_000]},
            status_code=422,
        )
    return _review(request, container, rows, source, options)


def _decode_rows(raw: object, max_rows: int) -> list[tuple[int, str]] | None:
    """The review page's rows back, or ``None`` if they were tampered with into another shape."""
    if not isinstance(raw, str):
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(value, list) or len(value) > max_rows:
        return None
    rows: list[tuple[int, str]] = []
    for item in value:
        if (
            not isinstance(item, list)
            or len(item) != 2  # noqa: PLR2004 - a (row, value) pair
            or not isinstance(item[0], int)
            or not isinstance(item[1], str)
        ):
            return None
        rows.append((item[0], item[1]))
    return rows


@router.post("/runs", response_model=None)
async def start_run(request: Request) -> Response:
    """The explicit start. The one dashboard action that leads to requests to a website."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    form = await _form(request, container)
    if not csrf_ok(request, form.get(CSRF_FIELD)):
        return _forbidden(request)
    rows = _decode_rows(form.get("rows_json"), container.settings.analysis.max_input_rows)
    options, problems = _options(form)
    source = _source_name(str(form.get("source") or "dashboard"))
    if rows is None or problems:
        return error_page(request, 400, "Review again", "The reviewed input was not readable. Start again.")
    plan = container.validate_inputs()(rows, source=source)
    if plan.origin_count == 0:
        return _review(
            request,
            container,
            rows,
            source,
            options,
            error="No origin was accepted, so there is nothing to run.",
            status_code=422,
        )
    try:
        run_id, _ = await container.start_run()(_run_request(rows, source, options))
    except (UnsupportedRunOptionError, InputRejectedError) as error:
        return _review(request, container, rows, source, options, error=str(error), status_code=422)
    return _see_other(f"/dashboard/runs/{run_id}")


# --------------------------------------------------------------------------- #
# Runs, progress and results
# --------------------------------------------------------------------------- #


def _filters(
    policy_status: str | None, provider: str | None, bot_verdict: str | None, bot: str | None
) -> tuple[dict[str, str | None], list[str]]:
    """The filters as typed, and why any is unusable. Nothing is silently dropped."""
    problems: list[str] = []
    chosen: dict[str, str | None] = {
        "policy_status": policy_status or None,
        "provider": provider or None,
        "bot_verdict": bot_verdict or None,
        "bot": (bot or "").strip() or None,
    }
    for name, kind in (
        ("policy_status", EffectivePolicyStatus),
        ("provider", ProviderName),
        ("bot_verdict", BotVerdict),
    ):
        value = chosen[name]
        if value is not None and value not in {member.value for member in kind}:
            problems.append(f"Unknown {name.replace('_', ' ')}.")
            chosen[name] = None
    if chosen["bot_verdict"] is not None and chosen["bot"] is None:
        problems.append("Filtering by bot verdict needs the bot it applies to.")
    return chosen, problems


async def _run_context(container: Container, run_id: str) -> dict[str, Any] | None:
    async with container.unit_of_work() as uow:
        run = await uow.runs.get(run_id)
        if run is None:
            return None
        rejected = await uow.runs.list_rejected_inputs(run_id)
    out = run_out(run, rejected)
    return {"run": out, "active": out.state in ACTIVE_STATES}


@router.get("/runs", response_model=None)
async def runs_index(
    request: Request, cursor: Annotated[str | None, Query(max_length=200)] = None
) -> Response:
    """Every run, newest first: the analysis history."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    try:
        async with container.unit_of_work() as uow:
            page = await uow.runs.list(cursor=cursor, limit=PAGE_SIZE)
    except ConfigurationError:
        return error_page(request, 400, "Invalid page", "That page cursor is not valid.")
    return render(
        request,
        "runs.html",
        {"runs": [run_out(r) for r in page.items], "next_cursor": page.next_cursor, "cursor": cursor},
    )


@router.get("/runs/{run_id}", response_model=None)
async def run_page(
    request: Request,
    run_id: str,
    *,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    policy_status: Annotated[str | None, Query(max_length=40)] = None,
    provider: Annotated[str | None, Query(max_length=40)] = None,
    bot_verdict: Annotated[str | None, Query(max_length=40)] = None,
    bot: Annotated[str | None, Query(max_length=200)] = None,
) -> Response:
    container = _container(request)
    if container is None:
        return _unavailable(request)
    context = await _run_context(container, run_id)
    if context is None:
        return error_page(request, 404, "Run not found", f"There is no run {run_id!r}.")
    chosen, problems = _filters(policy_status, provider, bot_verdict, bot)
    page_items: list[Any] = []
    next_cursor = None
    if not problems:
        try:
            async with container.unit_of_work() as uow:
                page = await uow.origins.list_for_run(
                    run_id,
                    cursor=cursor,
                    limit=PAGE_SIZE,
                    policy_status=chosen["policy_status"],
                    provider=chosen["provider"],
                    bot_verdict=(
                        (chosen["bot"], chosen["bot_verdict"])
                        if chosen["bot_verdict"] is not None and chosen["bot"] is not None
                        else None
                    ),
                )
            page_items = [origin_out(r) for r in page.items]
            next_cursor = page.next_cursor
        except ConfigurationError:
            problems.append("That page cursor is not valid.")
    return render(
        request,
        "run.html",
        {
            **context,
            "run_breakdown": await container.statistics().breakdown(run_id=run_id),
            "failed_jobs": [
                {
                    "origin": json.loads(job.payload).get("origin_key", "?"),
                    "tries": job.attempts,
                    "why": job.last_error or "no reason was recorded",
                }
                for job in await container.jobs.failed_for_run(run_id)
            ],
            "origins": page_items,
            "next_cursor": next_cursor,
            "filters": chosen,
            "problems": problems,
            "policy_values": [s.value for s in EffectivePolicyStatus],
            "provider_values": [p.value for p in ProviderName],
            "verdict_values": [v.value for v in BotVerdict],
        },
        status_code=422 if problems else 200,
    )


@router.get("/runs/{run_id}/progress", response_model=None)
async def run_progress(request: Request, run_id: str) -> Response:
    """The progress fragment HTMX polls; it stops polling itself once the run is closed.

    When the run has closed, an HTMX poll also gets ``HX-Refresh``. The page then reloads once,
    so the results table shows the finished origins.
    """
    container = _container(request)
    if container is None:
        return _unavailable(request)
    context = await _run_context(container, run_id)
    if context is None:
        return error_page(request, 404, "Run not found", f"There is no run {run_id!r}.")
    response = render(request, "_progress.html", context)
    if _from_htmx(request) and not context["active"]:
        response.headers["HX-Refresh"] = "true"
    return response


async def _control(request: Request, run_id: str, action: str) -> Response:
    container = _container(request)
    if container is None:
        return _unavailable(request)
    form = await _form(request)
    if not csrf_ok(request, form.get(CSRF_FIELD)):
        return _forbidden(request)
    use_case = container.cancel_run() if action == "cancel" else container.resume_run()
    try:
        run = await use_case(run_id)
    except RunStateConflictError as error:
        return error_page(request, 409, "Not possible now", str(error))
    if run is None:
        return error_page(request, 404, "Run not found", f"There is no run {run_id!r}.")
    return _see_other(f"/dashboard/runs/{run_id}")


@router.post("/runs/{run_id}/cancel", response_model=None)
async def cancel_run(request: Request, run_id: str) -> Response:
    return await _control(request, run_id, "cancel")


@router.post("/runs/{run_id}/resume", response_model=None)
async def resume_run(request: Request, run_id: str) -> Response:
    return await _control(request, run_id, "resume")


# --------------------------------------------------------------------------- #
# Per-origin analysis, the 15 tabs
# --------------------------------------------------------------------------- #


async def _origin_page(
    container: Container, origin_id: str, from_sha: str | None, to_sha: str | None
) -> OriginPage | str:
    """The page, or why there is none: ``missing`` or ``not_retrieved``."""
    async with container.unit_of_work() as uow:
        record = await uow.origins.get(origin_id)
    if record is None:
        return "missing"
    stored = await container.stored_results().origin(origin_id)
    if stored is None:
        return "not_retrieved"
    attempts = tuple(attempt_out(a) for a in stored.attempts)
    live = next((a.raw_sha256 for a in reversed(attempts) if a.raw_sha256 is not None), None)
    threshold = container.settings.discovery.analyse_threshold
    page = OriginPage(
        origin=origin_out(stored.record, content_validity=stored.analysis.content_validity),
        analysis=analysis_out(stored),
        attempts=attempts,
        snapshots=tuple(snapshot_out(s) for s in stored.snapshots),
        discovered=tuple(
            DiscoveredOut(
                host=d.host,
                source=str(d.source),
                evidence=d.evidence,
                discovered_at=d.discovered_at.isoformat(),
                confidence=d.confidence,
                analysed=d.confidence >= threshold,
            )
            for d in stored.discovered
        ),
        live_sha256=live,
        run_id=stored.run.run_id,
        catalogue_note=stored.catalogue_note,
        responses=tuple(
            ResponseDetail(
                sequence=a.sequence,
                headers=a.execution.headers,
                error_detail=a.execution.error_detail,
            )
            for a in stored.attempts
        ),
    )
    if from_sha and to_sha:
        try:
            diff = await container.explain_history().between(origin_id, from_sha, to_sha)
        except UnknownVersionError as error:
            return _with_diff(page, None, f"Not a stored version of this origin: {error}")
        return _with_diff(page, history_diff_out(diff) if diff is not None else None, None)
    return page


def _with_diff(page: OriginPage, diff: Any, error: str | None) -> OriginPage:
    from dataclasses import replace  # noqa: PLC0415

    return replace(page, diff=diff, diff_error=error)


async def _origin_response(
    request: Request, origin_id: str, tab: str, from_sha: str | None, to_sha: str | None, *, fragment: bool
) -> Response:
    container = _container(request)
    if container is None:
        return _unavailable(request)
    label = tab_label(tab)
    if label is None:
        return error_page(request, 404, "No such tab", "That tab does not exist.")
    found = await _origin_page(container, origin_id, from_sha, to_sha)
    if found == "missing":
        return error_page(request, 404, "Origin not found", f"There is no origin {origin_id!r}.")
    if isinstance(found, str):
        return error_page(
            request,
            404,
            "Not retrieved yet",
            "This origin has no stored retrieval yet. Its run may still be in progress.",
        )
    context = {"page": found, "tab": tab, "tab_label": label, "from_sha": from_sha, "to_sha": to_sha}
    # The fragment carries the tab bar out of band and a <title>, so HTMX updates both (ADR 0025).
    return render(request, "_tab_fragment.html" if fragment else "origin.html", context)


_SHA: Final = r"^[0-9a-f]{64}$"


@router.get("/origins/{origin_id}/panel", response_model=None)
async def origin_panel(request: Request, origin_id: str) -> Response:
    """The slide-over summary HTMX opens from Results; the link without HTMX opens the full page."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    found = await _origin_page(container, origin_id, None, None)
    if found == "missing":
        return error_page(request, 404, "Origin not found", f"There is no origin {origin_id!r}.")
    if isinstance(found, str):
        return error_page(
            request,
            404,
            "Not retrieved yet",
            "This origin has no stored retrieval yet. Its run may still be in progress.",
        )
    return render(request, "_panel.html", {"page": found})


@router.get("/panel/close", response_model=None)
async def close_panel() -> Response:
    """An empty drawer: what HTMX swaps in when the panel is closed."""
    return HTMLResponse('<div id="drawer" class="drawer-slot"></div>')


@router.get("/origins/{origin_id}", response_model=None)
async def origin_page(
    request: Request,
    origin_id: str,
    tab: Annotated[str, Query(max_length=20)] = "overview",
    from_sha: Annotated[str | None, Query(alias="from", pattern=_SHA)] = None,
    to_sha: Annotated[str | None, Query(alias="to", pattern=_SHA)] = None,
) -> Response:
    return await _origin_response(request, origin_id, tab, from_sha, to_sha, fragment=False)


@router.get("/origins/{origin_id}/tab/{tab}", response_model=None)
async def origin_tab(
    request: Request,
    origin_id: str,
    tab: str,
    from_sha: Annotated[str | None, Query(alias="from", pattern=_SHA)] = None,
    to_sha: Annotated[str | None, Query(alias="to", pattern=_SHA)] = None,
) -> Response:
    """One tab's panel, for HTMX; the same content the full page shows."""
    return await _origin_response(request, origin_id, tab, from_sha, to_sha, fragment=True)


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #


async def _exports_page(
    request: Request, container: Container, run_id: str, *, error: str | None = None, status_code: int = 200
) -> Response:
    context = await _run_context(container, run_id)
    if context is None:
        return error_page(request, 404, "Run not found", f"There is no run {run_id!r}.")
    async with container.unit_of_work() as uow:
        records = await uow.exports.list_for_run(run_id)
    return render(
        request,
        "exports.html",
        {**context, "exports": records, "formats": REPORT_FORMATS, "error": error},
        status_code=status_code,
    )


@router.get("/runs/{run_id}/exports", response_model=None)
async def exports_page(request: Request, run_id: str) -> Response:
    container = _container(request)
    if container is None:
        return _unavailable(request)
    return await _exports_page(request, container, run_id)


@router.post("/runs/{run_id}/exports", response_model=None)
async def create_export(request: Request, run_id: str) -> Response:
    """Build an export from storage. Nothing is fetched."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    form = await _form(request)
    if not csrf_ok(request, form.get(CSRF_FIELD)):
        return _forbidden(request)
    report_format = form.get("report_format")
    if report_format not in REPORT_FORMATS:
        return await _exports_page(request, container, run_id, error="Choose a format.", status_code=422)
    options = ExportOptions(
        include_history=form.get("include_history") == "on",
        include_diagnostics=form.get("include_diagnostics") == "on",
    )
    record = await container.export_run()(run_id, str(report_format), options)
    if record is None:
        return error_page(request, 404, "Run not found", f"There is no run {run_id!r}.")
    return _see_other(f"/dashboard/runs/{run_id}/exports")


@router.get("/runs/{run_id}/exports/{export_id}/download", response_model=None)
async def download_export(request: Request, run_id: str, export_id: str) -> Response:
    container = _container(request)
    if container is None:
        return _unavailable(request)
    found = await find_export_file(container, run_id, export_id)
    if found == "export_not_found":
        return error_page(request, 404, "Export not found", f"There is no export {export_id!r} for this run.")
    if isinstance(found, str):
        return error_page(request, 410, "Export file missing", "The file for this export is no longer there.")
    return FileResponse(found.path, media_type=found.media_type, filename=found.filename)


# --------------------------------------------------------------------------- #
# System health
# --------------------------------------------------------------------------- #


async def _system(request: Request, *, check_health: bool) -> Response:
    container = _container(request)
    if container is None:
        return _unavailable(request)
    state = await container.readiness()
    adapters = [adapter_out(s) for s in await container.report_adapters()(check_health=check_health)]
    settings = container.settings
    # ADR 0030: read when a region or tunnel is required, or on the explicit health check
    # (the adapter list is read from this machine; nothing is sent anywhere else).
    egress_check = container.check_egress()
    egress = await egress_check(fresh=check_health) if egress_check.enabled or check_health else None
    return render(
        request,
        "system.html",
        {
            "state": state,
            "adapters": adapters,
            "checked": check_health,
            "master_agent": settings.diagnostics.enabled,
            "run_worker": settings.server.run_worker,
            "worker_running": container.worker_running,
            "configured": [str(a) for a in container.configured_adapters()],
            "egress": egress,
            "browser": settings.retrieval,
        },
    )


@router.get("/status", response_model=None)
async def status_lights(request: Request) -> Response:
    """The sidebar's status lights, polled by HTMX: database, worker and runs in flight."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    state = await container.readiness()
    in_flight = await container.statistics().runs_in_flight() if state.database else 0
    return render(
        request,
        "_status.html",
        {"database": state.database, "worker": state.job_worker, "in_flight": in_flight},
    )


@router.get("/system", response_model=None)
async def system_health(request: Request) -> Response:
    return await _system(request, check_health=False)


@router.post("/system/check", response_model=None)
async def system_check(request: Request) -> Response:
    """Launch each present browser once, as ``GET /adapters?check_health=true`` does. Nothing is fetched."""
    form = await _form(request)
    if not csrf_ok(request, form.get(CSRF_FIELD)):
        return _forbidden(request)
    return await _system(request, check_health=True)


# --------------------------------------------------------------------------- #
# Cross-run pages: results, bot policies, diagnostics, reports, settings (ADR 0028)
# --------------------------------------------------------------------------- #


def _choice(value: str | None, allowed: set[str], label: str, problems: list[str]) -> str | None:
    """A filter value from a closed list; an unknown one is reported, never silently dropped."""
    if not value:
        return None
    if value not in allowed:
        problems.append(f"Unknown {label}.")
        return None
    return value


@router.get("/results", response_model=None)
async def results(
    request: Request,
    *,
    q: Annotated[str | None, Query(max_length=200)] = None,
    run: Annotated[str | None, Query(max_length=40)] = None,
    retrieval_status: Annotated[str | None, Query(max_length=40)] = None,
    policy_status: Annotated[str | None, Query(max_length=40)] = None,
    provider: Annotated[str | None, Query(max_length=40)] = None,
    bot: Annotated[str | None, Query(max_length=64)] = None,
    bot_verdict: Annotated[str | None, Query(max_length=40)] = None,
    offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
) -> Response:
    """Every analysed origin across runs, newest first, with its latest attempt."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    problems: list[str] = []
    tokens = [b.token for b in container.bot_catalogue().entries]
    chosen = {
        "q": (q or "").strip() or None,
        "run": (run or "").strip() or None,
        "retrieval_status": _choice(
            retrieval_status, {s.value for s in RetrievalStatus}, "retrieval status", problems
        ),
        "policy_status": _choice(
            policy_status, {s.value for s in EffectivePolicyStatus}, "policy status", problems
        ),
        "provider": _choice(provider, {p.value for p in ProviderName}, "provider", problems),
        "bot": _choice(bot, set(tokens), "bot", problems),
        "bot_verdict": _choice(bot_verdict, {v.value for v in BotVerdict}, "verdict", problems),
    }
    if chosen["bot_verdict"] is not None and chosen["bot"] is None:
        problems.append("Filtering by verdict needs the bot it applies to.")
        chosen["bot_verdict"] = None
    listing = await container.statistics().list_origins(
        search=chosen["q"],
        run_id=chosen["run"],
        retrieval_status=chosen["retrieval_status"],
        policy_status=chosen["policy_status"],
        provider=chosen["provider"],
        bot=chosen["bot"],
        bot_verdict=chosen["bot_verdict"],
        offset=offset,
        limit=PAGE_SIZE,
    )
    query = {k: v for k, v in chosen.items() if v}
    return render(
        request,
        "results.html",
        {
            "listing": listing,
            "filters": chosen,
            "query": query,
            "problems": problems,
            "tokens": tokens,
            "retrieval_values": [s.value for s in RetrievalStatus],
            "policy_values": [s.value for s in EffectivePolicyStatus],
            "provider_values": [p.value for p in ProviderName],
            "verdict_values": [v.value for v in BotVerdict],
        },
        status_code=422 if problems else 200,
    )


@router.get("/bots", response_model=None)
async def bot_policies(request: Request) -> Response:
    """How every catalogued bot fares across all analysed origins."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    catalogue = container.bot_catalogue()
    found = {b.token: b for b in await container.statistics().bot_verdicts()}
    return render(
        request,
        "bots.html",
        {
            "entries": catalogue.entries,
            "found": found,
            "catalogue_version": catalogue.version,
            "verdict_values": [v.value for v in BotVerdict],
        },
    )


@router.get("/diagnostics", response_model=None)
async def diagnostics(request: Request) -> Response:
    """Retrieval outcomes across all runs: statuses, HTTP codes, adapters, recent failures."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    stats = container.statistics()
    return render(
        request,
        "diagnostics.html",
        {
            "summary": await stats.summary(),
            "breakdown": await stats.breakdown(),
            "failures": await stats.recent_attempts(limit=25, failures_only=True),
            "recent": await stats.recent_attempts(limit=10),
        },
    )


@router.get("/reports", response_model=None)
async def reports(request: Request) -> Response:
    """Every export across runs, and the runs an export can be built from."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    async with container.unit_of_work() as uow:
        page = await uow.runs.list(cursor=None, limit=PAGE_SIZE)
    return render(
        request,
        "reports.html",
        {
            "exports": await container.statistics().exports(limit=100),
            "runs": [run_out(r) for r in page.items],
            "formats": REPORT_FORMATS,
        },
    )


@router.get("/settings", response_model=None)
async def settings_page(request: Request) -> Response:
    """The effective configuration, read-only. No secret value is shown."""
    container = _container(request)
    if container is None:
        return _unavailable(request)
    settings = container.settings
    return render(
        request,
        "settings.html",
        {
            "settings": settings,
            "database_url": make_url(settings.database.url).render_as_string(hide_password=True),
            "api_key_set": settings.server.api_key is not None,
            "configured": [str(a) for a in container.configured_adapters()],
            "catalogue_size": len(container.bot_catalogue().entries),
        },
    )
