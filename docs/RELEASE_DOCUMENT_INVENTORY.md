# Release document inventory (issues 47 and 48)

Written 2026-12-11. This is a **proposal**. Which documents ship is the owner's decision
(issue 48), and nothing here has been moved, deleted or excluded from a build. A release ZIP must be
built from a clean clone of an approved commit (Stage 11, issue 41 "What stays open"). The
working tree has uncommitted work and untracked files that a local build would include.

## Machine-specific content found (issue 47)

Command: a search of every Markdown file for the Windows profile name, the project's absolute
path and the desktop app's package name. Then `git ls-files | xargs grep -lF <profile name>`:
**no tracked file contains the profile name** after this session's redaction.

| Kind | Where | Treatment |
|---|---|---|
| Windows profile path (`C:\Users\<name>\...`) | `docs/REVIEW_GATES_6_7_8.md` (5 places, tracked) | **Redacted** 2026-12-11 to `C:\Users\<user>\...`, with a note under the title. Nothing else in that record was changed. |
| The same | `docs/SESSION_CHECKPOINT_2026-12-09.md` (4), `docs/SESSION_CHECKPOINT_2026-12-10.md` (1); untracked | Not changed. These are session records, proposed **not to ship** (below). |
| Project path (the development host's folder, now `<workspace>`) | `HANDOFF.md`, `docs/AUDIT.md`, `docs/CONTINUATION_PROMPT.md`, `docs/PROGRESS.md`, `docs/WINDOWS.md`, `docs/FINAL_PROJECT_COMPLETION_REPORT.md`, `docs/reports/SCREENSHOT_PRESERVATION_2026-12-11.md` | **Redacted 2026-12-11** at the owner's request in `docs/PROGRESS.md`, `docs/WINDOWS.md`, `docs/FINAL_PROJECT_COMPLETION_REPORT.md` and `docs/reports/SCREENSHOT_PRESERVATION_2026-12-11.md` (`<workspace>`, `<backup-root>`, `<archive-root>`). Not changed in `HANDOFF.md`, `docs/AUDIT.md` and `docs/CONTINUATION_PROMPT.md`, which are already committed; whether to change them is the owner's decision. *(Redacted 2027-01-01 before publication, at the owner's request; earlier commits still contain the path.)* |
| Desktop app package name (`Claude_pzs8sxrjxfjjc`) | `docs/LIMITATIONS.md`, `docs/adr/0031-camoufox-executable-path.md`, `docs/REVIEW_GATES_6_7_8.md`, the two session checkpoints | Not changed. It is the public MSIX package family name, needed to explain ADR 0031, and is not personal. |
| Source and tests | `src/`, `tests/` | No profile path or project path. Tests build paths from `tmp_path` and the repository root. |

## Proposed classification (issue 48)

### A. Required release documentation (ship)

| Document | Brief §13 item |
|---|---|
| `README.md` | overview |
| `docs/SETUP.md` | 6 |
| `docs/WINDOWS.md` | 7 |
| `docs/COMMANDS.md` | 18 |
| `.env.example` | 8 |
| `docs/ARCHITECTURE.md`, `docs/adr/*.md` | 4 |
| `docs/api/GUIDE.md`, `docs/api/openapi.json`, `docs/api/report.schema.json` | 5 |
| `docs/LIMITATIONS.md` | 19 |
| `docs/reports/ADAPTER_BENCHMARK.md` | 11 |
| `docs/reports/CLOUDFLARE_VALIDATION.md` | 12 |
| `docs/reports/NO_CRAWL_VALIDATION.md` (+ `.requests.jsonl`) | 13 |
| `docs/reports/PERFORMANCE.md`, `PERFORMANCE_ADDENDUM_FIX2.md`, `FIX2_SYNC_MEMORY.md` | 14 |
| `docs/reports/SECURITY_SUMMARY.md` | 15 |
| `docs/reports/evidence/` (the raw inputs of those reports) | 11–15 |
| `docs/screenshots/` | 17 |
| `docs/FINAL_VALIDATION_REPORT.md` | §14 status |
| `docs/VERIFIED_BOTS_REQUIREMENTS.md`, `docs/REAL_SITE_TESTING_PROCEDURE.md`, `docs/REGIONAL_TESTING.md` | operator guidance |

### B. Internal engineering documentation (ship, as the project's record)

`docs/PROGRESS.md`, `docs/AUDIT.md`, `docs/REUSED_COMPONENTS.md`, `CLAUDE.md` (the agent
instructions; it also documents the hard scope rules), `docs/REVIEW_GATES_6_7_8.md`,
`docs/STAGE_10_*.md`, `docs/STAGE_9B_PLAN.md`, `docs/reports/STAGE_10_GATE_REVIEW.md`,
`docs/ISSUE_46_REMOTE_BIND_PROPOSAL.md`, `docs/FINAL_PROJECT_COMPLETION_REPORT.md`,
`docs/reports/RELEASE_READINESS_2026-12-11.md`, `docs/RELEASE_DOCUMENT_INVENTORY.md`.

### C. Historical session records (proposed: do not ship)

`HANDOFF.md`, `docs/CONTINUATION_PROMPT.md`, `docs/SESSION_RESUME_CHECKPOINT.md`,
`docs/SESSION_CHECKPOINT_2026-12-09.md`, `docs/SESSION_CHECKPOINT_2026-12-10.md`,
`docs/reports/SCREENSHOT_PRESERVATION_2026-12-11.md`. They describe working sessions, not the
product. Two contain the profile path. If they are kept in git, an sdist `exclude` (as for
issue 41) would keep them out of the release artefacts. That is an owner decision; nothing
has been excluded.

### D. Temporary material (not documentation; never ship)

`var/` (databases, screenshots, exports, bench output; ignored by git), `.venv/`, the tool caches
and `dist/`. Already outside the sdist or ignored; `tests/integration/test_sdist_contents.py`
checks the caches and `var/`.

### E. Requires owner review before any release

- `docs/ISSUE_6_PROVIDER_RANGE_DESIGN.md`. It is untracked, a design for an open issue, and must
  not be staged unless the owner decides to.
- The project-path mentions listed above, whether to keep or generalise them.
- Category C as a whole: whether to ship it, exclude it from the sdist, or move it out of the
  repository.
