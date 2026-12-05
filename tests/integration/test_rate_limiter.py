"""The per-host limiter, under real ``asyncio`` concurrency and a fake clock.

CF-21: the legacy ``DomainScheduler`` promised a per-host concurrency cap,
cancellation and stop conditions. Here the promise is split between two
places on purpose. ``TokenBucketRateLimiter`` owns spacing (a floor between
request starts), ``Retry-After``, the circuit breaker and the in-flight cap;
the escalation rule in ``domain/status.py`` owns "stop after a refusal". These
tests are about the first half, and nothing in them sleeps on the wall clock:
``FakeClock.sleep`` advances time instead of waiting.

R-13: the legacy system had two independent schedulers, so its real outbound
rate was their sum. The second half of this file proves there is one limiter
here, both by wiring and by construction site.
"""

from __future__ import annotations

import ast
import asyncio
import itertools
from datetime import timedelta
from pathlib import Path

import pytest

from robots_intel.application.ports.system import RateLimiter
from robots_intel.config import Settings
from robots_intel.infrastructure.system import TokenBucketRateLimiter
from robots_intel.interfaces.composition import build_container
from tests.conftest import FakeClock

SRC = Path(__file__).resolve().parents[2] / "src" / "robots_intel"


class GatedClock(FakeClock):
    """A fake clock whose ``sleep`` blocks until the test opens the gate.

    ``FakeClock.sleep`` returns without yielding, which is right for spacing
    tests and useless for cancellation: a waiter has to be *parked* inside
    ``acquire`` for a cancellation to land there.
    """

    def __init__(self) -> None:
        super().__init__()
        self.gate = asyncio.Event()
        self.sleeping = asyncio.Event()

    async def sleep(self, seconds: float) -> None:
        self.sleeping.set()
        await self.gate.wait()
        await super().sleep(seconds)


def limiter(clock: FakeClock, **overrides: float) -> TokenBucketRateLimiter:
    return TokenBucketRateLimiter(clock=clock, **overrides)  # type: ignore[arg-type]


def elapsed(clock: FakeClock, start: float) -> float:
    return clock.now().timestamp() - start


# --------------------------------------------------------------------------- #
# Spacing


async def test_cf_21_concurrent_acquires_on_one_host_are_serialised_and_spaced() -> None:
    """CF-21: ten simultaneous callers on one host start one interval apart."""
    clock = FakeClock()
    bucket = limiter(clock)
    start = clock.now().timestamp()
    starts: list[float] = []

    async def one() -> None:
        await bucket.acquire("example.com")
        starts.append(elapsed(clock, start))

    await asyncio.gather(*(one() for _ in range(10)))

    assert starts == pytest.approx([float(i) for i in range(10)])
    gaps = [later - earlier for earlier, later in itertools.pairwise(starts)]
    assert all(gap >= bucket.interval - 1e-9 for gap in gaps)


async def test_cf_21_different_hosts_do_not_wait_for_each_other() -> None:
    clock = FakeClock()
    bucket = limiter(clock)

    await asyncio.gather(*(bucket.acquire(f"host{i}.example") for i in range(20)))

    assert clock.slept == []


async def test_cf_21_the_interval_follows_the_configured_rate() -> None:
    clock = FakeClock()
    bucket = limiter(clock, requests_per_second=0.25)

    await bucket.acquire("example.com")
    await bucket.acquire("example.com")

    assert clock.slept == [pytest.approx(4.0)]


async def test_cf_21_the_interval_is_a_floor_and_is_never_jittered_downward() -> None:
    """CF-21: jitter belongs to ``backoff_delay`` (CF-20), not to the limiter.

    "Add jitter to the limiter" is the obvious-looking change that would break
    the promise of at most one request per second per host: any downward
    jitter on the floor is a request sooner than the floor. So across many
    repetitions every wait is exactly the interval, never less.
    """
    clock = FakeClock()
    bucket = limiter(clock)

    for _ in range(50):
        await bucket.acquire("example.com")

    assert len(clock.slept) == 49
    assert min(clock.slept) == pytest.approx(bucket.interval)
    assert max(clock.slept) == pytest.approx(bucket.interval)


async def test_cf_21_time_already_spent_counts_toward_the_interval() -> None:
    clock = FakeClock()
    bucket = limiter(clock)

    await bucket.acquire("example.com")
    clock.advance(0.75)
    await bucket.acquire("example.com")
    clock.advance(5.0)
    await bucket.acquire("example.com")

    assert clock.slept == [pytest.approx(0.25)]


