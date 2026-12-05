# ADR 0018 — Snapshot diffs per bot and the policy timeline

- **Status:** accepted (Stage 7d, 2026-12-05)
- **Builds on:** [ADR 0017](0017-robots-txt-history-from-the-archives.md) (stored snapshots),
  ADR 0008 (one normalisation; unreadable is never permission), the Stage 7 plan in ADR 0015

## Context

Brief §7.6 asks for directive-level diffs between versions and a per-bot policy timeline
("GPTBot blocked since YYYY-MM"). Stage 7c stores sampled archive captures. Two traps shape the
design:

1. **A text diff is the wrong unit.** Reordering lines, adding comments or percent-encoding a
   character changes the text and not the policy; adding `User-agent: GPTBot` / `Disallow: /`
   changes no `*` rule and still changes everything for GPTBot, because a named group shadows the
   `*` group (RFC 9309 §2.2.1).
2. **Snapshots are a sample.** "Blocked since August" is false precision: the archive shows the
   old rule on one date and the new rule on a later one, and the change happened somewhere
   between. Some snapshots are not robots.txt at all (an archived HTML error page served with 200).

## Decision

### 1. Three levels, all pure (`domain/history/changes.py`)

- **Stated rules**: a set of `(token, allow|disallow, normalised pattern)` over every group.
  Order, grouping, comments and encoding variants are not changes. `added_rules` and
  `removed_rules` are set differences.
- **Bot state**: for each bot token, through the same `select_group` / `match_path` as a live
  analysis — the rules that apply to it (labelled with the token that brought them in), which
  group applied (`named`, `wildcard`, `none`), the verdict over the probe paths, the crawl delay,
  and the rule that decided each probe path. A diff lists a bot only when one of those changed.
- **Timeline**: per bot, runs of consecutive readable versions with the same verdict. Each
  period carries `first_seen`, `last_seen`, a snapshot count, and `changed_after` — the last
  version that showed the previous verdict. `describe()` reads
  "gptbot fully_blocked since 2023-08 (changed between 2023-04-01 and 2023-08-29; last seen …)".
  The first period says nothing earlier was readable rather than inventing a start.

The verdict rule (`verdict_across`) and the crawl-delay rule (`first_crawl_delay`) moved from
`analyse_origin` into `domain/robots/matcher.py`, so the live analysis and history share one
definition of "fully blocked".

### 2. Unreadable is unknown, never empty

A snapshot with no bytes, or bytes that `classify_content` does not accept as a robots.txt, has no
parse. In a diff it gives no rule changes (its rules are unknown, not empty) and the bots' verdicts
show `unknown`; in a timeline it neither starts nor ends a period. This is the history form of the
system's central rule that an unreadable robots.txt is never permission.

### 3. Passive, parse once, live last

`application/use_cases/history_changes.py` `ExplainHistory` reads stored snapshots and the
origin's latest successful live attempt, and makes no request (a test checks the fixture server's
log). Each version is parsed once per `PARSER_VERSION` and the parse stored, so a parser fix
re-applies to history by reparsing. The live result is the last point, labelled `live`, and is
never altered. Diffs are between consecutive readable versions that differ.

### 4. Not wired yet

The report, CLI and API (`/origins/{id}/history`, `/history/diff`) are Stage 7e, with Gate 7.

*Update, Stage 7e:* wired; `/history/diff` diffs two of the origin's own versions by SHA-256
([ADR 0019](0019-history-in-runs-the-report-the-cli-and-the-api.md)).

## Consequences

- A change and its reversal between two samples is invisible; the timeline says when it *saw*
  each verdict, and the window a change happened in, and claims nothing finer
  (`docs/LIMITATIONS.md`).
- Verdicts depend on the probe paths and parser profile, exactly as for a live analysis; the
  timeline uses the same ones the operator configured.
- Because the scheme is not part of a capture's match (ADR 0017 §3), an http-era version can sit
  in an https origin's timeline; each point keeps its archive label, and the snapshot its URL.
