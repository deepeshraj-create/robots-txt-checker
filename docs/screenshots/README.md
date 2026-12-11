# Dashboard screenshots (brief §13 item 17)

These twelve images were captured by the Playwright end-to-end test
`tests/e2e/test_dashboard_browser.py` (`uv run pytest -m browser tests/e2e/test_dashboard_browser.py`)
on 2026-12-11 at 07:04:47 UTC, against a scratch database and the loopback fixture server. They are
real captures, not mock-ups. The origin shown (`127.0.0.1:<port>`) is the test's own fixture
server; no real site was contacted.

The test wrote them to `var/screenshots/e2e-20261211T070447Z-27040-df1949/` (a new directory per
run; nothing is overwritten). They were copied here unchanged so that a release built from the
repository carries them: `var/` is ignored by git. Every image was checked before copying for
local paths, user names, keys and tokens; none appears.

| File | Page | SHA-256 |
|---|---|---|
| `01-overview.png` | Overview | `a1cba03538746609e078714a363501dadb41653f1a73fe77eb19b8530c3f329e` |
| `02-new-analysis.png` | New analysis (paste or upload) | `5811e9f94f866d3da5dffa3322f2fc79eada2cd54b25ff76f3e56072b26efd4d` |
| `03-review.png` | Review before a run starts | `8c98e8154362486907ca3e0f2e6b0ac1b38100aa050de3ae606874cc43215a25` |
| `04-run-results.png` | Run results: retrieval, User-Agent match, Allow / Disallow (ours / whole file), Sitemaps (ADR 0035) \* | `2f943cdd8b9da39d3dcd7c57869f45d0be450891861096671ba1fb9b21fdcde4` |
| `05-tab-01-overview.png` | Origin: overview tab, with the "Our crawler" section (ADR 0035) \* | `de2cbb4390578dc0ad1a4118d254b7e69d29975e1cd82d83dfcb3162f56e23e3` |
| `05-tab-02-groups.png` | Origin: user-agent groups | `9c0354271db06e4a3b025ad14ad874ae16a6b99df2e4a30bb25922362ab2f970` |
| `05-tab-05-bots.png` | Origin: bot-specific policies | `47e7b368123393662d99f58a97111ec4136f937af0a2db45ee17ddb99d0f4c0b` |
| `05-tab-10-raw.png` | Origin: raw robots.txt | `c60e6d9b1c9f99994b3488d38fe36b602bb3559bf9c8cd8c6f96a79e46b87f7b` |
| `05-tab-11-retrieval.png` | Origin: retrieval diagnostics and attempts | `a5070beb3aed47f8aa2585e3e23cd55a75d29d82600f56dad150183658c26a02` |
| `05-tab-12-warnings.png` | Origin: warnings | `097d4cf808e76ec95cc610693f5943e5a7007c42460ab365a9766b7424cc9ad3` |
| `06-exports.png` | Exports | `3357bc3a1e2db1af6d35afc2057479bfc2b0ceca83fb010b08b6ed4930b254f9` |
| `07-system-health.png` | System health, adapters, browser configuration | `d24259f2c48c2f94bf8e9c0f11a1d0b9aaf7e15e4c89e1accf1f9f8e179d4a48` |

\* **Recaptured 2026-12-11 at 15:56:14 UTC** by the same test, after ADR 0035 added our crawler's
User-Agent match, from `var/screenshots/e2e-20261211T155614Z-24044-302ff0/`. The other ten
images are from the 07:04:47 UTC run and were not changed. The ten older images show run
`run_01M9HYPD3FJHVK12TGTRSFMD5S` and port 49374; the two recaptured ones show
`run_01M9JX3G1EP2VA5E54MRB7V4K7` and port 64679. Both runs used the same fixture file. The
recaptured images were checked for local paths, user names, keys and tokens; none appears.

The system page shows the default placeholder contact URL warning and
`allow_private_addresses` enabled: both are the test's scratch settings, needed to reach the
loopback fixture, and are not a production configuration.
