# Benchmarks (Stage 10)

Numbers here are measured, never estimated. Every result is a **fixture** result: the harness
reaches only its own loopback fleet, and nothing in it makes a live request.

```powershell
./tasks.ps1 bench                                # = uv run python -m benchmarks smoke
uv run python -m benchmarks smoke --origins 10 --evidence-dir var/bench
uv run python -m benchmarks nocrawl --report docs/reports/NO_CRAWL_VALIDATION.md   # §11.3 (P2)
uv run python -m benchmarks security --report docs/reports/SECURITY_SUMMARY.md     # §11.5 (P3)
uv run python -m benchmarks cloudflare --report docs/reports/CLOUDFLARE_VALIDATION.md   # §11.2 (P4)
```

`make bench` runs the same thing on a host with `make` (unverified on the Windows host this was
written on).

## What exists (Stage 10 P1)

| Module | What it does |
|---|---|
| `fleet.py` | One asyncio process serving each origin on its own loopback address (`127.0.1.1` upward), and writing a manifest of the exact `(address, port)` pairs |
| `isolation.py` | `FixtureOnlyGuard` (allows only manifest pairs), `BenchmarkContainer` (puts that guard on every request path), and the settings and input checks |
| `memory.py` | The platform's process tree in a Windows Job Object: `TotalProcesses`, `PeakWorkingSetSize`, CPU time. Tree peak RSS is stated only for a one-process tree; otherwise NOT MEASURED |
| `timing.py` | Nearest-rank median and p95 (primary); p99 labelled exploratory and low-confidence |
| `results.py` | Evidence directory, host metadata, JSON Lines; fixture results only |
| `run_platform.py` | The platform under test as its own process: `AnalyseRun` through `BenchmarkContainer` |
| `smoke.py`, `__main__.py` | The smoke benchmark and the `bench` command |
| `nocrawl.py` | The §11.3 no-crawling report (P2): runs `-m nocrawl` and `-m "nocrawl and browser"` with the test-only plugin `tests/fixtures/request_log.py`, and summarises every fixture server's request log |
| `security.py` | The §11.5 security summary (P3): security tests with JUnit output, each §7.3.1/§8 class mapped to its tests, bandit, and the committed output of the one approved online `pip-audit` run (it never runs pip-audit itself) |
| `cloudflare.py`, `corpus/diagnostics/` | The §11.2 validation (P4): an 85-sample synthetic labelled corpus fixed by `MANIFEST.json` (SHA-256 per sample; a changed sample or label is refused), the production classifiers over it offline, and the full ladder over the same samples served by the fleet in `canned` mode, with a `drop` member as the positive control for escalation |

The smoke benchmark proves that the harness works and that its safeguards hold. **It is not a
performance figure.** The adapter benchmark (P5) and the performance benchmark (P6) come in their
own phases.

## Where the evidence goes

`var/bench/<UTC time>-<name>/` (git-ignored) holds:
- `summary.json`: the command, commit, host, checks and memory report;
- `fleet_manifest.json`;
- `fleet_requests.jsonl`: every request the fleet saw;
- `memory_samples.jsonl`: the 100 ms timeline, which is not a peak;
- `platform_result.json`;
- the platform's and the fleet's stdout and stderr.

## The rules

- [ADR 0026](../docs/adr/0026-benchmark-harness-isolation-and-memory.md)
- `docs/STAGE_10_BENCHMARK_PLAN.md` §N (isolation) and §M (memory)

**Summary:**
- `allow_private_addresses` is never used.
- Production SSRF code is unchanged.
- The §8 500 MB target is judged only on a one-process tree's OS-tracked peak RSS, otherwise
  NOT MEASURED.
- No live run without approvals A1a–A1c.
