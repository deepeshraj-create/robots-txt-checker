"""Latency statistics, as approved under A6 (P0 correction 1).

Median and p95 are the primary statistics. p99 is computed because §11.1 names
it, but it is always labelled **exploratory, low-confidence** with the sample
count beside it: with about 130 to 260 samples only one to three observations
lie above it, so it is not presented as reliable.

Percentiles use the nearest-rank method on the sorted sample: the value at rank
``ceil(q/100 * n)``. No interpolation, so every reported figure is an observed
value.
"""

from __future__ import annotations

import math
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

__all__ = ["P99_LABEL", "LatencySummary", "Stopwatch", "nearest_rank", "summarise"]

P99_LABEL: Final = "exploratory, low-confidence"
MAX_PERCENTILE: Final = 100.0


def nearest_rank(values: Sequence[float], q: float) -> float:
    """The nearest-rank ``q``-th percentile (0 < q <= 100) of ``values``."""
    if not values:
        msg = "no values"
        raise ValueError(msg)
    if not 0 < q <= MAX_PERCENTILE:
        msg = "q must be in (0, 100]"
        raise ValueError(msg)
    ordered = sorted(values)
    rank = math.ceil(q / 100 * len(ordered))
    return ordered[max(rank, 1) - 1]


@dataclass(frozen=True, slots=True)
class LatencySummary:
    n: int
    median_seconds: float
    p95_seconds: float
    p99_seconds: float
    p99_label: str
    observations_above_p95: int
    observations_above_p99: int

    def as_dict(self) -> dict[str, object]:
        return {
            "n": self.n,
            "primary": {"median_seconds": self.median_seconds, "p95_seconds": self.p95_seconds},
            "p99_seconds": self.p99_seconds,
            "p99_label": self.p99_label,
            "observations_above_p95": self.observations_above_p95,
            "observations_above_p99": self.observations_above_p99,
            "method": "nearest-rank on the sorted sample; no interpolation",
        }


def summarise(values: Sequence[float]) -> LatencySummary:
    """Median and p95 (primary), and p99 labelled exploratory."""
    p95 = nearest_rank(values, 95)
    p99 = nearest_rank(values, 99)
    return LatencySummary(
        n=len(values),
        median_seconds=nearest_rank(values, 50),
        p95_seconds=p95,
        p99_seconds=p99,
        p99_label=f"{P99_LABEL} (n={len(values)})",
        observations_above_p95=sum(1 for v in values if v > p95),
        observations_above_p99=sum(1 for v in values if v > p99),
    )


class Stopwatch:
    """A monotonic interval timer (``perf_counter_ns``)."""

    def __init__(self) -> None:
        self._start = time.perf_counter_ns()

    @property
    def seconds(self) -> float:
        return (time.perf_counter_ns() - self._start) / 1e9
