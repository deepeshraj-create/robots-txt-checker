# 0015 — Discovery from evidence, one hop, and the Stage 7 plan

Date: 2026-12-05
Status: accepted (7a); the plan for 7b–7e is proposed
Stage: 7a

## Context

Stage 7 covers brief §7.2 (origins, variants, evidence-based additional hosts,
non-standard candidates) and §7.6 (historical intelligence). Its gate is "tests
with recorded responses (VCR-style cassettes), never live in CI".

Discovery is the part of this system most able to drift into crawling. It reads
hosts out of documents and then sends requests to them. The scope rule says
which *paths* may be requested; this ADR adds rules about which *hosts* and how
far.

The legacy tree has no discovery code; it has `src/robots/archive.js`
(`archiveHosts` takes redirect targets as evidence, at most two hosts), which is
the prior art for both halves.

## The plan

| Sub-stage | Work | External requests |
|---|---|---|
| **7a** | variants; hosts from `Sitemap:`/`Host:` lines and redirect targets; non-standard candidates; one-hop planning; persistence, report, CLI | none beyond each host's root `/robots.txt` |
| 7b | Certificate Transparency and the Common Crawl URL index as `HostDiscoverySource` adapters, with their own allow-listed client and cassettes; passive DNS behind a key | third-party evidence services only |
| 7c | Wayback CDX + `id_` replay, Common Crawl robots.txt records, as `HistorySource`; snapshots stored as `RawDocument`s with provenance | archive hosts only, through `RobotsOnlyPolicy` |
| 7d | directive-level snapshot diffs per bot; the policy timeline ("GPTBot blocked since YYYY-MM") | none (pure) |
| 7e | wiring history into runs and reports; Gate 7 | — |

## Decisions (7a)

1. **Evidence or nothing.** A host is discovered only when a line of evidence
   names it: a `Sitemap:` or `Host:` line, or a `Location` the origin sent.
   Every `DiscoveredHost` carries that line. A Hypothesis property asserts the
   discovered set equals the named set and each host appears in its own
   evidence (`test_every_discovered_host_is_named_by_its_evidence`).

2. **Variants are configured, never inferred, and never combined.** The scheme
   variant, `www` beside the apex (and the apex beside `www`), and the default
   port beside an explicit one. Each is a separate switch, off by default.
   `http` and `www` together give two variants, not `http://www` as a third.
   A `www` variant is proposed only for a registrable domain: `www.blog.example`
   is not, because nothing says it exists.

3. **Confidence means "same site", not "exists".** Redirect target 0.95 related
   / 0.6 unrelated; `Host:` 0.9 / 0.5; `Sitemap:` 0.8 / 0.3. Judgement, not
   measurement. "Related" is a shared site root, approximated without the Public
   Suffix List (no new dependency, and the list goes stale): the last two labels,
   or three under a two-letter country code with a short second level such as
   `co.uk`. The error case (`github.io`-style private suffixes) makes unrelated
   hosts look related; it only raises a number, and analysis stays capped.

4. **Recorded is not analysed.** Every evidenced host is stored with its source,
   evidence and confidence. Only hosts at or above
   `discovery.analyse_threshold` (default 0.5) are planned as additional
   origins, up to `discovery.max_hosts_per_origin`. A sitemap on an unrelated
   domain, usually a hosting service, is recorded and left alone by default.

5. **One hop.** Additional origins are analysed after every input origin, each
   once, and their own evidence is not read for more hosts
   (`DiscoveryOutcome.note` says so). Discovery that fed itself would be a
   crawler that happens to request only robots.txt files.

6. **Nothing is fetched twice.** The plan excludes origins that are already
   inputs, already planned, or whose robots.txt a redirect chain already
   delivered (`delivered_origin_keys`).

7. **Non-standard candidates are recorded and never fetched.** A path such as
   `/shop/robots.txt` mentioned in a directive value, a comment or a redirect
   location, on the origin's own host, is stored as a
   `NON_STANDARD_CANDIDATE` resource. That kind is not fetchable by default
   and `RobotsOnlyPolicy` refuses the path regardless.

8. **The run's state is about the inputs.** An additional origin that fails
   (a `www` variant with no DNS record, say) is reported, and does not turn a
   run of readable inputs into `completed_with_failures`. The CLI's exit code
   follows the same rule.

9. **Discovery is a per-run choice over configured defaults.** `AnalyseRun`
   takes `discovery=` per call; the CLI's `--discover` and `--variant` switch
   parts on for one run. Configuration still sets the threshold and the cap.

## Consequences

- With discovery on, a run may make up to `1 + max_hosts_per_origin` robots.txt
  requests per input origin, each through the ladder, the guard and the
  per-host limiter.
- No third-party service is contacted in 7a. The cassette requirement of the
  Gate applies from 7b, where the first external evidence source arrives.
