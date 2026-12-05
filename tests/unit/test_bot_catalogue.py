"""Stage 8: the bot catalogue (``bots.yaml``) and per-bot policies (brief §7.5, ADR 0020)."""

from __future__ import annotations

from pathlib import Path

import pytest

from robots_intel.domain.bots.models import BotDefinition, BotPolicy
from robots_intel.domain.bots.policy import (
    assess_bot,
    profile_disagreement_warning,
    selection_report,
    verdict_without_rules,
)
from robots_intel.domain.errors import ConfigurationError
from robots_intel.domain.robots.matcher import select_group
from robots_intel.domain.robots.parser import parse_robots_text
from robots_intel.domain.status import (
    BotPurpose,
    BotVerdict,
    ContentSignalValue,
    EffectivePolicyStatus,
    ParserProfile,
    WarningCode,
)
from robots_intel.infrastructure.bots.catalogue import load_catalogue, parse_catalogue

BRIEF_SEED = (
    "Googlebot",
    "Google-Extended",
    "Bingbot",
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "ClaudeBot",
    "Claude-User",
    "Claude-SearchBot",
    "PerplexityBot",
    "Perplexity-User",
    "Amazonbot",
    "Applebot",
    "Applebot-Extended",
    "Bytespider",
    "Meta-ExternalAgent",
    "CCBot",
    "YandexBot",
    "Baiduspider",
    "DuckDuckBot",
)

RULES = parse_robots_text(
    "User-agent: *\nDisallow: /private\n\n"
    "User-agent: GPTBot\nUser-agent: CCBot\nDisallow: /\n\n"
    "User-agent: Googlebot\nAllow: /\nCrawl-delay: 5\n\n"
    "Content-Signal: search=yes, ai-train=no\n"
)


def bot(token: str, profile: ParserProfile = ParserProfile.RFC9309, **kwargs: object) -> BotDefinition:
    return BotDefinition(token, token, "Op", BotPurpose.OTHER, None, None, profile=profile, **kwargs)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# the shipped file
# --------------------------------------------------------------------------- #


def test_the_packaged_catalogue_seeds_every_bot_the_brief_names() -> None:
    catalogue = load_catalogue()
    assert [entry.token for entry in catalogue.entries] == list(BRIEF_SEED)
    assert catalogue.version


def test_every_shipped_entry_is_marked_unverified_until_someone_checks_it() -> None:
    """Honest state (ADR 0020): written from knowledge, not checked against each operator's page."""
    catalogue = load_catalogue()
    assert catalogue.unverified == catalogue.entries
    assert all(entry.last_verified is None for entry in catalogue.entries)


def test_the_configured_repository_path_and_the_packaged_copy_are_the_same_file() -> None:
    from_repo = load_catalogue("src/robots_intel/domain/bots/bots.yaml")
    assert from_repo.entries == load_catalogue(None).entries


def test_each_bot_uses_its_operators_parser() -> None:
    catalogue = load_catalogue()
    profiles = {entry.token: entry.profile for entry in catalogue.entries}
    assert profiles["Googlebot"] is ParserProfile.GOOGLE
    assert profiles["Bingbot"] is ParserProfile.BING
    assert profiles["YandexBot"] is ParserProfile.YANDEX
    assert profiles["GPTBot"] is ParserProfile.RFC9309
    assert catalogue.by_token("gptbot") is not None
    assert catalogue.by_token("no-such-bot") is None


# --------------------------------------------------------------------------- #
# the loader refuses rather than half-loads
# --------------------------------------------------------------------------- #

GOOD = "version: '1'\nbots:\n  - {token: A, operator: O, purpose: search}\n"


@pytest.mark.parametrize(
    ("text", "complaint"),
    [
        ("bots: [", "not valid YAML"),
        ("- a\n", "expected a mapping"),
        ("bots: []\n", "'version' string is required"),
        ("version: '1'\nbots:\n  - 3\n", "not a mapping"),
        ("version: '1'\nbots:\n  - {token: A, operator: O}\n", "lacks purpose"),
        ("version: '1'\nbots:\n  - {token: A, operator: O, purpose: search, colour: red}\n", "unknown key"),
        ("version: '1'\nbots:\n  - {token: A, operator: O, purpose: spying}\n", "'spying'"),
        ("version: '1'\nbots:\n  - {token: A, operator: O, purpose: search, profile: x}\n", "'x'"),
        ("version: '1'\nbots:\n  - {token: A b, operator: O, purpose: search}\n", "not a product token"),
        ("version: '1'\nbots:\n  - {token: A, operator: O, purpose: search, verified: true}\n", "needs its"),
        (
            "version: '1'\nbots:\n  - {token: A, operator: O, purpose: search, verified: 'y'}\n",
            "true or false",
        ),
        ("version: '1'\nbots:\n  - {token: A, operator: O, purpose: search, last_verified: 3}\n", "a date"),
        (
            "version: '1'\nbots:\n  - {token: A, operator: O, purpose: search, honours_crawl_delay: 1}\n",
            "true, false or null",
        ),
        (GOOD + "  - {token: a, operator: O, purpose: search}\n", "appears twice"),
    ],
)
def test_a_bad_catalogue_is_refused(text: str, complaint: str) -> None:
    with pytest.raises(ConfigurationError, match=complaint):
        parse_catalogue(text, source="test")


