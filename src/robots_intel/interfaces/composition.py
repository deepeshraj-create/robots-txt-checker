"""The composition root.

The one place that builds concrete objects and hands them to everything else.
Nothing below ``interfaces`` constructs an adapter, reads the environment or
reaches for a module-level singleton — that is what makes a use case testable
with a fake and what the legacy system's module-level caches and two
independent schedulers (``docs/AUDIT.md`` R-02, R-13) cost it.

Built once per process by the API's lifespan and by the CLI, and closed on the
way out.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Self

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from robots_intel.config import Settings
from robots_intel.infrastructure.network.policy import RobotsOnlyPolicy
from robots_intel.infrastructure.network.ssrf import SsrfGuard
from robots_intel.infrastructure.observability.logging import configure_logging, get_logger
from robots_intel.infrastructure.observability.metrics import MetricsPort, build_metrics
from robots_intel.infrastructure.persistence.engine import (
    create_engine,
    create_session_factory,
    ping,
)
from robots_intel.infrastructure.persistence.jobs import SqlJobQueue
from robots_intel.infrastructure.persistence.schema_version import (
    SchemaVersion,
    read_schema_version,
)
from robots_intel.infrastructure.persistence.unit_of_work import SqlUnitOfWork
from robots_intel.infrastructure.system import (
    PrefixedIdGenerator,
    SystemClock,
    TokenBucketRateLimiter,
)

__all__ = ["Container", "Readiness", "build_container"]


@dataclass(frozen=True, slots=True)
class Readiness:
    """What ``/readyz`` reports, and why each field is separate.

    ``ready`` covers only what this process needs in order to answer requests
    correctly: the database is reachable and its schema matches the code. A
    missing job *worker* does not make the API unready — reads still answer
    truthfully — but it does mean no run will progress, so it is reported and
    warned about rather than folded into one boolean. Collapsing these would
    hide a stalled fleet behind a green check.
    """

    database: bool
    schema: SchemaVersion
    queue_readable: bool
    job_worker: bool
    stale_leases: int
    warnings: tuple[str, ...]

    @property
    def ready(self) -> bool:
        return self.database and self.schema.at_head and self.queue_readable


@dataclass(slots=True)
class Container:
    """Everything a request handler or a worker is given."""

    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    jobs: SqlJobQueue
    metrics: MetricsPort
    clock: SystemClock
    ids: PrefixedIdGenerator
    rate_limiter: TokenBucketRateLimiter
    ssrf: SsrfGuard
    policy: RobotsOnlyPolicy
    worker_running: bool = False
    """Set by the worker loop when it starts. False here means this process
    serves the API only, which is a valid deployment and is reported as such."""

    def unit_of_work(self) -> SqlUnitOfWork:
        """A fresh transaction. One per request or per job, never shared."""
        return SqlUnitOfWork(self.session_factory, self.clock)

    def retrieval_policy(self) -> RobotsOnlyPolicy:
        """A per-attempt policy instance.

        The policy records its approvals and refusals as evidence, so a shared
        instance would mix one origin's decisions into another's record.
        """
        return RobotsOnlyPolicy(
            max_redirects=self.settings.retrieval.max_redirects,
            allow_archives=self.settings.history.enabled,
        )

    async def readiness(self) -> Readiness:
        """Checked on every call rather than cached: a stale green is worse
        than a slow answer, and the checks are two cheap queries."""
        database = await ping(self.engine)
        schema = await read_schema_version(self.engine)
        warnings = list(self.settings.startup_warnings())

        stale = 0
        queue_readable = False
        if database and schema.at_head:
            try:
                stale = await self.jobs.stale_lease_count(now=self.clock.now())
                queue_readable = True
            except Exception as error:
                # A database that claims to be at head but cannot answer a
                # query against a core table is not a database this process can
                # serve from. Reporting 503 is right; a 500 from /readyz is not.
                warnings.append(f"the job queue could not be read: {error.__class__.__name__}")

        if not database:
            warnings.append("the database is not reachable")
        elif not schema.at_head:
            warnings.append(schema.describe())
        if not self.worker_running:
            warnings.append(
                "no job worker is running in this process; runs will not progress unless a "
                "worker runs elsewhere"
            )
        if stale:
            warnings.append(f"{stale} job lease(s) have expired: a worker stopped mid-job")

        return Readiness(
            database=database,
            schema=schema,
            queue_readable=queue_readable,
            job_worker=self.worker_running,
            stale_leases=stale,
            warnings=tuple(warnings),
        )

    async def aclose(self) -> None:
        await self.engine.dispose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()


def build_container(settings: Settings | None = None) -> Container:
    """Wire the process.

    Takes ``settings`` so a test can build a container without the environment;
    defaults to reading it, which is the only place that happens outside
    ``config.py`` itself.
    """
    resolved = settings or Settings()
    configure_logging(
        level=resolved.observability.log_level,
        log_format=resolved.observability.log_format,
    )
    logger = get_logger(__name__)

    engine = create_engine(resolved.database)
    session_factory = create_session_factory(engine)
    clock = SystemClock()

    container = Container(
        settings=resolved,
        engine=engine,
        session_factory=session_factory,
        jobs=SqlJobQueue(session_factory),
        metrics=build_metrics(enabled=resolved.observability.metrics_enabled),
        clock=clock,
        ids=PrefixedIdGenerator(),
        rate_limiter=TokenBucketRateLimiter(
            requests_per_second=resolved.retrieval.requests_per_second_per_host,
            clock=clock,
        ),
        ssrf=SsrfGuard(allow_private=resolved.retrieval.allow_private_addresses),
        policy=RobotsOnlyPolicy(
            max_redirects=resolved.retrieval.max_redirects,
            allow_archives=resolved.history.enabled,
        ),
    )

    for warning in resolved.startup_warnings():
        logger.warning("startup_warning", warning=warning)

    return container