# --------------------------------------------------------------------------- #
# Retry-After


async def test_cf_21_retry_after_holds_the_host_off() -> None:
    clock = FakeClock()
    bucket = limiter(clock)

    await bucket.acquire("example.com")
    bucket.note_retry_after("example.com", 30.0)
    await bucket.acquire("example.com")
    await bucket.acquire("other.example")

    assert clock.slept == [pytest.approx(30.0)]


async def test_cf_21_retry_after_is_bounded_so_a_header_cannot_stall_a_run() -> None:
    """A hostile or mistaken ``Retry-After: 99999999`` waits the bound, not a year."""
    clock = FakeClock()
    bucket = limiter(clock)

    bucket.note_retry_after("example.com", 99_999_999.0)
    await bucket.acquire("example.com")

    assert clock.slept == [pytest.approx(bucket.max_retry_after_seconds)]
    assert bucket.max_retry_after_seconds == 300.0


async def test_cf_21_a_negative_retry_after_never_shortens_the_interval() -> None:
    clock = FakeClock()
    bucket = limiter(clock)

    await bucket.acquire("example.com")
    bucket.note_retry_after("example.com", -50.0)
    await bucket.acquire("example.com")

    assert clock.slept == [pytest.approx(bucket.interval)]


async def test_cf_21_a_shorter_retry_after_does_not_cut_a_longer_hold() -> None:
    clock = FakeClock()
    bucket = limiter(clock)

    bucket.note_retry_after("example.com", 120.0)
    bucket.note_retry_after("example.com", 5.0)
    await bucket.acquire("example.com")

    assert clock.slept == [pytest.approx(120.0)]


# --------------------------------------------------------------------------- #
# The circuit breaker


def test_cf_21_the_breaker_trips_at_the_threshold_and_not_before() -> None:
    clock = FakeClock()
    bucket = limiter(clock)

    for _ in range(bucket.failure_threshold - 1):
        bucket.note_failure("example.com")
    assert not bucket.is_tripped("example.com")

    bucket.note_failure("example.com")
    assert bucket.is_tripped("example.com")
    assert not bucket.is_tripped("other.example")


def test_cf_21_the_breaker_recovers_after_its_window() -> None:
    clock = FakeClock()
    bucket = limiter(clock)
    for _ in range(bucket.failure_threshold):
        bucket.note_failure("example.com")

    clock.advance(bucket.breaker_seconds - 1)
    assert bucket.is_tripped("example.com")

    clock.advance(1)
    assert not bucket.is_tripped("example.com")

    # Recovery resets the count: one more failure does not re-trip it.
    bucket.note_failure("example.com")
    assert not bucket.is_tripped("example.com")


def test_cf_21_a_success_resets_the_breaker() -> None:
    clock = FakeClock()
    bucket = limiter(clock)
    for _ in range(bucket.failure_threshold):
        bucket.note_failure("example.com")

    bucket.note_success("example.com")

    assert not bucket.is_tripped("example.com")


# --------------------------------------------------------------------------- #
# Cancellation


async def test_cf_21_cancelling_a_sleeping_acquire_releases_the_host() -> None:
    """CF-21: the behaviour most likely to be broken, so it is checked.

    A caller cancelled *while sleeping inside the lock* must release the lock,
    or every later request to that host would wait forever.
    """
    clock = GatedClock()
    bucket = limiter(clock)
    await bucket.acquire("example.com")  # first is free; the next must wait

    parked = asyncio.create_task(bucket.acquire("example.com"))
    await clock.sleeping.wait()
    parked.cancel()
    with pytest.raises(asyncio.CancelledError):
        await parked

    clock.gate.set()
    await asyncio.wait_for(bucket.acquire("example.com"), timeout=5)


async def test_cf_21_cancelling_a_queued_acquire_does_not_block_the_queue() -> None:
    """A caller cancelled while *queued behind the lock* is simply removed."""
    clock = GatedClock()
    bucket = limiter(clock)
    await bucket.acquire("example.com")

    holder = asyncio.create_task(bucket.acquire("example.com"))
    await clock.sleeping.wait()
    queued = asyncio.create_task(bucket.acquire("example.com"))
    behind = asyncio.create_task(bucket.acquire("example.com"))
    await asyncio.sleep(0)
    queued.cancel()

    clock.gate.set()
    await asyncio.wait_for(asyncio.gather(holder, behind), timeout=5)
    assert queued.cancelled()


