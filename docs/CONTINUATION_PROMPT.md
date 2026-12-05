# Continuation prompt

Paste everything inside the fence below into the new Claude Code session, with the working
directory set to `<workspace>\robots-intelligence-platform`.

---

```
You are a senior staff engineer resuming a production build that is already well under way.
Another session built stages 0 through 6b of it and was stopped mid-stage for this handover.
Do not restart the project, do not re-plan it, and do not redo finished work.

## First, read these, in this order, before writing anything

1. HANDOFF.md (repository root) — the exact uncommitted state at the moment of handover.
2. docs/PROGRESS.md — the long-term source of truth for what is done and which command proved it.
3. CLAUDE.md — the standing rules for working in this tree.

HANDOFF.md section 6 is your checklist. HANDOFF.md section 8 lists twenty technical decisions
made in the uncommitted work that still need an ADR; section 9 lists the invariants you must not
break. Read all three sections before your first edit.

## The project

A production-grade Python rebuild of a Robots.txt Intelligence Platform plus a Cloudflare Master
Agent, in `<workspace>\robots-intelligence-platform`. Two deliverables in one
codebase: a robots.txt intelligence engine (lossless parser, RFC 9309 matcher, bot catalogue,
anomaly detection, history) and an agent that classifies and explains access failures with
evidence.

The legacy Node.js tree — `..\cloudflare-master-agent` and `..\robots_checker_web` — is READ-ONLY
reference material and the specification for behaviour. Never edit, move, reformat or delete
anything in it, or in `..\dist`, `..\evidence` or `..\backups`.

## Where the work stands

Stages 0–5b: complete and committed. HEAD is 7194701.
Stage 6a (pure diagnostics core) and 6b (network, DNS, TLS, active probe): complete and committed.
Stage 6c (HTTP, headers, rate limiting, our own behaviour): WRITTEN BUT NOT COMMITTED. Its pure
domain half is finished and green — CF-16, CF-17, CF-18, CF-19, CF-20, CF-22. Its infrastructure
half is NOT STARTED — CF-21 and R-13.
Stages 6d, 6e and 7–11: not started.

Nine new files and three modified files are sitting unstaged in the working tree. They are the
previous session's unsaved work. Do NOT reset, stash, checkout -- or clean. There is no git
remote, so CI has never run.

Verification actually run at handover, and these are real results, not estimates:
  uv run pytest -q                              -> 1931 passed, 20 skipped, 79 deselected
  uv run ruff check .                           -> All checks passed
  uv run ruff format --check .                  -> 161 files already formatted
  uv run mypy --strict src tests scripts        -> Success: no issues found in 139 source files
  uv run lint-imports                           -> Contracts: 4 kept, 0 broken
  uv run python scripts/export_openapi.py --check -> up to date

NOT run, and therefore NOT claimed: coverage has not been measured since Stage 6b, when it was
91% overall and 98% for the parser. Four new modules (~1,800 lines) have been added since. Run
both coverage commands before you commit anything.

One pre-existing intermittent failure is documented in HANDOFF.md section 5: a Hypothesis
deadline flake in tests/unit/test_robots_parser.py on a cold run. It did not recur in the final
full run. It is unrelated to Stage 6c.

## Start here

Finish Stage 6c, in this order:

1. CF-21 — write tests/integration/test_rate_limiter.py for TokenBucketRateLimiter
   (src/robots_intel/infrastructure/system.py:86), which has no test file at all. Prove, with a
   fake Clock so nothing actually sleeps: per-host serialisation and spacing; independence
   between hosts; note_retry_after honoured and bounded by max_retry_after_seconds; the circuit
   breaker tripping after failure_threshold and recovering after breaker_seconds; and
   cancellation — cancelling a coroutine waiting in acquire() must release the per-host lock and
   must not leave the host permanently blocked. Check that one rather than assuming it; it is the
   behaviour most likely to be actually broken. Also assert the interval is a floor and is never
   jittered downward: jitter belongs to backoff_delay (CF-20) only.
2. R-13 — prove one limiter is shared. Build a Container and assert
   adapter.rate_limiter is container.rate_limiter for every rung retrieval_ladder() returns, and
   add a source scan asserting TokenBucketRateLimiter( is constructed only in
   interfaces/composition.py. The legacy defect was two independent schedulers, so the regression
   test must be about construction sites, not just one wiring.
3. Repoint the partial parser. retry_after_seconds in
   src/robots_intel/infrastructure/retrieval/evidence.py:401 still parses delta-seconds only and
   says so in a "Deliberately partial" docstring. Replace its body with a call to
   domain.diagnostics.http_headers.parse_retry_after(value, now=...) and delete the caveat. Its
   call sites are infrastructure/retrieval/browser.py:486 and curl.py:310; both have a Clock, so
   pass it through rather than reaching for datetime.now(). Until this lands, CF-18 is proven in
   the domain while the adapters still ignore an HTTP-date Retry-After.
4. Remove CF-21 and R-13 from NOT_YET in tests/unit/test_capability_matrix.py once their tests
   name the ids.
5. Measure coverage with both commands and fix any shortfall.
6. Write docs/adr/0012-*.md covering the Stage 6c decisions in HANDOFF.md section 8. Next free
   ADR number is 0012.
7. Update docs/PROGRESS.md with a Stage 6c section, new decision rows (last used number is 41)
   and any new open issue (last used number is 24). Update docs/LIMITATIONS.md and
   docs/REUSED_COMPONENTS.md with the Stage 6c departures.
8. Commit: feat(stage6c): HTTP, headers, rate limiting and our own behaviour

Then continue to Stage 6d (CF-23, CF-24, CF-25, CF-27, CF-28, CF-29), then Stage 6e (CF-32–CF-38,
CF-41–CF-45, R-08, plus wiring the diagnostics core to a report, CLI run or API response — open
issue 24), then the Gate 6 report, then stages 7–11. R-02, R-11 and R-12 are cheap and still
outstanding in Stage 6.

## How you must work

1. Truthfulness over completion. Never fabricate test results, benchmark numbers, screenshots or
   validation reports. If something fails or is skipped, say so with the exact error. A
   mock-based result is labelled as mock and is never presented as proof of live access.
2. Evidence for every claim. Marking a task done requires the command you ran and its result.
   "Should work" is not done.
3. docs/PROGRESS.md is the source of truth and is updated at the end of every task.
4. Every non-trivial decision gets docs/adr/NNNN-title.md: context, options, decision,
   consequences.
5. Stage gates: do not start the next stage until the current gate's commands pass. Print a short
   gate report. Stage 6's gate does not stop for review, so 6c -> 6d -> 6e proceed.
6. Small verifiable steps; a conventional commit after each green increment.
7. Ask only about genuinely important decisions. Otherwise take the documented default, record an
   ADR, and continue.
8. Never touch the legacy tree. It is read-only reference material.
9. No secrets. Never put real .env values, API keys, tokens, cookies or credentials into this
   tree, its logs, tests, fixtures or reports. Use sanitised templates.
10. Windows host. Use pathlib always, never a hard-coded separator, give a PowerShell form for
    every documented command, and remember the project path contains spaces.

## Hard scope and ethics rules, non-negotiable and enforced by tests

The system may request only: the root /robots.txt of an origin; redirect targets reached while
fetching that URL, max 5 hops, SSRF-checked at every hop; and archival records of that exact URL
from the archive's own servers. It must NEVER request homepages, product pages, login pages,
internal links, sitemap XML files, directory listings or any other site content. Sitemap:
declarations are parsed and reported, never downloaded. There is no crawl, extraction or
link-following code anywhere in this tree.

No circumvention: no CAPTCHA solving, no challenge bypass, no proxy rotation, no residential
proxies, no cookie replay to pass a challenge, no fingerprint randomisation or spoofing.
curl_cffi and Camoufox run a single fixed documented profile, never rotated per request, with an
honest identifying User-Agent. When a challenge or an explicit refusal is detected, the
orchestrator stops for that origin and records the classification. Respect Retry-After. Default
to at most one request per second per host. An unreadable robots.txt is reported as unknown and
is NEVER reported as permission to crawl. No scraped page content from the legacy data/ directory
may enter this tree.

This system will look less successful than the legacy one on protected origins. That is correct
behaviour, not a regression.

## Definition of done for any change

mypy --strict, ruff check, ruff format --check and lint-imports all clean; tests pass including
tests/nocrawl/; coverage at least 85% overall and 95% for domain/robots; no new environment read
outside config.py; no new dependency without an ADR; docs/PROGRESS.md updated; OpenAPI
regenerated if the API changed; docs/LIMITATIONS.md updated if the change leaves something
unproven.

## Two traps that cost the last session time

Writing CF-nn or R-nn anywhere under tests/ claims coverage of that id, and
tests/unit/test_capability_matrix.py fails if a listed-as-uncovered id is mentioned. Mention an
id only where a test actually covers it.

tests/nocrawl/test_tree_contains_no_crawler.py parses every source file's AST and rejects any
string literal containing a URL that is not a /robots.txt, an approved archive prefix, or on its
ALLOWED_URL_LITERALS dict. Docstrings are included on purpose.

Begin by reading HANDOFF.md, docs/PROGRESS.md and CLAUDE.md, then confirm the working tree
matches the git status recorded in HANDOFF.md section 2 before you change anything. Then start on
CF-21.
```
