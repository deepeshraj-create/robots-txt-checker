# Session resume checkpoint

Append a new checkpoint at the end of this file each time; never rewrite earlier ones.

---

## Checkpoint 1: 2026-12-07, paused at the user's request

### Git state

- Branch: `master` (no remote)
- Latest commit: `992ad5b89011770f7ae69bdb64d1664f0fbe0ace`, "test(stage-9e): complete end-to-end validation"
- Staged: nothing. Nothing has been committed since `992ad5b`.
- `git status --short`:

```
 M docs/LIMITATIONS.md
 M docs/PROGRESS.md
 M docs/adr/0021-analysis-projections-and-the-queued-run.md
 M docs/adr/0024-the-dashboard.md
 M src/robots_intel/interfaces/api/middleware.py
 M src/robots_intel/interfaces/dashboard/routes.py
 M src/robots_intel/interfaces/dashboard/templates/_progress.html
 M src/robots_intel/interfaces/dashboard/templates/base.html
 M src/robots_intel/interfaces/dashboard/templates/exports.html
 M src/robots_intel/interfaces/dashboard/templates/origin.html
 M src/robots_intel/interfaces/dashboard/templates/run.html
 M src/robots_intel/interfaces/dashboard/templates/system.html
 M tests/e2e/test_dashboard_browser.py
 M tests/integration/test_dashboard.py
 M tests/integration/test_dashboard_pages.py
 M tests/integration/test_job_worker.py
?? docs/REVIEW_GATES_6_7_8.md
?? docs/STAGE_9B_PLAN.md
?? docs/adr/0025-vendored-htmx.md
?? src/robots_intel/interfaces/dashboard/static/htmx.LICENSE.txt
?? src/robots_intel/interfaces/dashboard/static/htmx.min.js
?? src/robots_intel/interfaces/dashboard/templates/_tab_fragment.html
?? src/robots_intel/interfaces/dashboard/templates/_tab_nav.html
?? tests/integration/test_dashboard_htmx.py
```

This file (`docs/SESSION_RESUME_CHECKPOINT.md`) is also new and untracked.

**What the changes are:**

- **Uncommitted on purpose, from before the HTMX work:**
  - `docs/LIMITATIONS.md` and `docs/PROGRESS.md`: Stage 9c–9e documentation, mixed with the user's
    review notes. The paused-review note in PROGRESS (around line 28) must stay as it is.
  - `docs/adr/0021-…` (its status line), `docs/REVIEW_GATES_6_7_8.md`, `docs/STAGE_9B_PLAN.md`.
- **The HTMX 2.0.11 integration (ADR 0025), uncommitted and awaiting the user's approval:**
  - code: `middleware.py`, `routes.py` and the templates;
  - new files: `static/htmx.min.js`, `static/htmx.LICENSE.txt`, `_tab_nav.html`,
    `_tab_fragment.html`, `test_dashboard_htmx.py`, ADR 0025;
  - also `test_dashboard_browser.py`, `test_dashboard_pages.py`, `test_dashboard.py` (one rename)
    and ADR 0024.
- **The issue 40 test-only fix:** `tests/integration/test_job_worker.py`. It is in progress; see
  below.

### Last completed task

Pre-commit validation of the HTMX integration, reported to the user. The results:

- M1 and M2 are fixed and tested.
- The htmx 2.0.11 SHA-384 `2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg` is
  verified, and the 0BSD licence is vendored.
- No advisory exists for `htmx.org` in the GitHub Advisory Database, OSV or htmx's own security
  page, checked 2026-12-07.
- The dashboard, Chromium and no-crawl tests pass.

### Work in progress when paused: issue 40, step 1 of the user's plan

- **The change:**
  - `test_no_more_than_the_configured_number_of_jobs_run_at_once` in
    `tests/integration/test_job_worker.py` was rewritten as a **test-only** fix. The production
    job-worker code is unchanged.
  - A `Paired` handler runs the jobs in rounds of two, with `asyncio.Event` barriers. In each round
    the test waits up to 10 s for both jobs of the round to be running, holds them 0.3 s, checks
    that exactly 2 are active, then releases them.
  - The final assertions are kept: all 6 jobs done, and `peak == 2`.
  - Cleanup runs in a `finally`: release every round, stop the worker, await it.
