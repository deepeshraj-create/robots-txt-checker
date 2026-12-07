# ADR 0026: The benchmark harness, its network isolation and its memory measurement

- **Status:** implemented in Stage 10 P1 on 2026-12-07; **accepted by the user on 2026-12-07** with
  the documented limitations (`Makefile` execution and Linux memory UNVERIFIED; browser tree RSS
  NOT MEASURED).
- **Authorised by:** the user's conditional approval of Stage 10 (test and tooling only) and of
  the revised P0 decision register on 2026-12-07. The register is
  `docs/STAGE_10_READINESS_REPORT.md` §13: A6, A8, A9, A11 option (c), O3–O6.
- **Plans:** `docs/STAGE_10_BENCHMARK_PLAN.md` §N (isolation) and §M (memory);
  `docs/STAGE_10_EXECUTION_PLAN.md` P1.
- **Scope:** `benchmarks/` and `tests/benchmarks/` only. **No file under `src/` changed**, no
  migration, and no dependency.

## Context

§11 asks for reports "generated from actual runs" by "a real harness, not estimates". §8 sets two
targets:
- "1,000 origins via HTTP adapter in under 5 minutes … at default politeness limits";
- "peak RSS under 500 MB without browsers".

Building that harness raised three problems.

1. **A benchmark must reach its fixtures and nothing else.** The production switch
   `retrieval.allow_private_addresses` would open all of `127.0.0.0/8` and RFC 1918, on every port
   from 1024 up (`ssrf.py` `_is_local_fixture_range`, `UNPRIVILEGED_PORT_FLOOR`). That is far
   wider than a fleet of known endpoints needs.
2. **The rate limiter is keyed by host name, not port.** So 1,000 fixture origins on one address
   would be one host at one request per second, and the §8 target could not be met by
   construction.
3. **"Peak RSS" must be a real RSS figure.** P0 correction 2: no other memory measure may be
   substituted, and a process-tree figure must be defensible or reported NOT MEASURED. On Windows
   the venv's `python.exe` is a launcher, which makes this sharper (see §3 below).

## Decision

### 1. A fleet on distinct loopback addresses, with a manifest (`benchmarks/fleet.py`)

- One asyncio process serves every origin. Each origin has its own loopback address, starting at
  `127.0.1.1` (`127.0.0.1` is never used), and its own ephemeral port.
- Each origin is a separate host to the rate limiter, so default politeness applies per origin.
- The fleet writes a **manifest**: the exact `(address, port)` pairs it is listening on.
  - It is produced by the fleet, never by benchmark input.
  - It validates itself: canonical IPv4 loopback only; ports 1024–65535 only; no duplicates.
- Every request is logged with the address and port it arrived on.
- The fleet answers only `GET` or `HEAD /robots.txt`. Anything else gets 404, and is still
  logged.

### 2. `FixtureOnlyGuard` and `BenchmarkContainer` (`benchmarks/isolation.py`)

**`FixtureOnlyGuard`** subclasses the production `SsrfGuard` and keeps its interface.
- It refuses, and records the refusal as a decision, any host that is not a canonical IP literal
  listed in the manifest with exactly that port. That covers:
  - other loopback addresses and ports;
  - RFC 1918, CGNAT and metadata addresses;
  - IPv6 and IPv4-mapped forms;
  - integer, hex, octal and short spellings of a listed address;
  - every hostname. It never resolves a name.
- Only then does it run the production `classify_address` as a second check.
- It refuses `allow_private=True` and any resolver.

**`BenchmarkContainer`** subclasses the production `Container` and overrides `ssrf_guard()`.
- That reaches every request path, because every adapter, and the probe, takes its guard from
  that method (`ssrf_factory=self.ssrf_guard`, `SocketNetworkProbe(guard=self.ssrf_guard())`).
- `build_benchmark_container` builds it from the production `build_container`, replacing only
  the guard.
- `create_app(container=…)` accepts it, so the queued path runs under the same guard.

**`check_benchmark_settings`** refuses any configuration that reaches outside the fleet without a
guard:
- `allow_private_addresses` on;
- third-party discovery evidence on;
- archive history on;
- an HTTP IP-intelligence provider;
- `environment=production`.

**`check_input_origins`** refuses, before submission, any input origin that is not in the
manifest.

**The CLI binary** builds its own container, so it is not used against the fleet. The
synchronous path runs `AnalyseRun` in a child process (`benchmarks/run_platform.py`), called as
the CLI calls it.

**The guarantee is tested** (`tests/benchmarks/test_isolation.py`, 71 tests):
- the guard against every address class in the plan;
- the wiring of all four adapters, the probe and `all_adapters()`;
- an AST check that `SsrfGuard(...)` is built only in `Container.ssrf_guard()` and
  `build_container`, and that every `ssrf_factory` is `self.ssrf_guard`. If a new request path
  builds its own guard, that test fails, and the benchmark stops for a separate production
  proposal (A12);
