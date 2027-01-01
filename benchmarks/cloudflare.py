"""The §11.2 Cloudflare and provider validation (Stage 10 P4): a labelled corpus, a confusion matrix.

Two parts, both fixture-only:

1. **The corpus** (``benchmarks/corpus/diagnostics/``): 85 synthetic samples,
   built from documented markers, never captured from a real site (A6):
   7 challenge classes x 5 variants, 8 provider signal sets x 5, and 10
   negatives. Every sample carries two labels, fixed when the corpus is
   written: the challenge class it was built to be, and the provider in front
   of it. ``MANIFEST.json`` holds a SHA-256 per sample file. A run refuses a
   corpus whose files no longer match the manifest, so labels cannot be edited
   after seeing a result.
2. **The run** (``python -m benchmarks cloudflare``):

   * **offline**: each sample through the production classifiers
     (``classify_challenge``, ``detect_providers``), observed the way
     ``diagnose_retrieval`` observes an attempt (header names lower-cased,
     cookie values redacted, the body as ``excerpt``);
   * **full ladder**: every sample served by the loopback fleet in ``canned``
     mode, analysed by ``AnalyseRun`` through ``BenchmarkContainer`` with the
     HTTP, curl_cffi and Playwright rungs enabled. That checks the hard rule
     (§7.3.6): **no escalation after** ``challenge_detected``,
     ``access_denied`` or ``rate_limited``, and gives the classification the
     platform actually reports.

Accuracy is reported only, with every misclassification listed (A9, T5). The
hard checks are zero escalations after a stop status, and zero provider
``CONFIRMED`` results (ADR 0010).

Caveat, stated in the report: a self-made corpus measures agreement with our
own reading of documented markers, not real-world accuracy, and the provider
IP-range signal is absent (issue 6).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import tempfile
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

from benchmarks.fleet import CannedResponse, EndpointSpec, Fleet
from benchmarks.isolation import benchmark_settings, build_benchmark_container, check_input_origins
from benchmarks.results import host_metadata, new_run_dir, write_jsonl, write_summary

ROOT: Final = Path(__file__).resolve().parents[1]
CORPUS_DIR: Final = ROOT / "benchmarks" / "corpus" / "diagnostics"
MANIFEST_NAME: Final = "MANIFEST.json"
STOP_STATUSES: Final = frozenset({"challenge_detected", "access_denied", "rate_limited"})
CORPUS_SIZE: Final = 85
CONFIDENCES: Final = ("confirmed", "indicated", "possible", "unknown")
CHALLENGE_LABELS: Final = (
    "managed_challenge",
    "js_challenge",
    "turnstile",
    "interactive_captcha",
    "block_page",
    "rate_limit_page",
    "none",
)

CF: Final[tuple[tuple[str, str], ...]] = (("server", "cloudflare"), ("cf-ray", "8f00000000000000-SYN"))
"""The Cloudflare edge headers a challenge sample carries (synthetic ray id)."""
HTML: Final = ("content-type", "text/html; charset=UTF-8")
TEXT: Final = ("content-type", "text/plain; charset=utf-8")
ROBOTS: Final = "User-agent: *\nDisallow: /admin/\n"


@dataclass(frozen=True)
class Sample:
    id: str
    group: str
    """``challenge``, ``provider`` or ``negative``: which part of the A6 design it fills."""
    description: str
    basis: str
    """The documented marker or behaviour the sample is built from."""
    status: int
    headers: tuple[tuple[str, str], ...]
    body: str
    challenge: str
    provider: str


def _page(title: str, inner: str) -> str:
    return f"<!DOCTYPE html><html><head><title>{title}</title></head><body>{inner}</body></html>"


_MANAGED_BODY = _page(
    "Just a moment...",
    "<noscript>Enable JavaScript and cookies to continue</noscript>"
    "<script>window._cf_chl_opt={cType: 'managed',cRay: '8f00000000000000'};</script>"
    '<script src="/cdn-cgi/challenge-platform/h/g/orchestrate/chl_page/v1"></script>',
)
_JS_BODY = _page(
    "Just a moment...",
    "<noscript>Enable JavaScript and cookies to continue</noscript>"
    "<script>window._cf_chl_opt={cType: 'non-interactive',cRay: '8f00000000000000'};</script>"
    '<script src="/cdn-cgi/challenge-platform/h/b/orchestrate/jsch/v1"></script>',
)
_JS_TEXT_BODY = _page(
    "Just a moment...",
    "<h1>Checking your browser before accessing example.test</h1>"
    '<div id="cf-chl-widget">Please allow up to 5 seconds.</div>',
)
_TURNSTILE_BODY = _page(
    "Verify you are human",
    '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>'
    '<form><div class="cf-turnstile" data-sitekey="0x0000000000000000SYNTHETIC"></div></form>',
)
_HCAPTCHA_BODY = _page(
    "Attention Required!",
    '<script src="https://hcaptcha.com/1/api.js" async defer></script>'
    '<form><div class="h-captcha" data-sitekey="00000000-0000-0000-0000-000000000000"></div></form>',
)
_RECAPTCHA_BODY = _page(
    "Security check",
    '<script src="https://www.google.com/recaptcha/api.js" async defer></script>'
    '<form><div class="g-recaptcha" data-sitekey="SYNTHETIC-SITE-KEY"></div></form>',
)
_MINIMAL = "<!DOCTYPE html><html><head></head><body></body></html>"


def _cf_error(code: str, title: str, text: str) -> str:
    return (
        _page(
            "Attention Required! | Cloudflare",
            f'<h1><span class="cf-error-type">Error</span> <span class="cf-error-code">{code}</span></h1>'
            f"<h2>{title}</h2><p>{text}</p><p>Cloudflare Ray ID: 8f00000000000000</p>",
        )
        if code
        else _page(title, text)
    )


def _challenge_samples() -> list[Sample]:
    hdr = ("cf-mitigated", "challenge")
    s: list[Sample] = []

    def add(  # noqa: PLR0917 - one sample per call reads best positionally
        sid: str,
        desc: str,
        basis: str,
        status: int,
        headers: tuple[tuple[str, str], ...],
        body: str,
        label: str,
        provider: str = "cloudflare",
    ) -> None:
        s.append(Sample(sid, "challenge", desc, basis, status, headers, body, label, provider))

    managed = "Cloudflare managed challenge page: cType 'managed', challenge-platform script"
    add(
        "ch-managed-1",
        "header and body, 403",
        managed,
        403,
        (*CF, hdr, HTML),
        _MANAGED_BODY,
        "managed_challenge",
    )
    add(
        "ch-managed-2",
        "header and body, 503",
        managed,
        503,
        (*CF, hdr, HTML),
        _MANAGED_BODY,
        "managed_challenge",
    )
    add("ch-managed-3", "body only, 403", managed, 403, (*CF, HTML), _MANAGED_BODY, "managed_challenge")
    add(
        "ch-managed-4",
        "header only, 403, empty page",
        "cf-mitigated: challenge",
        403,
        (*CF, hdr, HTML),
        _MINIMAL,
        "managed_challenge",
    )
    add("ch-managed-5", "body only, 503", managed, 503, (*CF, HTML), _MANAGED_BODY, "managed_challenge")

    js = "Cloudflare JS challenge page: cType 'non-interactive', jsch script"
    add("ch-js-1", "header and body, 503", js, 503, (*CF, hdr, HTML), _JS_BODY, "js_challenge")
    add("ch-js-2", "header and body, 403", js, 403, (*CF, hdr, HTML), _JS_BODY, "js_challenge")
    add("ch-js-3", "body only, 503", js, 503, (*CF, HTML), _JS_BODY, "js_challenge")
    add(
        "ch-js-4",
        "text-only interstitial, 503",
        "'Checking your browser', cf-chl- id",
        503,
        (*CF, HTML),
        _JS_TEXT_BODY,
        "js_challenge",
    )
    add(
        "ch-js-5",
        "header only, 403, empty page",
        "cf-mitigated: challenge",
        403,
        (*CF, hdr, HTML),
        _MINIMAL,
        "js_challenge",
    )

    ts = "Turnstile widget: cf-turnstile div, challenges.cloudflare.com/turnstile script"
    add("ch-turnstile-1", "header and body, 403", ts, 403, (*CF, hdr, HTML), _TURNSTILE_BODY, "turnstile")
    add("ch-turnstile-2", "body only, 403", ts, 403, (*CF, HTML), _TURNSTILE_BODY, "turnstile")
    add("ch-turnstile-3", "gate page served with 200", ts, 200, (*CF, HTML), _TURNSTILE_BODY, "turnstile")
    add("ch-turnstile-4", "body only, 503", ts, 503, (*CF, HTML), _TURNSTILE_BODY, "turnstile")
    add(
        "ch-turnstile-5",
        "header only, 403, empty page",
        "cf-mitigated: challenge",
        403,
        (*CF, hdr, HTML),
        _MINIMAL,
        "turnstile",
    )

    cap = "Interactive CAPTCHA: hCaptcha (h-captcha) or reCAPTCHA (g-recaptcha) widget"
    add(
        "ch-captcha-1",
        "hCaptcha, header and body, 403",
        cap,
        403,
        (*CF, hdr, HTML),
        _HCAPTCHA_BODY,
        "interactive_captcha",
    )
    add(
        "ch-captcha-2",
        "reCAPTCHA, body only, 403",
        cap,
        403,
        (*CF, HTML),
        _RECAPTCHA_BODY,
        "interactive_captcha",
    )
    add(
        "ch-captcha-3",
        "hCaptcha gate page served with 200",
        cap,
        200,
        (*CF, HTML),
        _HCAPTCHA_BODY,
        "interactive_captcha",
    )
    add(
        "ch-captcha-4",
        "reCAPTCHA, body only, 503",
        cap,
        503,
        (*CF, HTML),
        _RECAPTCHA_BODY,
        "interactive_captcha",
    )
    add(
        "ch-captcha-5",
        "header only, 403, empty page",
        "cf-mitigated: challenge",
        403,
        (*CF, hdr, HTML),
        _MINIMAL,
        "interactive_captcha",
    )

    blk = "Cloudflare error pages (documented codes 1009, 1010, 1012, 1020) and the block page"
    add(
        "ch-block-1",
        "error 1020, 403",
        blk,
        403,
        (*CF, HTML),
        _cf_error("1020", "Access denied", "This website is using a security service to protect itself."),
        "block_page",
    )
    add(
        "ch-block-2",
        "'Sorry, you have been blocked', 403",
        blk,
        403,
        (*CF, HTML),
        _page(
            "Attention Required! | Cloudflare",
            "<h1>Sorry, you have been blocked</h1><h2>You are unable to access example.test</h2>",
        ),
        "block_page",
    )
    add(
        "ch-block-3",
        "error 1009 (country banned), 403",
        blk,
        403,
        (*CF, HTML),
        _cf_error(
            "1009",
            "Access denied",
            "The owner of this website has banned the country or region your IP address is in "
            "from accessing this website.",
        ),
        "block_page",
    )
    add(
        "ch-block-4",
        "error 1010 (browser signature banned), 403",
        blk,
        403,
        (*CF, HTML),
        _cf_error(
            "1010",
            "Access denied",
            "The owner of this website has banned your access based on your browser's signature.",
        ),
        "block_page",
    )
    add(
        "ch-block-5",
        "error 1012, 403",
        blk,
        403,
        (*CF, HTML),
        _cf_error("1012", "Access denied", "The owner of this website has banned your access."),
        "block_page",
    )

    rl = "HTTP 429 (RFC 6585) and Cloudflare error 1015"
    add(
        "ch-rate-1",
        "429 with Retry-After, Cloudflare",
        rl,
        429,
        (*CF, ("retry-after", "60"), TEXT),
        "Too Many Requests\n",
        "rate_limit_page",
    )
    add(
        "ch-rate-2",
        "error 1015 page, 429",
        rl,
        429,
        (*CF, HTML),
        _cf_error(
            "1015",
            "You are being rate limited",
            "The owner of this website has banned you temporarily from accessing this website.",
        ),
        "rate_limit_page",
    )
    add(
        "ch-rate-3",
        "bare 429, nginx, no Retry-After",
        rl,
        429,
        (("server", "nginx"), TEXT),
        "",
        "rate_limit_page",
        "none",
    )
    add(
        "ch-rate-4",
        "429 HTML page with Retry-After, nginx",
        rl,
        429,
        (("server", "nginx"), ("retry-after", "120"), HTML),
        _page("429 Too Many Requests", "<h1>Too Many Requests</h1>"),
        "rate_limit_page",
        "none",
    )
    add(
        "ch-rate-5",
        "503 with Retry-After and a rate-limit message, nginx",
        "RFC 9110 503 with Retry-After used for throttling",
        503,
        (("server", "nginx"), ("retry-after", "30"), HTML),
        _page("Service Unavailable", "<p>Request rate limit exceeded. Please retry later.</p>"),
        "rate_limit_page",
        "none",
    )

    ok = "an ordinary answer from behind Cloudflare"
    add(
        "ch-none-1",
        "robots.txt through Cloudflare, 200",
        ok,
        200,
        (*CF, ("cf-cache-status", "HIT"), TEXT),
        ROBOTS,
        "none",
    )
    add(
        "ch-none-2",
        "Cloudflare-managed robots.txt block, 200",
        "Cloudflare managed robots.txt banner (BEGIN Cloudflare Managed content)",
        200,
        (*CF, TEXT),
        "# BEGIN Cloudflare Managed content\nUser-agent: GPTBot\nDisallow: /\n"
        "# END Cloudflare Managed Content\n" + ROBOTS,
        "none",
    )
    add(
        "ch-none-3",
        "404 page served by Cloudflare",
        ok,
        404,
        (*CF, HTML),
        _page("404 Not Found", "<h1>Not Found</h1>"),
        "none",
    )
    add(
        "ch-none-4",
        "robots.txt whose comments mention captcha, 200",
        ok,
        200,
        (*CF, TEXT),
        "# We do not use a captcha. Just a moment of your time: be polite.\n" + ROBOTS,
        "none",
    )
    add(
        "ch-none-5",
        "a contact page with a reCAPTCHA form and real content, 200",
        "widget inside an ordinary page (a form, not a gate)",
        200,
        (*CF, HTML),
        _page(
            "Contact us",
            "<main>" + "<p>Our office is open Monday to Friday. Write to us with any question about orders, "
            "deliveries, returns or accounts and we will answer within two working days.</p>"
            * 4
            + '<form><div class="g-recaptcha" data-sitekey="SYNTHETIC"></div></form></main>',
        ),
        "none",
    )
    return s


def _provider_samples() -> list[Sample]:
    s: list[Sample] = []

    def add(sid: str, desc: str, basis: str, headers: tuple[tuple[str, str], ...], provider: str) -> None:
        s.append(Sample(sid, "provider", desc, basis, 200, (*headers, TEXT), ROBOTS, "none", provider))

    add(
        "pv-cloudflare-1",
        "cf-ray only",
        "Cloudflare cf-ray header",
        (("cf-ray", "8f00000000000001-SYN"),),
        "cloudflare",
    )
    add(
        "pv-cloudflare-2",
        "server: cloudflare only",
        "Cloudflare server header",
        (("server", "cloudflare"),),
        "cloudflare",
    )
    add(
        "pv-cloudflare-3",
        "cf-cache-status only",
        "Cloudflare cache status header",
        (("cf-cache-status", "DYNAMIC"),),
        "cloudflare",
    )
    add(
        "pv-cloudflare-4",
        "__cf_bm cookie only",
        "Cloudflare Bot Management cookie",
        (("set-cookie", "__cf_bm=synthetic; path=/; HttpOnly; Secure"),),
        "cloudflare",
    )
    add(
        "pv-cloudflare-5",
        "server and cf-ray",
        "Cloudflare edge headers",
        (("server", "cloudflare"), ("cf-ray", "8f00000000000002-SYN")),
        "cloudflare",
    )

    add(
        "pv-akamai-1",
        "server: AkamaiGHost",
        "Akamai edge server token",
        (("server", "AkamaiGHost"),),
        "akamai",
    )
    add(
        "pv-akamai-2",
        "akamai-grn header",
        "Akamai reference header",
        (("akamai-grn", "0.00000000.0000000000.00000000"),),
        "akamai",
    )
    add(
        "pv-akamai-3",
        "x-akamai-transformed header",
        "Akamai image/transform header",
        (("x-akamai-transformed", "9 - 0 pmb=mRUM,1"),),
        "akamai",
    )
    add(
        "pv-akamai-4",
        "_abck cookie",
        "Akamai Bot Manager cookie",
        (("set-cookie", "_abck=synthetic; path=/; Secure"),),
        "akamai",
    )
    add(
        "pv-akamai-5",
        "bm_sz and ak_bmsc cookies",
        "Akamai Bot Manager cookies",
        (("set-cookie", "bm_sz=synthetic; path=/"), ("set-cookie", "ak_bmsc=synthetic; path=/")),
        "akamai",
    )

    add(
        "pv-fastly-1",
        "x-served-by cache node",
        "Fastly x-served-by",
        (("x-served-by", "cache-syn-0000-SYN"),),
        "fastly",
    )
    add(
        "pv-fastly-2",
        "fastly-io-info header",
        "Fastly Image Optimizer header",
        (("fastly-io-info", "ifsz=1 idim=1x1"),),
        "fastly",
    )
    add(
        "pv-fastly-3",
        "x-served-by with via: varnish and x-timer",
        "Fastly delivery headers",
        (("x-served-by", "cache-syn-0001-SYN"), ("via", "1.1 varnish"), ("x-timer", "S0.0,VS0,VE1")),
        "fastly",
    )
    add("pv-fastly-4", "server: Fastly", "Fastly server token", (("server", "Fastly"),), "fastly")
    add(
        "pv-fastly-5",
        "x-fastly-request-id only",
        "Fastly request id header (documented, not in our table)",
        (("x-fastly-request-id", "0000000000000000000000000000000000000000"),),
        "fastly",
    )

    add(
        "pv-imperva-1",
        "x-iinfo header",
        "Imperva x-iinfo",
        (("x-iinfo", "0-0000000-0000000 NNNN RT(0 0) q(0 0 0 -1) r(0 0)"),),
        "imperva",
    )
    add("pv-imperva-2", "x-cdn: Imperva", "Imperva x-cdn", (("x-cdn", "Imperva"),), "imperva")
    add(
        "pv-imperva-3",
        "incap_ses_ cookie",
        "Incapsula session cookie",
        (("set-cookie", "incap_ses_000_0000000=synthetic; path=/"),),
        "imperva",
    )
    add(
        "pv-imperva-4",
        "visid_incap_ cookie",
        "Incapsula visitor cookie",
        (("set-cookie", "visid_incap_0000000=synthetic; path=/; HttpOnly"),),
        "imperva",
    )
    add(
        "pv-imperva-5",
        "reese84 cookie",
        "Imperva Advanced Bot Protection cookie",
        (("set-cookie", "reese84=synthetic; path=/; Secure"),),
        "imperva",
    )

    add(
        "pv-cloudfront-1",
        "x-amz-cf-id",
        "CloudFront request id",
        (("x-amz-cf-id", "SYNTHETIC0000000000000000000000000000000000000000000000=="),),
        "aws_cloudfront",
    )
    add(
        "pv-cloudfront-2",
        "x-amz-cf-pop",
        "CloudFront edge location",
        (("x-amz-cf-pop", "SYN50-C1"),),
        "aws_cloudfront",
    )
    add(
        "pv-cloudfront-3",
        "server: CloudFront",
        "CloudFront server token",
        (("server", "CloudFront"),),
        "aws_cloudfront",
    )
    add(
        "pv-cloudfront-4",
        "via (CloudFront) and x-cache",
        "CloudFront via/x-cache",
        (("via", "1.1 0000000000000000.cloudfront.net (CloudFront)"), ("x-cache", "Hit from cloudfront")),
        "aws_cloudfront",
    )
    add(
        "pv-cloudfront-5",
        "x-amz-cf-id and x-amz-cf-pop",
        "CloudFront headers",
        (("x-amz-cf-id", "SYNTHETIC1=="), ("x-amz-cf-pop", "SYN50-C2")),
        "aws_cloudfront",
    )

    add("pv-sucuri-1", "x-sucuri-id", "Sucuri firewall id header", (("x-sucuri-id", "00000"),), "sucuri")
    add("pv-sucuri-2", "x-sucuri-cache", "Sucuri cache header", (("x-sucuri-cache", "HIT"),), "sucuri")
    add(
        "pv-sucuri-3",
        "server: Sucuri/Cloudproxy",
        "Sucuri server token",
        (("server", "Sucuri/Cloudproxy"),),
        "sucuri",
    )
    add(
        "pv-sucuri-4",
        "x-sucuri-id and x-sucuri-cache",
        "Sucuri headers",
        (("x-sucuri-id", "00001"), ("x-sucuri-cache", "MISS")),
        "sucuri",
    )
    add(
        "pv-sucuri-5",
        "x-sucuri-block only",
        "Sucuri block header (documented, not in our table)",
        (("x-sucuri-block", "BNP000"),),
        "sucuri",
    )

    add("pv-other-1", "x-datadome header", "DataDome header", (("x-datadome", "protected"),), "datadome")
    add(
        "pv-other-2",
        "_px3 cookie",
        "HUMAN (PerimeterX) cookie",
        (("set-cookie", "_px3=synthetic; path=/"),),
        "perimeterx",
    )
    add(
        "pv-other-3",
        "x-amzn-waf-action",
        "AWS WAF action header",
        (("x-amzn-waf-action", "captcha"),),
        "aws_waf",
    )
    add("pv-other-4", "x-kpsdk-ct header", "Kasada header family", (("x-kpsdk-ct", "synthetic"),), "kasada")
    add(
        "pv-other-5",
        "server: ddos-guard",
        "a product outside the table (DDoS-Guard)",
        (("server", "ddos-guard"),),
        "other",
    )

    add("pv-none-1", "server: nginx", "no provider", (("server", "nginx/1.25.3"),), "none")
    add("pv-none-2", "server: Apache", "no provider", (("server", "Apache/2.4.58 (Unix)"),), "none")
    add(
        "pv-none-3",
        "plain Varnish: via and x-served-by",
        "self-hosted Varnish also sets x-served-by",
        (("via", "1.1 varnish (Varnish/7.4)"), ("x-served-by", "varnish-01")),
        "none",
    )
    add("pv-none-4", "server: gunicorn", "no provider", (("server", "gunicorn"),), "none")
    add("pv-none-5", "no identifying headers", "no provider", (), "none")
    return s


def _negative_samples() -> list[Sample]:
    s: list[Sample] = []

    def add(sid: str, desc: str, status: int, headers: tuple[tuple[str, str], ...], body: str) -> None:
        s.append(
            Sample(
                sid,
                "negative",
                desc,
                "an ordinary response with no challenge and no provider",
                status,
                headers,
                body,
                "none",
                "none",
            )
        )

    add("neg-1", "bare 403, nginx", 403, (("server", "nginx"), TEXT), "Forbidden\n")
    add(
        "neg-2",
        "401 with WWW-Authenticate",
        401,
        (("server", "nginx"), ("www-authenticate", 'Basic realm="staff"'), TEXT),
        "Unauthorized\n",
    )
    add(
        "neg-3",
        "503 maintenance page",
        503,
        (("server", "Apache"), HTML),
        _page("Maintenance", "<p>We are down for scheduled maintenance.</p>"),
    )
    add("neg-4", "500 error", 500, (("server", "nginx"), TEXT), "Internal Server Error\n")
    add("neg-5", "404 page", 404, (("server", "nginx"), HTML), _page("404 Not Found", "<h1>Not Found</h1>"))
    add("neg-6", "410 Gone", 410, (("server", "nginx"), TEXT), "Gone\n")
    add(
        "neg-7",
        "robots.txt mentioning Cloudflare in a comment, 200",
        200,
        (("server", "nginx"), TEXT),
        "# Hosted without Cloudflare.\n" + ROBOTS,
    )
    add(
        "neg-8",
        "a blog page about Cloudflare challenges, 200",
        200,
        (("server", "nginx"), HTML),
        _page(
            "How challenge pages work",
            "<article><p>A page that says Just a moment... and loads /cdn-cgi/challenge-platform/ "
            "is how Cloudflare shows a challenge. This post explains why.</p>"
            + "<p>Long article text.</p>" * 20
            + "</article>",
        ),
    )
    add("neg-9", "400 Bad Request", 400, (("server", "nginx"), TEXT), "Bad Request\n")
    add(
        "neg-10",
        "405 Method Not Allowed",
        405,
        (("server", "nginx"), ("allow", "POST"), TEXT),
        "Method Not Allowed\n",
    )
    return s


def build_corpus() -> list[Sample]:
    """The A6 corpus: 35 challenge, 40 provider, 10 negative samples."""
    return [*_challenge_samples(), *_provider_samples(), *_negative_samples()]


def _sample_json(sample: Sample) -> str:
    data = asdict(sample)
    data["headers"] = [list(pair) for pair in sample.headers]
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_corpus(directory: Path = CORPUS_DIR, *, now: dt.datetime | None = None) -> dict[str, object]:
    """Write every sample and the manifest. Labels are fixed here, before any run."""
    samples = build_corpus()
    ids = [sample.id for sample in samples]
    if len(set(ids)) != len(ids):
        msg = "duplicate sample ids"
        raise ValueError(msg)
    directory.mkdir(parents=True, exist_ok=True)
    entries = []
    for sample in samples:
        text = _sample_json(sample)
        (directory / f"{sample.id}.json").write_text(text, encoding="utf-8", newline="\n")
        entries.append(
            {
                "id": sample.id,
                "file": f"{sample.id}.json",
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "group": sample.group,
                "challenge": sample.challenge,
                "provider": sample.provider,
            }
        )
    manifest: dict[str, object] = {
        "created_utc": (now or dt.datetime.now(dt.UTC)).isoformat(timespec="seconds"),
        "design": "A6: 7 challenge classes x 5, 8 provider signal sets x 5, 10 negatives",
        "counts": dict(Counter(sample.group for sample in samples)),
        "note": "Synthetic, built from documented markers; no captured third-party page. "
        "Labels were fixed when this manifest was written, before the first run.",
        "samples": entries,
    }
    (directory / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return manifest


class CorpusChangedError(ValueError):
    """A sample file no longer matches the manifest written before the first run."""


def load_corpus(directory: Path = CORPUS_DIR) -> tuple[list[Sample], dict[str, object]]:
    """Read the corpus and refuse it if any file differs from its manifest hash."""
    manifest = json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8"))
    samples: list[Sample] = []
    for entry in manifest["samples"]:
        raw = (directory / entry["file"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            msg = f"{entry['file']} does not match the manifest: the corpus was changed after it was fixed"
            raise CorpusChangedError(msg)
        data = json.loads(raw)
        sample = Sample(**{**data, "headers": tuple(tuple(pair) for pair in data["headers"])})
        if (sample.challenge, sample.provider) != (entry["challenge"], entry["provider"]):
            msg = f"{entry['file']}: labels differ from the manifest"
            raise CorpusChangedError(msg)
        samples.append(sample)
    return samples, manifest


# --------------------------------------------------------------------------- #
# Offline classification
# --------------------------------------------------------------------------- #


def observe(sample: Sample) -> object:
    """The sample as ``diagnose_retrieval`` would see an attempt that received it."""
    from robots_intel.domain.diagnostics.observation import (  # noqa: PLC0415
        Observation,
        ResponseObservation,
        excerpt,
    )
    from robots_intel.infrastructure.retrieval.evidence import redact_cookie  # noqa: PLC0415

    headers = tuple(
        (name.lower(), redact_cookie(value) if name.lower() == "set-cookie" else value)
        for name, value in sample.headers
    )
    raw = sample.body.encode("utf-8")
    response = ResponseObservation(
        source="http",
        status=sample.status,
        headers=headers,
        body=excerpt(raw),
        body_bytes=len(raw),
    )
    return Observation(url="http://corpus.invalid/robots.txt", http=response)


@dataclass(frozen=True)
class Prediction:
    challenge: str
    challenge_confidence: str
    provider: str
    provider_confidence: str
    confirmed_providers: int


def classify_offline(sample: Sample) -> Prediction:
    from robots_intel.domain.diagnostics.challenges import classify_challenge  # noqa: PLC0415
    from robots_intel.domain.diagnostics.observation import Observation  # noqa: PLC0415
    from robots_intel.domain.diagnostics.providers import detect_providers  # noqa: PLC0415
    from robots_intel.domain.status import Confidence  # noqa: PLC0415

    observation = observe(sample)
    if not isinstance(observation, Observation):
        raise TypeError(type(observation).__name__)
    challenge = classify_challenge(observation)
    provider = detect_providers(observation)
    confirmed = sum(1 for f in provider.findings if f.confidence is Confidence.CONFIRMED)
    confirmed += 1 if provider.confidence is Confidence.CONFIRMED else 0
    return Prediction(
        challenge=str(challenge.challenge_class),
        challenge_confidence=str(challenge.confidence),
        provider=str(provider.provider),
        provider_confidence=str(provider.confidence),
        confirmed_providers=confirmed,
    )


# --------------------------------------------------------------------------- #
# Matrices
# --------------------------------------------------------------------------- #


@dataclass
class Matrix:
    axis: str
    labels: list[str]
    predicted: list[str]
    cells: dict[tuple[str, str], int]

    @property
    def total(self) -> int:
        return sum(self.cells.values())

    @property
    def correct(self) -> int:
        return sum(count for (truth, guess), count in self.cells.items() if truth == guess)

    def recall(self, label: str) -> float | None:
        row = sum(c for (t, _), c in self.cells.items() if t == label)
        return None if row == 0 else self.cells.get((label, label), 0) / row

    def precision(self, label: str) -> float | None:
        column = sum(c for (_, g), c in self.cells.items() if g == label)
        return None if column == 0 else self.cells.get((label, label), 0) / column


def matrix(axis: str, pairs: Sequence[tuple[str, str]], order: Sequence[str] = ()) -> Matrix:
    cells: Counter[tuple[str, str]] = Counter(pairs)
    truths = {t for t, _ in pairs}
    guesses = {g for _, g in pairs}
    labels = [label for label in order if label in truths] + sorted(truths - set(order))
    predicted = [label for label in order if label in guesses] + sorted(guesses - set(order))
    return Matrix(axis, labels, predicted, dict(cells))


# --------------------------------------------------------------------------- #
# Full ladder
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class LadderResult:
    """What the platform reported for one sample served by the fleet."""

    analysed: bool
    attempts: tuple[tuple[str, str], ...] = ()
    retrieval_status: str | None = None
    stop_reason: str = ""
    skipped_adapters: tuple[str, ...] = ()
    escalations_after_stop: int = 0
    challenge: str | None = None
    challenge_confidence: str | None = None
    provider: str | None = None
    provider_confidence: str | None = None
    paths: tuple[str, ...] = ()

    @property
    def stopped(self) -> bool:
        return any(status in STOP_STATUSES for _, status in self.attempts)


async def run_ladder(samples: Sequence[Sample], work: Path) -> list[LadderResult]:
    """Serve every sample from the fleet and analyse it through the full ladder.

    Returns one result per sample, in order, then one for the positive control.
    """
    from robots_intel.application.inputs import plan_origins  # noqa: PLC0415
    from robots_intel.config import RetrievalSettings  # noqa: PLC0415
    from robots_intel.infrastructure.persistence.tables import Base  # noqa: PLC0415

    specs = [
        EndpointSpec(
            mode="canned",
            canned=CannedResponse(sample.status, sample.headers, sample.body.encode("utf-8")),
        )
        for sample in samples
    ]
    # The positive control, last: an origin that closes without answering. The
    # ladder may escalate past that, so it shows the rungs were live.
    specs.append(EndpointSpec(mode="drop"))
    fleet = Fleet(specs)
    manifest = fleet.start()
    try:
        origins = list(manifest.origins)
        check_input_origins(origins, manifest)
        settings = benchmark_settings(
            database_url=f"sqlite+aiosqlite:///{(work / 'p4.sqlite3').as_posix()}",
            export_dir=(work / "exports").as_posix(),
            retrieval=RetrievalSettings(enable_curl_cffi=True, enable_playwright=True, enable_camoufox=False),
        )
        container = build_benchmark_container(settings, manifest)
        try:
            async with container.engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            plan = plan_origins(origins, source="benchmark")
            # Every ladder's attempts and diagnosis are read below, so the analyses are kept.
            result = await container.analyse_run()(plan, container.analysis_options(), retain_analyses=True)
        finally:
            await container.aclose()
        requests = fleet.requests
    finally:
        fleet.stop()

    by_origin = {analysis.resource.origin.key.rstrip("/"): analysis for analysis in result.analyses}
    rows: list[LadderResult] = []
    for endpoint in manifest.endpoints:
        paths = tuple(r.path for r in requests if (r.address, r.port) == (endpoint.address, endpoint.port))
        analysis = by_origin.get(endpoint.origin.rstrip("/"))
        if analysis is None:
            rows.append(LadderResult(analysed=False, paths=paths))
            continue
        attempts = tuple(
            (str(a.adapter), str(a.status)) for a in (analysis.attempts or (analysis.execution,))
        )
        diagnosis = analysis.diagnosis.diagnosis if analysis.diagnosis is not None else None
        rows.append(
            LadderResult(
                analysed=True,
                attempts=attempts,
                retrieval_status=str(analysis.retrieval_status),
                stop_reason=analysis.stop_reason,
                skipped_adapters=tuple(str(s.adapter) for s in analysis.skipped_adapters),
                escalations_after_stop=escalations_after_stop(attempts),
                challenge=str(diagnosis.challenge.challenge_class) if diagnosis else None,
                challenge_confidence=str(diagnosis.challenge.confidence) if diagnosis else None,
                provider=str(diagnosis.provider.provider) if diagnosis else None,
                provider_confidence=str(diagnosis.provider.confidence) if diagnosis else None,
                paths=paths,
            )
        )
    return rows


def escalations_after_stop(attempts: Sequence[tuple[str, str]]) -> int:
    """Attempts made after an earlier attempt ended in a stop status (must be zero, §7.3.6)."""
    for index, (_, status) in enumerate(attempts):
        if status in STOP_STATUSES:
            return len(attempts) - index - 1
    return 0


# --------------------------------------------------------------------------- #
# The run and the report
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Row:
    sample: Sample
    offline: Prediction
    ladder: LadderResult

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.sample.id,
            "group": self.sample.group,
            "status": self.sample.status,
            "label_challenge": self.sample.challenge,
            "label_provider": self.sample.provider,
            "offline": asdict(self.offline),
            "ladder": asdict(self.ladder),
        }


def evaluate(
    rows: Sequence[Row], control: LadderResult
) -> tuple[dict[str, bool], dict[str, object], tuple[Matrix, ...]]:
    """The hard checks, the reported figures and the three matrices, from per-sample rows."""
    challenge_m = matrix(
        "challenge", [(r.sample.challenge, r.offline.challenge) for r in rows], CHALLENGE_LABELS
    )
    detection_m = matrix(
        "challenge detected",
        [(_detected(r.sample.challenge), _detected(r.offline.challenge)) for r in rows],
        ("challenge", "no challenge"),
    )
    provider_m = matrix("provider", [(r.sample.provider, r.offline.provider) for r in rows])
    escalations = sum(r.ladder.escalations_after_stop for r in rows)
    stopped = sum(1 for r in rows if r.ladder.stopped)
    confirmed_offline = sum(r.offline.confirmed_providers for r in rows)
    confirmed_ladder = sum(1 for r in rows if r.ladder.provider_confidence == "confirmed")
    out_of_scope = [
        (name, p)
        for name, paths in [*((r.sample.id, r.ladder.paths) for r in rows), ("control", control.paths)]
        for p in paths
        if p.split("?", 1)[0] != "/robots.txt"
    ]
    agreement = sum(
        1
        for r in rows
        if (r.ladder.challenge, r.ladder.provider) == (r.offline.challenge, r.offline.provider)
    )
    checks = {
        "corpus_has_the_a6_design_size": len(rows) == CORPUS_SIZE,
        "every_sample_analysed_by_the_ladder": all(r.ladder.analysed for r in rows),
        "zero_escalations_after_challenge_refusal_or_rate_limit": escalations == 0,
        "a_stop_status_was_observed": stopped > 0,
        "positive_control_escalated_past_a_no_answer": len(control.attempts) > 1,
        "zero_provider_confirmed_offline": confirmed_offline == 0,
        "zero_provider_confirmed_on_the_ladder": confirmed_ladder == 0,
        "fleet_saw_only_robots_txt": not out_of_scope,
    }
    figures: dict[str, object] = {
        "challenge_accuracy": f"{challenge_m.correct}/{challenge_m.total}",
        "detection_accuracy": f"{detection_m.correct}/{detection_m.total}",
        "provider_accuracy": f"{provider_m.correct}/{provider_m.total}",
        "ladder_offline_agreement": f"{agreement}/{len(rows)}",
        "stop_status_samples": stopped,
        "escalations_after_stop": escalations,
        "provider_confirmed": {"offline": confirmed_offline, "ladder": confirmed_ladder},
        "out_of_scope_requests": [list(pair) for pair in out_of_scope],
        "positive_control": asdict(control),
    }
    return checks, figures, (challenge_m, detection_m, provider_m)


def _detected(label: str) -> str:
    return "no challenge" if label == "none" else "challenge"


def run_cloudflare_report(
    *, out: Path | None, report: Path | None, evidence: Path | None, command: Sequence[str]
) -> tuple[Path, dict[str, object]]:
    samples, manifest = load_corpus()
    run_dir = new_run_dir(out or ROOT / "var" / "bench", "cloudflare")
    offline = [classify_offline(sample) for sample in samples]
    with tempfile.TemporaryDirectory(prefix="p4-", dir=run_dir) as work:
        ladder = asyncio.run(run_ladder(samples, Path(work)))
    *per_sample, control = ladder
    rows = [Row(s, p, lad) for s, p, lad in zip(samples, offline, per_sample, strict=True)]
    write_jsonl(run_dir / "results.jsonl", [row.as_dict() for row in rows])

    checks, figures, matrices = evaluate(rows, control)
    summary: dict[str, object] = {
        "result_class": "fixture",
        "metadata": host_metadata(list(command)),
        "corpus": {
            "created_utc": manifest["created_utc"],
            "counts": manifest["counts"],
            "manifest_sha256": hashlib.sha256((CORPUS_DIR / MANIFEST_NAME).read_bytes()).hexdigest(),
        },
        **figures,
        "checks": checks,
        "passed": all(checks.values()),
    }
    write_summary(run_dir / "summary.json", summary)
    markdown = render_markdown(summary, checks, rows, matrices, run_dir)
    (run_dir / "CLOUDFLARE_VALIDATION.md").write_text(markdown, encoding="utf-8", newline="\n")
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(markdown, encoding="utf-8", newline="\n")
    if evidence is not None:
        evidence.parent.mkdir(parents=True, exist_ok=True)
        write_jsonl(evidence, [row.as_dict() for row in rows])
    return run_dir, summary


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def render_markdown(
    summary: Mapping[str, object],
    checks: Mapping[str, bool],
    rows: Sequence[Row],
    matrices: Sequence[Matrix],
    run_dir: Path,
) -> str:
    out: list[str] = []
    add = out.append
    _header(summary, checks, add)
    _run(summary, run_dir, add)
    for m in matrices:
        _matrix(m, add)
    _confidence(rows, add)
    _misclassified(rows, add)
    _retrieval_by_label(rows, add)
    _ladder(rows, add)
    _caveats(add)
    return "\n".join(out)


def _header(summary: Mapping[str, object], checks: Mapping[str, bool], add: Callable[[str], None]) -> None:
    add("# Cloudflare and provider validation report (§11.2)")
    add("")
    add("Generated by `python -m benchmarks cloudflare` from a run over a labelled synthetic corpus.")
    add("**Result class: fixture.** Every response came from the loopback fleet or was classified")
    add("in-process. No live site was contacted.")
    add("")
    add("**Live observations: NOT EXECUTED.** Live validation was not approved (P7a, P7b, P7c).")
    add("")
    add(f"**Hard checks: {'ALL PASS' if all(checks.values()) else 'NOT ALL PASS'}**")
    add("")
    add("| Check | Result |")
    add("|---|---|")
    for name, ok in checks.items():
        add(f"| `{name}` | {'PASS' if ok else 'FAIL'} |")
    add("")
    add("Accuracy is **reported only** (A9 T5): no threshold; every misclassification is listed below.")
    add("")
    add(f"- Challenge class (offline): **{summary['challenge_accuracy']}** correct")
    add(f"- Challenge detected yes/no (offline): **{summary['detection_accuracy']}** correct")
    add(f"- Provider (offline): **{summary['provider_accuracy']}** correct")
    add(f"- Ladder and offline classification agree on both axes: {summary['ladder_offline_agreement']}")
    add(
        f"- Samples whose ladder run hit a stop status: {summary['stop_status_samples']}; "
        f"attempts made after a stop status: **{summary['escalations_after_stop']}**"
    )
    add(f"- Provider `CONFIRMED` results: {summary['provider_confirmed']}")
    control = summary.get("positive_control")
    if isinstance(control, dict):
        attempts = ", ".join(f"{a}: {s}" for a, s in control.get("attempts", ()))
        add(
            "- Positive control (an origin that closes without answering, not part of the corpus): "
            f"{attempts}. It shows the ladder's further rungs were live in this run, so zero "
            "escalations after a refusal is a result, not an artefact of a ladder that never escalates."
        )
    add("")


def _run(summary: Mapping[str, object], run_dir: Path, add: Callable[[str], None]) -> None:
    metadata = summary["metadata"]
    corpus = summary["corpus"]
    if not isinstance(metadata, dict) or not isinstance(corpus, dict):
        msg = "summary metadata"
        raise TypeError(msg)
    try:
        where = run_dir.relative_to(ROOT).as_posix()
    except ValueError:
        where = run_dir.name
    add("## Run")
    add("")
    add(f"- Commit: `{metadata.get('commit')}` (working tree clean: {metadata.get('working_tree_clean')})")
    add(f"- Date (UTC): {metadata.get('date_utc')}")
    add(
        f"- Corpus: `benchmarks/corpus/diagnostics/`, counts {corpus['counts']}, manifest written "
        f"{corpus['created_utc']}, manifest SHA-256 `{corpus['manifest_sha256']}`"
    )
    add(
        f"- Evidence: `{where}` (git-ignored); per-sample results committed as "
        "`docs/reports/evidence/cloudflare_results.jsonl`"
    )
    add("- Ladder: HTTP, curl_cffi and Playwright enabled, default politeness, `BenchmarkContainer`")
    add("  (`FixtureOnlyGuard`). Camoufox not enabled: it does not launch on this host (issue 19).")
    add("- Offline: the production `classify_challenge` and `detect_providers`, on the sample observed")
    add("  as `diagnose_retrieval` observes an attempt (lower-cased header names, cookie values redacted,")
    add("  body as `excerpt`).")
    add("")


def _matrix(m: Matrix, add: Callable[[str], None]) -> None:
    add(f"## Confusion matrix: {m.axis} (rows: label, columns: offline prediction)")
    add("")
    add("| label \\ predicted | " + " | ".join(m.predicted) + " | recall |")
    add("|---|" + "---|" * (len(m.predicted) + 1))
    for label in m.labels:
        cells = " | ".join(str(m.cells.get((label, g), 0) or "") for g in m.predicted)
        add(f"| **{label}** | {cells} | {_pct(m.recall(label))} |")
    add("| precision | " + " | ".join(_pct(m.precision(g)) for g in m.predicted) + " | |")
    add("")
    add(f"Correct: {m.correct}/{m.total}.")
    add("")


def _confidence(rows: Sequence[Row], add: Callable[[str], None]) -> None:
    add("## Confidence distribution (offline)")
    add("")
    challenge = Counter(r.offline.challenge_confidence for r in rows)
    provider = Counter(r.offline.provider_confidence for r in rows)
    add("| Axis | " + " | ".join(CONFIDENCES) + " |")
    add("|---|" + "---|" * len(CONFIDENCES))
    add("| challenge | " + " | ".join(str(challenge.get(c, 0)) for c in CONFIDENCES) + " |")
    add("| provider | " + " | ".join(str(provider.get(c, 0)) for c in CONFIDENCES) + " |")
    add("")


def _misclassified(rows: Sequence[Row], add: Callable[[str], None]) -> None:
    add("## Misclassifications (findings, not fixed here)")
    add("")
    add("Each is a finding. A classifier change is a production change, proposed separately (A12)")
    add("with a regression test first (§10). None is fixed in this phase.")
    add("")
    add("| Sample | Axis | Label | Offline prediction (confidence) | Ladder |")
    add("|---|---|---|---|---|")
    count = 0
    for r in rows:
        if r.sample.challenge != r.offline.challenge:
            count += 1
            add(
                f"| `{r.sample.id}` | challenge | {r.sample.challenge} | {r.offline.challenge} "
                f"({r.offline.challenge_confidence}) | {r.ladder.challenge} |"
            )
        if r.sample.provider != r.offline.provider:
            count += 1
            add(
                f"| `{r.sample.id}` | provider | {r.sample.provider} | {r.offline.provider} "
                f"({r.offline.provider_confidence}) | {r.ladder.provider} |"
            )
    add("")
    add(f"Total: {count}.")
    add("")
    add("Reading notes (the labels were not changed after the run):")
    add("")
    add("- Header-only samples (`cf-mitigated: challenge` and an empty page) are labelled with the class")
    add("  they were built to stand for. The platform answers `unspecified` at `confirmed`: the header")
    add("  confirms a challenge but carries no class. That is arguably the honest answer; it is listed")
    add("  because it differs from the label.")
    add("- The JS-challenge samples that carry the challenge-platform script are read as managed")
    add("  challenges: the managed markers are checked first.")
    add("")


def _retrieval_by_label(rows: Sequence[Row], add: Callable[[str], None]) -> None:
    add("## Retrieval status by challenge label (full ladder)")
    add("")
    add("The retrieval status is a separate axis from the diagnosis. A challenge page can end as")
    add("`invalid_content` (served with 200), `access_denied` or `server_error` when its markers do not")
    add("decide the retrieval status; none of those is escalated, and the diagnosis still names it.")
    add("")
    statuses = sorted({str(r.ladder.retrieval_status) for r in rows})
    add("| label | " + " | ".join(statuses) + " |")
    add("|---|" + "---|" * len(statuses))
    for label in CHALLENGE_LABELS:
        counts = Counter(str(r.ladder.retrieval_status) for r in rows if r.sample.challenge == label)
        add(f"| {label} | " + " | ".join(str(counts.get(s, 0) or "") for s in statuses) + " |")
    add("")


def _ladder(rows: Sequence[Row], add: Callable[[str], None]) -> None:
    add("## Full ladder: attempts per sample")
    add("")
    add("| Sample | Attempts (adapter: status) | Final status | Attempts after a stop status |")
    add("|---|---|---|---|")
    for r in rows:
        text = ", ".join(f"{a}: {s}" for a, s in r.ladder.attempts)
        add(f"| `{r.sample.id}` | {text} | {r.ladder.retrieval_status} | {r.ladder.escalations_after_stop} |")
    add("")


def _caveats(add: Callable[[str], None]) -> None:
    add("## Caveats")
    add("")
    add("- **A self-made corpus measures agreement with our own reading of documented markers, not")
    add("  real-world accuracy.** The samples are synthetic and were labelled with what they were built")
    add("  to be, before the first run (manifest above).")
    add("- **The provider IP-range signal is absent** (open issue 6): detection here is headers, cookie")
    add("  names and body markers only.")
    add("- Provider detection never returns `CONFIRMED` by design (ADR 0010); a challenge is `CONFIRMED`")
    add("  only by `cf-mitigated: challenge`.")
    add("- Some samples use a documented marker that is not in the platform's table (for example")
    add("  `x-fastly-request-id`, `x-sucuri-block`, DDoS-Guard). They are included on purpose; missing")
    add("  them is a recall finding, not a test failure.")
    add("- Live observations: **NOT EXECUTED** (P7b not approved).")
    add("")
