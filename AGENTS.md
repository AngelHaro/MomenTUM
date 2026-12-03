# AGENTS.md — LiveVerify (MomenTUM) Developer & Agent Handoff Guide

This repository contains **LiveVerify**, a real-time web claim extraction, historical website diffing, and cross-web fact-checking platform built for the **NS27 Arctic Express Hackathon (Keenable × CREEM Main Track, plus Boat & Verda)**.

This guide is written so any coding agent or teammate can immediately understand the codebase, run tests, avoid verified API gotchas, and continue building frontend/extension/monitoring features cleanly.

---

## 1. Product Vision

LiveVerify inspects any live webpage (via URL or raw DOM text submitted from a browser extension) and:

1. **Extracts verifiable claims** across:
   - `price_sale` (discounts, "was $X now $Y" anchor claims, limited-time offers, subscription pricing)
   - `terms_policy` (refund guarantees, privacy promises, cancellation rights, ToS/SLA clauses)
   - `political` (policy outcomes, statistics, voting records, reversals)
   - `news_fact` (dates, figures, quotes, study findings, attributions)
   - `product_metric` (user/customer counts, rankings, benchmarks, certifications)
   - `other`
2. **Checks past instances of that exact website** using **Keenable Time Machine** (`/v1/time-machine/{versions,fetch,search}`), with automatic fallback to **Wayback Machine CDX** and **Keenable `query_time`** when running keyless or before Time Machine Early Access is enabled.
3. **Cross-checks against independent external pages** using **Keenable Search** (`realtime` / `pro`) with `exclude_domains=[target_domain]`.
4. **Adjudicates each claim in parallel** using **Anthropic Claude** or **Verda Serverless Inference (`kimi-k3-1-pro`)**, streaming results live over **Server-Sent Events (SSE)** as each claim resolves.
5. **Outputs a structured Verification Report** (JSON + Markdown) with a weighted `0–100` Trust Score, risk level (`low | medium | high | critical`), historical timeline, and verifiable citations, persisted in SQLite.

---

## 2. Repository Layout

```
MomenTUM/
├── AGENTS.md                        # This handoff guide
├── README.md                        # Setup, API overview, deployment commands
├── pyproject.toml                   # Python 3.12 packaging, pytest & ruff config
├── .env.example                     # All environment variables (never commit .env!)
├── Dockerfile                       # Container image for Boat VM / cloud deploy
├── docker-compose.yml               # Local/VM compose stack
├── scripts/
│   ├── smoke_test.py                # CLI live verification smoke test (JSON or Markdown)
│   └── deploy_boat.py               # Provision Boat VM, install backend, expose public URL
└── backend/
    ├── app/
    │   ├── main.py                  # FastAPI create_app() factory + lifespan + CORS
    │   ├── config.py                # Pydantic Settings (Keenable, Anthropic, Verda, Boat, CREEM)
    │   ├── schemas.py               # Strict Pydantic v2 request/response/report models
    │   ├── storage.py               # Async SQLite ReportStore (data/liveverify.db)
    │   ├── clients/
    │   │   ├── keenable.py          # Keyed/keyless Search & Fetch, Time Machine, Wayback fallback
    │   │   ├── llm.py               # Unified Anthropic Claude + Verda Inference + heuristic fallback
    │   │   ├── boat.py              # Boat Cloud Sandboxes API client (boat.dev/api/v1)
    │   │   └── creem.py             # CREEM Keyless Sandboxes, Customer Credits, Checkouts
    │   ├── pipeline/
    │   │   ├── prompts.py           # Extraction, forensic adjudication, and summary prompts
    │   │   ├── extractor.py         # Claim extractor (LLM + deterministic heuristic fallback)
    │   │   ├── history.py           # Snapshot selection, Time Machine/Wayback fetch, excerpting
    │   │   ├── verifier.py          # 5-stage async orchestrator (REST + live SSE stream)
    │   │   └── report.py            # Weighted trust score, risk grading, Markdown renderer
    │   └── api/
    │       ├── deps.py              # FastAPI state dependencies
    │       ├── health.py            # GET /health, GET /api/v1/status
    │       ├── verify.py            # POST /api/v1/verify, /verify/stream (SSE), /verify/claim
    │       ├── reports.py           # GET/DELETE /api/v1/reports, /{id}, /{id}/markdown
    │       └── billing.py           # POST/GET /api/v1/billing/{sandbox,credits,checkout}
    └── tests/
        ├── test_api.py              # Full FastAPI ASGI lifecycle + SSE tests
        ├── test_boat_client.py      # Boat sandbox/command/host tests
        ├── test_creem_client.py     # CREEM sandbox & credits tests
        ├── test_keenable_client.py  # Keenable Search/Fetch/Time Machine/Wayback tests
        └── test_pipeline.py         # Fake discount + silent ToS drift + single-claim tests
```

---

## 3. Running & Testing Locally

```bash
uv venv
uv pip install --python .venv/bin/python -e ".[dev]"

# Lint & Unit Tests (12 tests, mocked HTTP via respx)
.venv/bin/ruff check backend scripts
.venv/bin/pytest -v

# Start FastAPI Dev Server
PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# Live End-to-End CLI Smoke Test (works even without KEENABLE_API_KEY via keyless /public)
.venv/bin/python scripts/smoke_test.py https://linear.app/pricing.md --max-claims 4 --markdown
```

---

## 4. API Contract for Frontend & Extension Builders

