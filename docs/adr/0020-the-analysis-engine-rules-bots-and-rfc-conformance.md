# ADR 0020 — The analysis engine: per-rule analysis, the bot catalogue, and RFC conformance

- **Status:** accepted (Stage 8, 2026-12-05)
- **Builds on:** ADR 0008 (one normalisation; an unreadable file is never permission),
  [ADR 0007](0007-evidence-storage-and-projections.md) §6 (analysis child tables deferred to
  Stage 8), [ADR 0018](0018-snapshot-diffs-and-the-policy-timeline.md) (verdict rule in the
  domain matcher)

## Context

Gate 8 is "brief §7.5 full; coverage ≥ 95% on `domain/robots`; RFC/Google example
fixtures pass; property tests pass". Stage 5a already built most of §7.5:
- the decoding pipeline;
- the lossless parser and its typo, colon, zero-width and oversize warnings;
- group semantics;
- the five parser profiles;
- the linear matcher;
- Cloudflare-managed block detection.

What did not exist was mostly types with no producer:
- `RuleAnalysis`, `BotCatalogue`, `BotPolicy` and `GroupSelectionReport`;
- the `shadowed_rule`, `redundant_rule`, `unreachable_rule` and `profile_disagreement` warning
  codes, which nothing emitted;
- `bots.yaml` itself;
- no RFC or Google example fixtures, no reference-matcher property and no protego differential;
- Clean-param and Content-Usage were recognised as keys but not read.

## Decision

### 1. Per-rule analysis is pure and sound, not complete (`domain/robots/rules.py`)

Each rule gets:
- its meaning in words;
- its pattern kind: `prefix`, `wildcard` or `anchored`;
- the bots it applies to;
- the rules it conflicts with;
- the rule that beats it, if any.

A rule that can never decide is one of three things:
- **shadowed:** beaten everywhere by an opposite rule;
- **redundant:** beaten everywhere by a same-kind rule;
- **unreachable:** it matches no path, or it sits outside any group.

"Beaten everywhere" needs pattern containment. `covers` decides it **soundly but incompletely**:
a plain-prefix outer pattern against the inner pattern's fixed leading text, or identical
patterns. A rule it fails to prove dead is reported as live. That is the safe direction, because
a rule wrongly called dead invites deleting a rule that matters.

Precedence is the matcher's own: longest match, then Allow on a tie, then the earlier line; or
first match for `legacy_1994`. A Hypothesis property checks, for every profile, that a rule
reported dead is never the rule `match_path` picks.

**Speed.** The first version compared every rule with every other in its group: measured on this
host, 500 rules 0.11 s, 2000 rules 1.71 s, 5000 rules 24.35 s. The rules of a group are now indexed
by exactly what `covers` compares: an identical-pattern bucket, and the outer stem (the pattern
without trailing `*`) looked up at each distinct stem length as a prefix of the inner rule's
literal prefix. At most two copies of one (pattern, kind) are kept per bucket, since a later copy
beats a rule only where an earlier one does. The earliest beating rule across buckets is the one a
scan in file order found, and a Hypothesis property (500 examples, every profile) compares the
index with the full scan. Measured after: 5000 generated rules 0.049 s, 20000 rules 0.23 s
(`docs/LIMITATIONS.md` §2.21).

### 2. The catalogue is data, unverified, and each bot uses its own parser

- **The file:** `src/robots_intel/domain/bots/bots.yaml` seeds the 20 bots the brief names. It is
  loaded strictly by `infrastructure/bots/catalogue.py`: `yaml.safe_load`, unknown keys refused,
  duplicate tokens refused, and a verified entry needs a date. The configured repository path
  falls back to the packaged copy of the same file.
- **Verification state:** every entry is **unverified**. Tokens, operators, purposes and
  documentation URLs were written from knowledge and not checked against each operator's page.
  The brief says to mark such entries, and the report lists them.
- **Profiles:** each bot is judged under **its own** profile (Googlebot `google`, Bingbot `bing`,
  YandexBot `yandex`, the rest `rfc9309`). Any other profile that reaches a different verdict is
  listed beside the answer, plus one whole-file `profile_disagreement` warning.
