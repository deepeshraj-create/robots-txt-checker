# ADR 0028: A read model for the dashboard's cross-run pages

Status: proposed (awaiting review)

## Context

The dashboard (ADR 0024) showed one run at a time. The redesign adds pages that look across
every run: an Overview with headline figures, a "Needs you" panel and a 14-day activity chart;
Results (every origin, with filters); Bot policies; Retrieval diagnostics; Reports; and a
read-only Settings page. These need counts and listings that no existing repository port
offers: `uow.origins.list_for_run` is per run and cursor-paged, and there is no per-status
or per-bot aggregate anywhere.

The figures must come from storage. A dashboard that shows invented or sample numbers would
break the project's truthfulness rule.

## Options

1. Add aggregate methods to the application-layer repository ports and every adapter.
2. Compute the figures in the route from full listings.
3. A read-only query object in `infrastructure/persistence`, used only by the dashboard.

## Decision

Option 3. `infrastructure/persistence/statistics.py` `SqlStatistics` holds read-only
SQLAlchemy queries over the existing tables. No schema or migration change. `Container.statistics()`
builds it, and only `interfaces/dashboard/routes.py` uses it. That is allowed, because
`interfaces` may import `infrastructure` and the four import-linter contracts still hold.

- Option 1 would widen ports the analysis use cases never need.
- Option 2 loads every row to count them.

Rules the read model keeps:

- It never writes and never makes a network request.
- An origin's retrieval facts are those of its latest attempt (highest `sequence`).
- Filters accept only closed enum values or catalogue tokens. An unknown value is reported as
  a problem with HTTP 422, never silently dropped (the same rule as the run page's filters).
- A provider is shown as *indicated*. Statuses are never collapsed into a single grade.
- The detail panel (`/dashboard/origins/{id}/panel`) is rendered from the same `OriginPage`
  as the 15-tab page. Without JavaScript the link opens the full page.

## Consequences

- The overview and cross-run pages cost several aggregate queries per request: about twenty on
  the Overview, readiness included. On SQLite with large histories they are mostly unindexed
  scans of `origins`, `retrieval_attempts` and `origin_bot_policies`. This is not benchmarked.
- The sidebar's status lights are an HTMX fragment (`/dashboard/status`), polled every 15
  seconds per open page. Each poll runs the readiness checks and one count of runs in flight.
- "Needs you" is bounded: one count per retrieval status, plus at most five named origins per
  status, chosen by a `row_number()` window function. The 14-day activity chart reads every
  attempt in its window and groups them by day in Python.
- The plain-language cause beside each "Needs you" status (`views.py` `RETRIEVAL_CAUSES`) is
  wording only. The status itself is always shown too.
- Per-bot verdicts exist in storage only for origins whose robots.txt body was parsed. The Bot
  policies page therefore counts only those origins, and says so.
- The statistics are SQL-specific. A non-SQL storage adapter would need its own read model.
- Tested in `tests/integration/test_dashboard_insights.py` against local fixture servers.