def test_a_verified_entry_with_a_date_loads(tmp_path: Path) -> None:
    path = tmp_path / "bots.yaml"
    path.write_text(
        "version: '1'\nbots:\n  - {token: A, operator: O, purpose: search, verified: true, "
        "last_verified: 2026-01-02, aliases: [a-old]}\n",
        encoding="utf-8",
    )
    (entry,) = load_catalogue(path).entries
    assert entry.verified
    assert entry.last_verified is not None
    assert load_catalogue(path).by_token("A-OLD") == entry


def test_a_missing_explicit_path_is_refused_not_replaced(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="no such file"):
        load_catalogue(tmp_path / "missing.yaml")


# --------------------------------------------------------------------------- #
# per-bot policy
# --------------------------------------------------------------------------- #


def assess(entry: BotDefinition, probes: tuple[str, ...] = ("/", "/private/x")) -> BotPolicy:
    return assess_bot(RULES, entry, probe_paths=probes, policy_status=EffectivePolicyStatus.RULES_APPLY)


def test_a_named_bot_gets_its_own_group_and_verdict() -> None:
    policy = assess(bot("GPTBot"))
    assert policy.verdict is BotVerdict.FULLY_BLOCKED
    assert policy.named_in_file
    assert policy.selection.source == "named"
    assert "own group" in policy.selection.explanation
    assert policy.content_signals.ai_train is ContentSignalValue.NO


def test_an_unnamed_bot_falls_back_to_the_wildcard_group() -> None:
    policy = assess(bot("DuckDuckBot"))
    assert policy.verdict is BotVerdict.PARTIALLY_BLOCKED
    assert not policy.named_in_file
    assert "'User-agent: *' group applies" in policy.selection.explanation


def test_crawl_delay_is_reported_with_whether_the_bot_honours_it() -> None:
    google = assess(bot("Googlebot", ParserProfile.GOOGLE, honours_crawl_delay=False))
    assert google.effective_crawl_delay == 5.0
    assert not google.crawl_delay_honoured_by_bot
    assert assess(bot("Bingbot", honours_crawl_delay=True)).crawl_delay_honoured_by_bot
    assert not assess(bot("X")).crawl_delay_honoured_by_bot  # unknown is not "honoured"


def test_profiles_that_disagree_are_reported_beside_the_answer() -> None:
    # Google's specialised crawler falls back to the Googlebot group; RFC 9309 has no such fallback.
    news = assess(bot("Googlebot-News", ParserProfile.GOOGLE))
    assert news.verdict is BotVerdict.ALLOWED
    assert "rfc9309: partially_blocked" in news.profile_disagreements
    warning = profile_disagreement_warning([news, assess(bot("GPTBot"))])
    assert warning is not None
    assert warning.code is WarningCode.PROFILE_DISAGREEMENT
    assert "Googlebot-News is allowed under google" in warning.message
    assert profile_disagreement_warning([assess(bot("GPTBot"))]) is None


def test_comparing_profiles_can_be_switched_off() -> None:
    policy = assess_bot(
        RULES,
        bot("Googlebot-News", ParserProfile.GOOGLE),
        probe_paths=("/",),
        policy_status=EffectivePolicyStatus.RULES_APPLY,
        compare_profiles=False,
    )
    assert policy.profile_disagreements == ()


@pytest.mark.parametrize(
    ("status", "verdict"),
    [
        (EffectivePolicyStatus.FULL_ALLOW, BotVerdict.ALLOWED),
        (EffectivePolicyStatus.FULL_DISALLOW, BotVerdict.FULLY_BLOCKED),
        (EffectivePolicyStatus.UNKNOWN, BotVerdict.UNKNOWN),
    ],
)
def test_without_rules_the_verdict_follows_the_policy_status(
    status: EffectivePolicyStatus, verdict: BotVerdict
) -> None:
    policy = assess_bot(None, bot("GPTBot"), probe_paths=("/",), policy_status=status)
    assert policy.verdict is verdict is verdict_without_rules(status)
    assert policy.selection.source == "none"


def test_selection_report_for_merged_and_missing_groups() -> None:
    merged = parse_robots_text(
        "User-agent: a\nDisallow: /x\n\nUser-agent: b\nDisallow: /\n\nUser-agent: a\nDisallow: /y\n"
    )
    report = selection_report(select_group(merged, "a"))
    assert report.merged
    assert "2 groups" in report.explanation
    nothing = selection_report(select_group(parse_robots_text("User-agent: b\nDisallow: /\n"), "a"))
    assert nothing.source == "none"
    assert "nothing restricts it" in nothing.explanation
