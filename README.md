# LiveVerify (MomenTUM)

**LiveVerify** is a real-time web claim extraction and forensic fact-checking platform. Point it at any webpage (or stream page text from a browser extension) and it automatically detects verifiable claims—**prices & sales, Terms of Service & privacy policies, political statements, news facts, and product metrics**—then checks them against:

1. **Past instances of the exact same website** (via **Keenable Time Machine** `/v1/time-machine/{versions,fetch,search}`, with automatic Wayback Machine CDX & Keenable `query_time` fallbacks) to catch fake "50% off" anchor discounts, silent ToS/refund policy downgrades, and edited promises.
2. **Independent external web sources** (via **Keenable Search** `realtime` / `pro` with `exclude_domains`) to corroborate or refute claims across news, official stats, reviews, and price trackers.
3. **Structured AI adjudication** via **Anthropic Claude** or **Verda Serverless Inference** (OpenAI-compatible), emitting live **Server-Sent Events (SSE)** as each claim resolves and generating a persisted JSON + Markdown **Verification Report** with a 0–100 Trust Score.

---

## Architecture

```
POST /api/v1/verify (or /verify/stream SSE)
  ├── Stage 1: Live Page Ingestion        (Keenable Fetch /v1/fetch -> direct HTTP fallback)
  ├── Stage 2: Claim Extraction           (Anthropic Claude / Verda Inference -> heuristic fallback)
  │     └── [in parallel with Stage 3]
  ├── Stage 3: Past Website Snapshots     (Keenable Time Machine -> Wayback CDX -> query_time)
  ├── Stage 4: Parallel Claim Fact-Check  (Historical diff + Keenable Search exclude_domains -> LLM verdict)
  └── Stage 5: Report Synthesis & Store   (Trust Score, Risk Level, Executive Summary, SQLite + Markdown)
```

---

## Quick Start

### 1. Install dependencies

```bash
uv venv
source .venv/bin/activate
uv pip install -e ".[dev]"
```

### 2. Configure environment

```bash
cp .env.example .env
```

- **Keenable:** Works **immediately without a key** using Keenable's keyless `/v1/search/public` and `/v1/fetch/public` endpoints. Set `KEENABLE_API_KEY` to enable keyed rate limits and **Keenable Time Machine** (`/v1/time-machine/*`).
- **LLM (Anthropic or Verda):** Set `ANTHROPIC_API_KEY` (default Claude Haiku 4.5 + Sonnet 4.5) and/or `VERDA_INFERENCE_API_KEY` (Verda OpenAI-compatible inference at `https://inference.verda.com/v1`). You can also override per request via `llm_provider`.
- **CREEM (Optional Billing):** Set `CREEM_ENABLED=true` and `CREEM_API_KEY=...` (or spin up a keyless test sandbox via `POST /api/v1/billing/sandbox`).

### 3. Run the backend server

```bash
PYTHONPATH=backend uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Interactive OpenAPI docs are available at `/docs`.

### 4. Deploy on Boat VM / Docker

Deploy directly to a **Boat Cloud Sandbox** with a public HTTPS URL:

```bash
python3 scripts/deploy_boat.py --name liveverify-backend --port 8000
```

Or run via Docker Compose:

```bash
docker compose up --build -d
```

> **For contributors & coding agents:** See [AGENTS.md](AGENTS.md) for the full architecture map, SSE event contract, verified Keenable / Anthropic / Verda / Boat / CREEM gotchas, and next milestones.

---

## Key API Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Liveness probe |
| `GET` | `/api/v1/status` | Active Keenable, Time Machine, LLM (Anthropic/Verda), and CREEM status |
| `POST` | `/api/v1/verify` | Full synchronous webpage verification → returns `VerificationReport` JSON |
| `POST` | `/api/v1/verify/stream` | Live **SSE stream** (`started`, `page_fetched`, `claims_extracted`, `history_loaded`, `claim_verified`, `report_complete`) |
| `POST` | `/api/v1/verify/claim` | Ultra-fast single-claim verification (for highlighted text / live streams) |
| `GET` | `/api/v1/reports` | List recent persisted verification reports |
| `GET` | `/api/v1/reports/{report_id}` | Retrieve a persisted report by ID |
| `GET` | `/api/v1/reports/{report_id}/markdown` | Export a shareable Markdown verification report |
| `DELETE` | `/api/v1/reports/{report_id}` | Delete a persisted report |
| `POST` | `/api/v1/billing/sandbox` | Provision a keyless CREEM test sandbox store |
| `POST` | `/api/v1/billing/credits/accounts` | Create a CREEM Customer Credits wallet |
| `GET` | `/api/v1/billing/credits/{account_id}` | Check Customer Credits balance |
| `POST` | `/api/v1/billing/checkout` | Create a CREEM Checkout session |

### Example Request

```bash
curl -X POST http://localhost:8000/api/v1/verify \
  -H "Content-Type: application/json" \
  -d '{
    "url": "https://example.com/pricing",
    "max_claims": 8,
    "check_history": true,
    "history_months": 12,
    "search_mode": "realtime"
  }'
```

### CLI Smoke Test

```bash
python3 scripts/smoke_test.py https://linear.app/pricing --markdown
```

---

## Running Tests

```bash
pytest -v
```