async def test_cf_21_a_cancelled_acquire_does_not_consume_a_slot_in_time() -> None:
    """Cancelled before its turn, a caller must not push the next one back."""
    clock = GatedClock()
    bucket = limiter(clock)
    await bucket.acquire("example.com")
    t0 = clock.now().timestamp()

    parked = asyncio.create_task(bucket.acquire("example.com"))
    await clock.sleeping.wait()
    parked.cancel()
    with pytest.raises(asyncio.CancelledError):
        await parked

    clock.gate.set()
    await bucket.acquire("example.com")
    assert elapsed(clock, t0) == pytest.approx(bucket.interval)


# --------------------------------------------------------------------------- #
# In-flight cap


async def test_cf_21_the_in_flight_cap_holds_per_host() -> None:
    """CF-21: no more than ``max_in_flight_per_host`` requests open on one host.

    Spacing alone is not a concurrency cap: a five-second response and a
    one-second interval would put five requests on the host at once.
    """
    bucket = limiter(FakeClock())
    open_now = 0
    peak = 0

    async def request(host: str) -> None:
        nonlocal open_now, peak
        async with bucket.hold(host):
            open_now += 1
            peak = max(peak, open_now)
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            open_now -= 1

    await asyncio.gather(*(request("example.com") for _ in range(8)))

    assert bucket.max_in_flight_per_host == 1
    assert peak == 1


async def test_cf_21_the_in_flight_cap_is_per_host_not_global() -> None:
    bucket = limiter(FakeClock())
    entered = asyncio.Event()
    release = asyncio.Event()

    async def hold_a() -> None:
        async with bucket.hold("a.example"):
            entered.set()
            await release.wait()

    task = asyncio.create_task(hold_a())
    await entered.wait()
    async with bucket.hold("b.example"):
        pass  # does not wait behind a.example
    release.set()
    await task


async def test_cf_21_cancelling_a_held_request_releases_its_slot() -> None:
    bucket = limiter(FakeClock())
    entered = asyncio.Event()

    async def hang() -> None:
        async with bucket.hold("example.com"):
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(hang())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    async with asyncio.timeout(5), bucket.hold("example.com"):
        pass


def test_cf_21_an_in_flight_cap_below_one_is_refused() -> None:
    with pytest.raises(ValueError, match="max_in_flight_per_host"):
        TokenBucketRateLimiter(max_in_flight_per_host=0)


def test_cf_21_a_rate_that_is_not_positive_is_refused() -> None:
    with pytest.raises(ValueError, match="requests_per_second"):
        TokenBucketRateLimiter(requests_per_second=0)


# --------------------------------------------------------------------------- #
# R-13: one limiter


def test_the_limiter_satisfies_the_port() -> None:
    assert isinstance(TokenBucketRateLimiter(), RateLimiter)


async def test_r_13_every_rung_of_the_ladder_shares_the_containers_limiter(
    local_settings: Settings,
) -> None:
    """R-13: every adapter the ladder can return holds the one limiter.

    All four rungs are enabled. Building them launches nothing — browsers
    start lazily — so this runs without Chromium or Camoufox installed.
    """
    retrieval = local_settings.retrieval.model_copy(
        update={"enable_curl_cffi": True, "enable_playwright": True, "enable_camoufox": True}
    )
    container = build_container(local_settings.model_copy(update={"retrieval": retrieval}))
    try:
        ladder = container.retrieval_ladder()
        rungs = ladder.adapters
        assert len(rungs) == 4
        for adapter in rungs:
            assert getattr(adapter, "rate_limiter", None) is container.rate_limiter, adapter.name
        assert container.analyse_run().analyse_origin.rate_limiter is container.rate_limiter
    finally:
        await container.aclose()


def test_r_13_the_limiter_is_constructed_in_exactly_one_place() -> None:
    """R-13: the legacy defect was two construction sites, so test those.

    A wiring test proves today's container shares one instance; it does not
    stop a second ``TokenBucketRateLimiter(...)`` appearing in an adapter
    tomorrow. This scan does.
    """
    sites: list[str] = []
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "TokenBucketRateLimiter"
            ):
                sites.append(path.relative_to(SRC).as_posix())

    assert sites == ["interfaces/composition.py"]


def test_the_limiter_clock_is_the_port_not_the_system_clock() -> None:
    """A limiter typed to ``SystemClock`` could not be driven by a test clock."""
    clock = FakeClock()
    bucket = TokenBucketRateLimiter(clock=clock)
    before = bucket._monotonic()
    clock.advance(10)
    assert bucket._monotonic() - before == pytest.approx(10.0)
    assert timedelta(seconds=bucket.interval) == timedelta(seconds=1)