### Live Streaming Endpoint: `POST /api/v1/verify/stream`
Returns `text/event-stream` (SSE). Recommended for the web UI and Chrome extension so users see progress immediately:

1. `event: started` — `{ report_id, url, domain, llm_provider, llm_model }`
2. `event: page_fetched` — `{ report_id, url, title, total_chars, fetch_ms }`
3. `event: claims_extracted` — `{ report_id, count, extraction_ms, claims: ExtractedClaim[] }`
4. `event: history_loaded` — `{ report_id, provider, snapshot_count, history_ms, snapshots: [...] }`
5. `event: claim_verified` — emitted **once per claim as soon as it completes** (`ClaimVerificationResult`)
6. `event: report_complete` — full `VerificationReport` JSON (also persisted in SQLite)
7. `event: error` — `{ report_id, code, message }`

### Synchronous Endpoints
- `POST /api/v1/verify` — same `VerifyPageRequest` body, returns final `VerificationReport` JSON.
- `POST /api/v1/verify/claim` — ultra-fast single-claim check (`{ claim, source_url?, category?, check_history? }`).
- `GET /api/v1/reports` / `GET /api/v1/reports/{id}` / `GET /api/v1/reports/{id}/markdown`.
- `GET /api/v1/status` — check which providers (`keenable_mode`, `keenable_time_machine_configured`, `active_llm_provider`, `creem_enabled`) are active.

**Tip for Chrome Extension / SPA pages:** Pass `raw_content` + `page_title` inside `VerifyPageRequest` alongside `url`. The backend will skip fetching the live DOM and verify the exact rendered text the user sees (including JS-rendered prices or logged-in screens) while still checking historical snapshots of `url` and external web sources!

---

## 5. Verified Service Gotchas (Already Handled in Clients)

Do not undo these workarounds unless upstream APIs change:

1. **Keenable Fetch (`POST /v1/fetch` & `/v1/fetch/public`):**
   - `max_chars`, `prompt`, `schema`, `links` MUST be nested inside `"content": {...}`.
   - `max_age_hours` MUST be nested inside `"retrieval": {...}` (`0` = live read, `-1` = stored index only).
   - Duplicate URLs in `urls` return HTTP `400`; `KeenableClient.fetch` deduplicates automatically.
   - Keyless `/public` endpoints require `X-Keenable-Title` header and cap `urls` at 10 (keyed cap is 20).
2. **Keenable Time Machine (`/v1/time-machine/{versions,fetch,search}`):**
   - Requires `KEENABLE_API_KEY` + Early Access enabled on the org (otherwise returns `403`, which triggers automatic Wayback CDX -> Keenable `query_time` fallback in `history.py`).
   - All timestamps (`as_of`, `from`, `to`) MUST be UTC RFC 3339 with timezone (e.g. `2025-11-01T00:00:00Z`).
   - `/v1/time-machine/search` accepts `include_domains` with **at most 1 domain** (not `site` or `exclude_domains`).
3. **Anthropic Python SDK v2 (`anthropic>=2.x`):**
   - `AsyncAnthropic.messages.create()` does NOT accept a top-level `temperature` argument in SDK v2.16+. `LLMClient._call_anthropic` omits it intentionally.
4. **Verda Serverless Inference (`https://inference.verda.com/v1`):**
   - Exact model IDs use hyphens: `kimi-k3-1-pro` and `deepseek-4-1-flash-1017`.
   - `kimi-k3-1-pro` thinks before answering (`reasoning_content` counts against `max_tokens`!). Always set `reasoning_effort` (`low` or `none`) and keep `max_tokens >= 3072` so final JSON `content` is never truncated.
5. **Boat (`https://boat.dev/api/v1`):**
   - Always pass `noEnv: true` when creating sandboxes and pass runtime secrets per command via `env` (Boat does not persist command `env` in history logs).
   - Expose backend port via `POST /sandboxes/{sandboxId}/host` with `{"port": 8000, "public": true}`.

---

## 6. Security Rules

- **NEVER commit `.env` or any API keys** (`KEENABLE_API_KEY`, `ANTHROPIC_API_KEY`, `VERDA_INFERENCE_API_KEY`, `BOAT_API_KEY`, `CREEM_API_KEY`).
- `.env` and `data/*.db` are already listed in `.gitignore`. Always verify `git status` before pushing.

---

## 7. Recommended Next Milestones for Other Agents

1. **Web Frontend (`frontend/`):** Build a sleek Next.js or Vite/React UI consuming `POST /api/v1/verify/stream` (SSE) with live claim cards flipping status in real time, before/after historical price & ToS diff badges, Trust Score gauge, citation drawer, and one-click Markdown export.
2. **Browser Extension (`extension/`):** Lightweight Chrome MV3 side-panel extension that grabs `document.body.innerText` + `window.location.href` and posts directly to `/api/v1/verify/stream` (using `raw_content`) so users can fact-check any page they visit in one click.
3. **Continuous Drift Monitoring:** Integrate Keenable Monitors (`POST https://api.keenable.ai/v1/monitors`) + webhook receiver (`POST /api/v1/monitors/webhook`) to automatically alert users when a tracked pricing page or Terms of Service changes silently.
4. **CREEM Main Track Demo Flow:** Connect a live CREEM test sandbox (`POST /api/v1/billing/sandbox`), show live Customer Credits balance in the UI, debit 1 credit per verification report, and wire up the Checkout top-up button.
5. **Boat Live Deployment:** Run `scripts/deploy_boat.py` to host the backend on a public Boat VM URL for the frontend/extension and live demo judges.