- **Crawl-delay:** "honoured" is true only where the catalogue says so.
- **The rule for a group with several `Crawl-delay` lines** (open issue 16): the **first valid
  value** wins (`first_crawl_delay`). Every line stays in `crawl_delay_lines`.
- **Shared verdict rule:** the no-rules verdict (`verdict_without_rules`) moved into the domain, so
  configured agents and catalogued bots share it.

### 3. Two RFC 9309 encoding defects fixed; parser version 1.1.0

The official fixtures (RFC 9309 §2.2.2 Figure 4, §2.2.3 Figure 6, §5.1, §5.2; Google's
path-matching and precedence tables) found two defects in `domain/urls/normalization.py`:

- A literal `*` or `$` in a URL was kept literal, so a rule written `%2A`/`%24`, which is how
  RFC 9309 says to match those characters literally, never matched. Targets now encode them. A
  pattern keeps `*` as the wildcard and a final `$` as the anchor; a `$` elsewhere in a pattern is
  encoded.
- `:` and `/` in a query were left literal, where Figure 4 encodes them
  (`?baz=https%3A%2F%2Ffoo.bar`). Both the target's query and the query part of a pattern (after
  the first `?`) now encode them, so a rule and a URL that spell the query differently still
  compare equal.

Stored parses hold normalised patterns, so `PARSER_VERSION` is now `1.1.0`.
`documents_needing_reparse` finds the stored 1.0.0 parses, and reparsing makes no request.

### 4. Extension directives are read, never verdicts (`domain/robots/extensions.py`)

- Clean-param is read into parameters and an optional path prefix.
- Content-Usage (IETF AIPREF draft) is read tolerantly into an optional path and key=value
  preferences. Unknown keys are kept.
- Request-rate becomes requests per seconds, with an optional window; Visit-time becomes
  HHMM–HHMM.
- An unreadable value is kept and warned about (`extension_value_invalid`, a new `WarningCode`;
  OpenAPI regenerated).
- These readings are derived from stored directives and change no verdict: only Allow/Disallow
  decide (RFC 9309).

### 5. Verification beyond fixtures

- **Reference matcher:** a backtracking matcher and a "check every rule" decision are compared
  with the production matcher by Hypothesis (1500 and 500 examples).
- **protego differential:** protego 0.7.0, a dev dependency already declared, is compared over a
  seeded 7500-decision corpus and the robots.txt bodies held in this repository. Exactly two
  documented kinds of disagreement are allowed:
  - an **empty query** (`/page?`) — this matcher compares `/page`;
  - **`:` or `/` in a query** — this matcher follows Figure 4.

  The measured counts are pinned (12 and 0 in that corpus), so a change in either implementation
  is noticed.

### 6. The analysis child tables stay deferred, to Stage 9

ADR 0007 §6 deferred the normalised groups, rules, bot-policy and findings tables to Stage 8.
Every Stage 8 output is a pure function of the stored bytes, the stored parse and the catalogue,
and is recomputed on demand, as the diagnosis report is (ADR 0014); its speed is measured only on
generated files (§1). Tables would be
a second copy of derived data, and they are only needed for querying across origins. That need
belongs to the Stage 9 API and dashboard, which will define the queries. They move to Stage 9.

### 7. Report and CLI

- JSON report 1.1.0:
  - each rule carries its analysis, in `RuleOut`'s names plus `matching`,
    `conflicts_with_lines` and `explanation`;
  - each origin has `catalogue_bots`, in `BotPolicyOut`'s names;
  - the top level has `bot_catalogue` (source, version, unverified tokens);
  - `analysis.extensions` holds the extension readings;
  - `analysis.warnings` includes the analysis warnings.
- The CLI prints one catalogue line per origin.
- The API routes that serve these are Stage 9.

## Consequences

- `analysis.warnings` can now be longer than the parser's alone. Dead rules and profile
  disagreements are reported, mostly at `info`/`warning`.
- A parse stored at 1.0.0 is reparsed under 1.1.0 when asked. Verdicts for URLs containing a
  literal `*`, `$`, or a query `:`/`/` can differ from 1.0.0's, which is the fix.
- The catalogue's facts are unverified until someone checks each operator's page and dates the
  entry. Verdicts are computed from the file and do not depend on that verification.
