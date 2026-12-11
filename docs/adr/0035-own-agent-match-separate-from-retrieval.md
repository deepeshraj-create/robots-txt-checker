# ADR 0035 — Our crawler's User-Agent match is its own axis, never a retrieval status

- Status: proposed (2026-12-11, uncommitted, awaiting the owner's review)
- Deciders: the owner (review pending); implemented in the final audit task

## Context

The project's first purpose is to retrieve `/robots.txt` and say which of its rules apply to
**our** crawler. The audit found that this second half did not exist:

- A run evaluated only the `*` token (`AnalysisOptions.agents = ("*",)`) and the bot
  catalogue. The configured identity (`retrieval.user_agent`, for example
  `RobotsIntelligenceBot/1.0`) was sent on the wire but never matched against the file.
- The Results table had no User-Agent match, Allow, Disallow or Sitemap column.

Nothing reported a successful retrieval as "blocked": `RetrievalStatus`, `EffectivePolicyStatus`
and per-agent `GroupSource` were already separate axes. The owner's requirement, however, is
explicit. A file that names only Googlebot and Bingbot, fetched with HTTP 200 by
`MasterAgentCrawler/3.0`, must read **Retrieved** with **No Match**. An empty file must read
**Empty** with **N/A**. And the match must not be a front-end label: it must be carried
through the backend, the API, storage and the dashboard.

## Options

1. Add the product token to `options.agents` and read it back from the per-agent assessments.
   That mixes our identity with arbitrary tokens a caller asked about, and the listing still
   could not show it without reparsing.
2. Compute the match at read time on every listing. Correct, but it reparses each origin's
   stored file for every page of results.
3. **A pure domain assessment, stored beside the statuses, with a reversible migration.**

## Decision

Option 3.

- **Domain.** `domain/robots/identity.py` (pure) holds:
  - `product_token(user_agent)`: the part before `/`, lower-cased, or `None`;
  - `assess_own_agent(parse, user_agent, profile)`, which uses `matcher.select_group` (named
    group, then the profile's documented fallbacks, then `*`, then none) and returns
    `AgentMatch`: `matched`, `wildcard`, `no_match` or `not_applicable`, plus the counts of
    our applicable Allow and Disallow rules;
  - `file_counts(parse)`: Allow, Disallow, Sitemap and group counts over the whole file;
  - `retrieval_outcome(status, validity)`: `retrieved`, `empty`, or the retrieval status
    itself.

  `not_applicable` means there is no usable file: no body, not parseable, or nothing but
  blank lines and comments. Another crawler's group is never borrowed. A token that merely
  starts like ours is not ours.
- **Analysis.** `interpret_execution` adds `OriginAnalysis.summary` (`RuleSummary`). It uses
  the User-Agent the run recorded, so a stored run is re-interpreted with the identity that
  actually fetched it.
- **Storage.** Migration `c4d2e8f1a6b3` adds eleven nullable columns to `origins`. `NULL`
  means "not recorded", for origins stored earlier. The downgrade drops only those columns.
  The columns are written by `OriginRepository.set_summary` in the same transaction as the
  statuses (`analyse_run`) and again on reanalysis (`reanalyse_origin`). They are never read
  to decide a retrieval status.
- **API.** `OriginOut` gains `retrieval_outcome` and `agent` (`OriginAgentOut`).
  `AnalysisOut` gains `own_agent` (`OwnAgentOut`): the configured User-Agent, the token, the
  match, the matched token and lines, the applicable rules, the counts and a plain explanation.
- **Dashboard.**
  - The Results and Run tables show: Retrieval (the outcome), HTTP, User-Agent match, Allow
    (ours / whole file), Disallow (ours / whole file), Sitemaps and a Details link.
  - The origin Overview tab gains an "Our crawler" section that explains a `no_match` as
    *not a refusal*.
  - "No match" is styled as information, not as a failure.

## Consequences

- "Retrieved" and "No match" can, and do, appear together. `tests/unit/test_own_agent_identity.py`
  covers the matching semantics. `tests/integration/test_agent_match_status.py` drives eight
  loopback cases through the real worker into the API, the Results table and the origin page,
  and asserts that only `/robots.txt` was requested.
- Origins stored before the migration show "not recorded" until they are reanalysed
  (`POST /api/v1/origins/{id}/reanalyse`). Nothing is backfilled automatically.
- The JSON/CSV/XLSX export and the CLI report do **not** yet carry the summary. The export
  schema (`report.schema.json`) is versioned, and changing it is a separate decision
  (`docs/LIMITATIONS.md` §2.47).
- The identity used is the configured one. The system still never impersonates another
  crawler: our token is not matched against Googlebot's or anyone else's group.
