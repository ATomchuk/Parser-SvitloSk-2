---
name: hoe-source-spike
description: >-
  Runbook for live inspection of hoe.com.ua (robots.txt, /shutdown/all,
  POST /shutdown/eventlist, GPV page, news feed) and capturing raw fixtures
  with meta.json under tests/fixtures/raw/.
---

# `hoe.com.ua` Source Spike & Fixture Capture

## When to Use
- Before implementing or modifying any HTML selector, form payload, or parser pattern for `hoe.com.ua`.
- When `layout_changed` or `blocked` is reported by any contour.

## Guardrails
1. **No anti-bot bypass:** Never attempt to solve, spoof, or bypass reCAPTCHA, Cloudflare Turnstile, or WAF blocks. If HTTP 403/429 or a challenge page appears, mark `detected_state = "blocked"`, store the evidence in `meta.json`, and stop probing that endpoint.
2. **Polite rate limiting:** Keep a `300–800 ms` delay between consecutive HTTP requests and use a transparent `User-Agent` header.
3. **Preserve raw bytes:** Write raw response payloads verbatim in UTF-8 (or raw bytes) and compute `sha256` directly from the saved file bytes.

## Procedure
1. Run `tools/spike_hoe.py` using the project `.venv` Python 3.12 interpreter.
2. Verify each folder under `tests/fixtures/raw/<name>/` contains:
   - raw payload file (`response.html`, `response.txt`, etc.)
   - `meta.json` with `url`, `method`, `params` (if any), `headers_sent`, `http_status`, `fetched_at` (`Europe/Kyiv` ISO 8601), `sha256`, `detected_state`, and `notes`.
3. Inspect captured DOM structures for:
   - `POST /shutdown/eventlist` cookie/CSRF/`X-Requested-With`/`DateRange` requirements;
   - `.table-post-list.table-shutdowns` row pairing (`tr` header vs `tr.street`), `.stime` ordering, `.city` tag format, and pagination markup;
   - `/page/pogodinni-vidkljuchennja` `.post` `<hr>` segmentation, `<p>`/`<br>`/`&nbsp;` handling, dash types, and date expressions;
   - `/post/novini-kompaniji` post list selectors and detail article layout.
4. Update `docs/02-source-analysis.md` with verified observations and Go/No-Go verdict.