- real runs on both paths against a fleet that redirects to `127.0.0.1:9` and to
  `169.254.169.254`. Both hops are refused by this guard (`SsrfBlockedError`, the manifest
  reason), and the fleet logs only manifest pairs and `/robots.txt`;
- the probe reaches a manifest pair and nothing else.

### 3. Peak RSS of the process tree, from the OS (`benchmarks/memory.py`)

**What is measured.**
- On Windows, the platform's RSS is the process **working set**. Its peak is
  `PeakWorkingSetSize`, which the OS tracks continuously, not by sampling.
- A tree's peak RSS is stated only when the tree was **one process for the whole run**. That is
  established by the OS, not by sampling: the platform runs in a **Job Object**, breakaway
  disallowed, and `JOBOBJECT_BASIC_ACCOUNTING_INFORMATION.TotalProcesses` counts every process
  ever in it.
- With two or more processes the tree's peak RSS is **NOT MEASURED**. Summed working sets,
  summed per-process peaks and the job's commit peak are reported under their own names and
  decide nothing.

**The handshake.**
- The child waits for a `go` line on stdin and does nothing else until it is in the job.
- The job kills what is left when the harness closes it.

**The interpreter.**
- Found by experiment on this host: the venv's `python.exe` is a launcher.
  - Started directly, the job counts **2** processes.
  - A handle to it reads the launcher's own ~4.7 MB while the real interpreter holds ~90 MB.
  - That is the parent-only figure P0 forbids.
- `platform_interpreter()` therefore starts the **base** interpreter with `__PYVENV_LAUNCHER__`
  set to the venv's `python.exe`, which is the variable CPython's own venv launcher sets.
  - The job then counts **1** process.
  - The child still runs in the venv, and the harness checks its `sys.prefix`.
  - `test_the_venv_launcher_would_make_a_two_process_tree` keeps the finding.
- `PeakWorkingSetSize` **can** be read after the process exits, through a handle kept open. This
  was established in P1, on this host.

**Reported alongside, under their own names:**
- the job's CPU time (user and kernel);
- `PeakJobMemoryUsed`, labelled "commit, not RSS";
- per-process peaks, never summed;
- a 100 ms timeline (A8), labelled "not a peak and not a bound".

**Linux is designed but not implemented.** The design is a cgroup v2 group, a kernel count of
processes ever in it, and `VmHWM`. Off Windows, the harness reports the tree peak RSS as NOT
MEASURED.

### 4. Statistics, evidence and the `bench` command

- **Latency** (`benchmarks/timing.py`): nearest-rank median and p95 are the primary statistics.
  p99 is always labelled "exploratory, low-confidence (n=…)", per A6 correction 1.
- **Evidence** (`benchmarks/results.py`):
  - each run writes to `var/bench/<UTC>-<name>/` (git-ignored), with the command, commit,
    working-tree state, date, host and package versions, plus raw JSON Lines;
  - the result class is always `fixture`, and the writer refuses any other.
- **Commands:** `python -m benchmarks smoke` is `bench`. The ten §12 commands are in `tasks.ps1`
  and a new `Makefile` (A11 option (c)), and `tests/benchmarks/test_task_parity.py` keeps the two
  in step.

## Consequences

- The benchmark cannot reach anything but its fleet without failing a test first.
- Production SSRF code, settings and defaults are unchanged. `RetrievalSettings()` still has
  `allow_private_addresses == False`, and the production guard still refuses the fleet's
  addresses (tested).
- A §8 memory pass can only come from `TotalProcesses == 1` and a real `PeakWorkingSetSize`.
- Browser runs, which are always more than one process, have no tree peak RSS. B1 reports
  per-process peaks instead.
- `__PYVENV_LAUNCHER__` is a CPython implementation detail. If a future CPython stops honouring
  it, the child's `sys.prefix` check fails, or the job counts two processes and the figure
  becomes NOT MEASURED. Either way, it never becomes a wrong number.
- Running the `Makefile` is **UNVERIFIED**: `make` is not installed here.
- The synchronous figure comes from `AnalyseRun` in a child process, not from the CLI binary.

## Options not taken

- **`allow_private_addresses=true` for the benchmark:** too broad (see Context).
- **Making `SsrfGuard` configurable in production with an allow-list:** a production change. Not
  needed, because the container's factory is already the single injection point.
- **`psutil`:** a new dependency, and approval A8 excludes it. It would also not solve the
  multi-process problem.
- **Sampled RSS, or a sum of working sets, as "the" figure:** not a defensible peak RSS (P0
  correction 2).
- **One loopback address with many ports:** defeated by the host-keyed rate limiter.