- **Results so far, all passed:**
  - the job-worker file: 12 passed; ruff, format and mypy clean on the file;
  - mutation check with the worker at `concurrency=3`: the test fails ("round 0: 3 jobs running
    with concurrency=2");
  - mutation check with the worker at `concurrency=1`: the test fails ("round 0: two jobs never ran
    at the same time");
  - 30 repeats idle: 30 passed;
  - the whole file 20 times idle: 0 failed;
  - 30 repeats under 32 busy processes on 16 CPUs: 30 passed.
- **Not finished:** the stress run was stopped for the pause, during "whole file × 10 under load".
  Not yet run: that step, and "whole file × 10 under load with coverage".
- The repeat harness and the probe are in the session scratch folder, outside the project. They
  may be gone after a reboot; they are not needed to continue.
- Issue 40 is still **OPEN** in `docs/PROGRESS.md`. Its entry describes the problem and the
  *proposed* fix, and still says "not applied". Update it when the fix is validated.

### Latest test results (2026-12-07, before the issue 40 change)

| Check | Result |
|---|---|
| Full suite with coverage | 1 failed (issue 40, the old version of the test), 3314 passed, 2 skipped; 94.39% |
| Parser coverage | 98% |
| Dashboard integration tests | 60 passed |
| Chromium end-to-end | `[htmx]` and `[no-javascript]` passed |
| `-m nocrawl` | 623 passed, 2 skipped |
| `-m "nocrawl and browser"` | 23 passed, 21 skipped (Camoufox `spawn UNKNOWN`) |
| ruff, format, mypy --strict, lint-imports, OpenAPI and report-schema checks, bandit | clean |

### Outstanding issues

- **Issue 40:** fix written; validation not finished.
- **Issues 38 and 39:** open; the queued path refuses some options, and the worker is single-process.
- The accepted limitations in `docs/LIMITATIONS.md` §2.24–§2.28.
- Gates 6, 7 and 8, and the Stage 9 sub-stage reviews, are still awaiting the user's closing review.
- `pip-audit` has not been run (it is an online query).

### Agreed next steps, in order

1. **Fix issue 40** (test-only). Finish the stress validation: the whole file under CPU load, and
   under coverage. Then update the issue 40 entry in `docs/PROGRESS.md` and `docs/LIMITATIONS.md`
   §2.28 with the actual results.
2. **Run full validation:**
   - the full suite with coverage, and parser coverage;
   - the dashboard integration tests;
   - Chromium end-to-end, with JavaScript on and off;
   - `-m nocrawl` and `-m "nocrawl and browser"`;
   - ruff, format, mypy, lint-imports;
   - the OpenAPI and report-schema checks;
   - bandit.

   Investigate any failure; do not wave it away as unrelated.
3. **Finalise and review the HTMX integration.** Review the complete diff; confirm M1, M2, the
   integrity and the licence; and present the exact file list and the proposed commit message.
   - Keep the earlier Stage 9 doc changes and review notes (`PROGRESS.md`, `LIMITATIONS.md`,
     ADR 0021, `REVIEW_GATES_6_7_8.md`, `STAGE_9B_PLAN.md`) out of the HTMX commit.
   - The issue 40 test fix is a separate concern and should get its own commit.
4. **Get the user's explicit approval before committing.**
5. **Close the Stage 9 review.** Reassess Gates 6, 7 and 8, Stages 9a–9e, the outstanding issues,
   the accepted limitations, the consistency of the documentation and the cleanliness of the
   working tree. Mark nothing as fixed unless it is.
6. **Prepare the Stage 10 readiness plan.** Reopen the original brief, extract the exact Stage 10
   requirements, and write a plan requirement by requirement: prerequisites, tests, benchmarks,
   risks and acceptance criteria. **Do not implement Stage 10 without the user's approval.**

### Standing constraints (unchanged)

- robots.txt only; no crawling; sitemaps are never fetched.
- No CAPTCHA solving, no challenge bypass, no anti-bot circumvention.
- No real websites in automated tests.
- Never touch the legacy tree.
- No secrets.
- Never reset, amend or rewrite history; never discard the user's changes.
- Commit only with explicit approval, one concern per commit.

---

## Checkpoint 2: 2026-12-07, Stage 9 closing review done, awaiting the user

### Git state

- Branch: `master` (no remote). HEAD: `200de55`.
- Commits made with the user's approval on 2026-12-07:
  - `3dc835a` "test(worker): make concurrency test deterministic" (issue 40, test only);
  - `200de55` "feat(dashboard): vendor htmx 2.0.11" (18 files).
- Nothing is staged. Uncommitted:
  - modified: `docs/LIMITATIONS.md`, `docs/PROGRESS.md`, ADR 0021, ADR 0024 and ADR 0025;
  - untracked: `docs/REVIEW_GATES_6_7_8.md`, `docs/STAGE_9B_PLAN.md` and this file.

### Done since checkpoint 1

- Steps 1–4 of checkpoint 1's list are done: issue 40 fixed, full validation run, HTMX reviewed,
  and both commits approved and made.
- Step 5, the Stage 9 closing review, is done. It is recorded in `docs/PROGRESS.md`, "Stage 9
  closing review".
  - Validation on `200de55`: 3315 passed, 0 failed, 2 skipped; 94.39% overall; the parser 98%.
    Every other gate is clean.
  - The docs were reconciled to the commits. ADR 0025 is marked implemented and committed;
    issue 40 is marked committed.
  - New finding: issue 6, the provider IP-range lists. Only the port exists. It is recorded in
    `docs/LIMITATIONS.md` §2.29 with the other brief items that are not built.

### Next steps, each only with the user's approval

1. The user accepts or rejects Stage 9, and decides about issue 6 and §2.29.
2. Committing the uncommitted docs needs approval. They would be a docs-only commit.
3. Stage 10 readiness plan, step 6 of checkpoint 1. **Stage 10 is not started.**

---

## Checkpoint 3: 2026-12-07, Stage 9 accepted

- The user accepted **Stage 9** on 2026-12-07, with the documented limitations and outstanding
  issues. The decision is recorded in `docs/PROGRESS.md`, "Stage 9 closing review".
- **Issue 6, the provider IP-range lists, stays OPEN.** It needs its own design decision and ADR
  before anything is implemented.
- HEAD is still `200de55`, and both commits are untouched.
- A docs-only commit of the Stage 9 closure documentation has been proposed. It is not staged
  or committed, and waits for the user's approval.
- **Stage 10 is not started.** The next step after that commit is the Stage 10 readiness plan,
  and only with the user's approval.
