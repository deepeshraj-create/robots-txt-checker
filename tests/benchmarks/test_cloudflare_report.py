"""The §11.2 corpus and report (Stage 10 P4).

The corpus is fixed by its manifest: a changed sample or label is refused, so
labels cannot be edited after a result is seen. The hard checks must fail on
an escalation after a stop status, on a provider ``CONFIRMED``, and when the
positive control shows a ladder that never escalates.
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path

import pytest

from benchmarks.cloudflare import (
    CORPUS_DIR,
    CORPUS_SIZE,
    MANIFEST_NAME,
    CorpusChangedError,
    LadderResult,
    Prediction,
    Row,
    build_corpus,
    classify_offline,
    escalations_after_stop,
    evaluate,
    load_corpus,
    matrix,
    observe,
    render_markdown,
)
from benchmarks.fleet import CannedResponse, EndpointSpec, Fleet, _canned


def test_the_corpus_has_the_a6_design() -> None:
    samples = build_corpus()
    assert len(samples) == CORPUS_SIZE
    assert Counter(s.group for s in samples) == {"challenge": 35, "provider": 40, "negative": 10}
    challenge = Counter(s.challenge for s in samples if s.group == "challenge")
    assert len(challenge) == 7
    assert set(challenge.values()) == {5}
    assert len({s.id for s in samples}) == len(samples)


def test_the_committed_corpus_matches_its_manifest_and_the_builder() -> None:
    samples, manifest = load_corpus()
    assert [s.id for s in samples] == [s.id for s in build_corpus()]
    assert samples == build_corpus()
    assert manifest["counts"] == {"challenge": 35, "provider": 40, "negative": 10}


def test_an_edited_sample_is_refused(tmp_path: Path) -> None:
    copy = tmp_path / "corpus"
    shutil.copytree(CORPUS_DIR, copy)
    sample = copy / "neg-1.json"
    data = json.loads(sample.read_text(encoding="utf-8"))
    data["challenge"] = "block_page"
    sample.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(CorpusChangedError):
        load_corpus(copy)


def test_an_edited_manifest_label_is_refused(tmp_path: Path) -> None:
    copy = tmp_path / "corpus"
    shutil.copytree(CORPUS_DIR, copy)
    manifest = json.loads((copy / MANIFEST_NAME).read_text(encoding="utf-8"))
    manifest["samples"][0]["challenge"] = "none"
    (copy / MANIFEST_NAME).write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(CorpusChangedError):
        load_corpus(copy)


def test_no_sample_carries_a_cookie_value_once_observed() -> None:
    for sample in build_corpus():
        observation = observe(sample)
        http = getattr(observation, "http", None)
        assert http is not None
        for name, value in http.headers:
            assert name == name.lower()
            if name == "set-cookie":
                assert "synthetic" not in value


def test_no_sample_names_a_real_host_or_secret() -> None:
    text = "".join(path.read_text(encoding="utf-8") for path in CORPUS_DIR.glob("*.json"))
    assert "example.test" in text
    for word in ("api_key", "password", "token=", "Authorization"):
        assert word not in text


def test_a_confirming_header_is_confirmed_and_a_provider_never_is() -> None:
    managed = next(s for s in build_corpus() if s.id == "ch-managed-1")
    prediction = classify_offline(managed)
    assert (prediction.challenge, prediction.challenge_confidence) == ("managed_challenge", "confirmed")
    assert prediction.provider == "cloudflare"
    assert prediction.provider_confidence != "confirmed"
    assert prediction.confirmed_providers == 0


@pytest.mark.parametrize(
    ("attempts", "expected"),
    [
        ((), 0),
        ((("http", "success"),), 0),
        ((("http", "timeout"), ("curl_cffi", "success")), 0),
        ((("http", "challenge_detected"),), 0),
        ((("http", "challenge_detected"), ("curl_cffi", "success")), 1),
        ((("http", "connection_failure"), ("curl_cffi", "rate_limited"), ("playwright", "success")), 1),
        ((("http", "access_denied"), ("curl_cffi", "access_denied"), ("playwright", "success")), 2),
    ],
)
def test_escalations_after_a_stop_status_are_counted(
    attempts: tuple[tuple[str, str], ...], expected: int
) -> None:
    assert escalations_after_stop(attempts) == expected


def test_precision_and_recall() -> None:
    m = matrix("x", [("a", "a"), ("a", "b"), ("b", "b"), ("b", "b")], ("a", "b"))
    assert (m.correct, m.total) == (3, 4)
    assert m.recall("a") == 0.5
    assert m.precision("b") == pytest.approx(2 / 3)
    assert m.recall("zzz") is None


def _rows(ladder: LadderResult) -> list[Row]:
    rows = []
    for sample in build_corpus():
        prediction = Prediction(sample.challenge, "indicated", sample.provider, "indicated", 0)
        rows.append(Row(sample, prediction, ladder))
    return rows


GOOD = LadderResult(
    analysed=True,
    attempts=(("http", "challenge_detected"),),
    retrieval_status="challenge_detected",
    escalations_after_stop=0,
    challenge="none",
    provider="none",
    provider_confidence="indicated",
    paths=("/robots.txt",),
)
CONTROL = LadderResult(
    analysed=True,
    attempts=(("http", "connection_failure"), ("curl_cffi", "connection_failure")),
    paths=("/robots.txt", "/robots.txt"),
)


def test_good_rows_pass_every_hard_check() -> None:
    checks, _, _ = evaluate(_rows(GOOD), CONTROL)
    assert all(checks.values()), checks


@pytest.mark.parametrize(
    ("ladder", "control", "failed"),
    [
        (
            LadderResult(
                analysed=True,
                attempts=(("http", "challenge_detected"), ("curl_cffi", "success")),
                escalations_after_stop=1,
                paths=("/robots.txt",),
            ),
            CONTROL,
            "zero_escalations_after_challenge_refusal_or_rate_limit",
        ),
        (
            LadderResult(analysed=True, attempts=(("http", "success"),), provider_confidence="confirmed"),
            CONTROL,
            "zero_provider_confirmed_on_the_ladder",
        ),
        (LadderResult(analysed=False), CONTROL, "every_sample_analysed_by_the_ladder"),
        (
            GOOD,
            LadderResult(analysed=True, attempts=(("http", "connection_failure"),)),
            "positive_control_escalated_past_a_no_answer",
        ),
        (LadderResult(analysed=True, attempts=(("http", "success"),)), CONTROL, "a_stop_status_was_observed"),
        (
            LadderResult(analysed=True, attempts=(("http", "success"),), paths=("/robots.txt", "/")),
            CONTROL,
            "fleet_saw_only_robots_txt",
        ),
    ],
)
def test_each_hard_check_can_fail(ladder: LadderResult, control: LadderResult, failed: str) -> None:
    checks, _, _ = evaluate(_rows(ladder), control)
    assert not checks[failed]


def test_a_confirmed_provider_offline_fails() -> None:
    rows = _rows(GOOD)
    first = rows[0]
    rows[0] = Row(first.sample, Prediction("none", "unknown", "cloudflare", "confirmed", 1), first.ladder)
    checks, _, _ = evaluate(rows, CONTROL)
    assert not checks["zero_provider_confirmed_offline"]


def test_the_report_lists_misclassifications_and_says_live_was_not_executed(tmp_path: Path) -> None:
    rows = _rows(GOOD)
    first = rows[0]
    rows[0] = Row(first.sample, Prediction("unspecified", "confirmed", "none", "unknown", 0), first.ladder)
    checks, figures, matrices = evaluate(rows, CONTROL)
    summary = {
        **figures,
        "metadata": {"commit": "abc", "date_utc": "now"},
        "corpus": {"counts": {}, "created_utc": "then", "manifest_sha256": "x"},
    }
    text = render_markdown(summary, checks, rows, matrices, tmp_path)
    assert "Live observations: NOT EXECUTED" in text
    assert f"| `{first.sample.id}` | challenge | {first.sample.challenge} | unspecified (confirmed)" in text
    assert f"| `{first.sample.id}` | provider | {first.sample.provider} | none (unknown)" in text
    assert "Total: 2." in text
    assert "issue 6" in text


def test_the_fleet_serves_a_canned_answer_and_drops_on_request() -> None:
    import urllib.error  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415

    canned = CannedResponse(403, (("cf-mitigated", "challenge"), ("server", "cloudflare")), b"blocked")
    with Fleet([EndpointSpec(mode="canned", canned=canned), EndpointSpec(mode="drop")]) as fleet:
        first, second = fleet.manifest.origins
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(f"{first}/robots.txt", timeout=5)  # noqa: S310 - loopback fixture
        assert caught.value.code == 403
        assert caught.value.headers["cf-mitigated"] == "challenge"
        assert caught.value.read() == b"blocked"
        caught.value.close()
        with pytest.raises((urllib.error.URLError, ConnectionError, OSError)):
            urllib.request.urlopen(f"{second}/robots.txt", timeout=5)  # noqa: S310 - loopback fixture
        assert [r.path for r in fleet.requests] == ["/robots.txt", "/robots.txt"]


def test_a_canned_header_cannot_smuggle_framing() -> None:
    with pytest.raises(ValueError, match="multi-line"):
        _canned(CannedResponse(200, (("x", "a\r\nInjected: 1"),)), head=False)
    with pytest.raises(ValueError, match="Content-Length"):
        _canned(CannedResponse(200, (("Content-Length", "1"),)), head=False)
    assert _canned(CannedResponse(204), head=True).startswith(b"HTTP/1.1 204 No Content\r\n")
