"""Stage 10 benchmark harness: test and tooling only.

Nothing here is imported by ``src/``. The harness reaches only its own fixture
fleet on loopback (``fleet.py``), through a guard that accepts exactly the
fleet's ``(address, port)`` pairs (``isolation.py``), and measures the
platform's process tree with the operating system's own accounting
(``memory.py``). See ``docs/adr/0026-benchmark-harness-isolation-and-memory.md``
and ``docs/STAGE_10_BENCHMARK_PLAN.md`` §N and §M.
"""
