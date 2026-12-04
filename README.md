# VerdaForge — Product & Build Specification

For the running service, follow the [Boat deployment and rollback guide](docs/boat-deployment.md).


Build a full-stack autonomous Small Language Model (SLM) fine-tuning and deployment platform using **LIVE Verda Cloud**, **LIVE Verda Inference (Kimi K3.1 Pro)**, **Creem test payments**, and **LIVE Keenable** (training and data providers still run live).

### 0. Core Agent Brain — Kimi K3.1 Pro via Verda Inference Subscription
- Power **all** intelligent agent stages — the user-facing conversational planning & negotiation agent, data curation & quality auditing, and mid-training evaluation/early-stopping/retraining decisions — using **Kimi K3.1 Pro (`kimi-k3-1-pro`)** via the user's **Verda Serverless Inference subscription** (`https://inference.verda.com/v1`, OpenAI-compatible, authenticated with `VERDA_INFERENCE_API_KEY`).
- Handle Kimi K3.1 Pro reasoning behavior cleanly: set `reasoning_effort` (`low` for interactive chat/extraction, `low`/`high` for training diagnosis) and keep `max_tokens >= 3072` so internal `reasoning_content` never truncates structured JSON responses.
- Equip the Kimi agent with comprehensive, embedded **system instructions & operational playbooks** covering:
  1. **Verda Cloud Platform Expertise**: Exact GPU catalog, VRAM, Spot vs. On-Demand pricing, availability regions (`FIN-01` / `FIN-02`), OAuth2 client-credentials auth (`POST https://api.verda.com/v1/oauth2/token`), GPU Instance provisioning with startup scripts & Shared Filesystems (SFS) (`/v1/instances`, `/v1/scripts`, `/v1/volumes`), immediate instance teardown (`PUT /v1/instances` `action: "delete"`), and Serverless Container vLLM deployments (`POST /v1/container-deployments`, `docker.io/vllm/vllm-openai`, `/health` on port `8000`, scale-to-zero, SFS weight mounting).
  2. **Keenable Web Search & Fetch Expertise**: Exact `/v1/search` and `/v1/fetch` API usage (`content: {max_chars, ...}`, `retrieval: {max_age_hours}`, URL deduplication to avoid HTTP 400s, `X-API-Key` keyed vs. `X-Keenable-Title` keyless `/public` modes), query formulation for real-world domain corpus discovery, and extracting clean non-synthetic training pairs from fetched pages.
  3. **Expert SLM Fine-Tuning & ML Engineering Knowledge**: Model family selection (`Qwen2.5-0.5B/1.5B/3B/7B`, `Llama-3.2-1B/3B`, `SmolLM2-1.7B`, `Mistral-7B`), when small models outperform large ones vs. when capacity must be upgraded, LoRA vs. QLoRA (`4bit-nf4` vs. `bf16`), rank/alpha (`r`, `lora_alpha`), learning rate & cosine warmup schedules, sequence length & batching/gradient accumulation sizing for VRAM, overfitting vs. underfitting diagnosis from train/val loss curves, schema/JSON adherence tuning, and principled early-stopping vs. hyperparameter-adjusted retraining criteria.

### 1. Hybrid Conversational Planning, Sample I/O Confirmation & 3 Priced Options
- **Structured Starter Inputs**:
  - SLM use case (natural language)
  - Optional uploaded/pasted seed dataset (JSONL, JSON, or CSV — used for training and/or showing the desired form factor)
  - Maximum training budget (USD)
  - Estimated production usage: expected request volume (requests/day), typical request/response shape (short text, strict JSON, long document, etc.), latency requirements, and any compute the user already has available
- **Interactive Frontend Planning Agent (Powered by Kimi K3.1 Pro)**:
  - Inspects the user's inputs and seed data, then asks targeted clarifying questions back to optimally configure data curation, model choice, and fine-tuning.
  - **Input/Output Confirmation Step**: Generates 3–4 concrete sample `Input → Output` pairs representing the exact expected behavior and form factor, and asks the user to confirm them or give feedback on what should be changed (schema fields, tone, length, edge cases, language, etc.). Iterate until the user confirms.
  - **3 Priced Options**: Once confirmed, presents 3 selectable fine-tuning plans (Small, Middle and Big) grounded in real Verda GPU specs/rates, open-weight SLM capabilities/VRAM limits, and data requirements. Each option must clearly display:
    - Base SLM model & parameter count
    - Training compute cost (Verda GPU type + small pilot / full run plan)
    - Data curation cost (Keenable + Kimi agent curation — `$0` if user seed data is already sufficient)
    - Estimated monthly inference cost on Verda based on the user's stated request volume
    - Estimated total wall-clock time (ETA)
    - **Fixed upfront customer price (USD)**
  - **Negotiation Loop**: Before paying, the user can ask follow-up questions in chat to adjust constraints (e.g., lower cost, lower latency, higher traffic, different model size) and regenerate the 3 options. Kimi must stay grounded in what models/GPUs are actually available on Verda, what works well for each task type, and what does not.

### 2. Flat Training Prices and CREEM Checkout

Small costs $5, Medium costs $20 and Big costs $50 per training job. Kimi recommends one tier using the use case, model size, expected accuracy and training data. Internal cost estimates determine the projected margin. Hosting is priced separately.

- **No Unforeseen Price Changes**: All planning happens during the chat before checkout so the customer pays one fixed upfront price via **LIVE CREEM Checkout** (create fixed-price product + checkout session via CREEM API, verify payment via CREEM webhook / checkout status API before starting compute).
- **Early-Stopping Margin Rule**: If mid-training early stopping finishes under the estimated GPU time, the customer still pays the fixed quoted price (zero surprise bills) and the saved Verda compute stays as additional platform margin.
- **Internal Verda Billing Ledger**: Track collected CREEM revenue, CREEM fees, and accrued Verda GPU & Kimi token costs across all customer jobs so we can reconcile and pay Verda for accrued compute.

### 3. Strict Real-Data Curation & Enrichment (Kimi + LIVE Keenable + Hugging Face)
- Kimi plans the exact target dataset size and follows a strict **real-data-first hierarchy**:
  1. **User Seed Data**: Audit uploaded data for row count, cleanliness, schema consistency, and class balance. If the user provides **>= 50 clean, balanced examples**, skip Keenable completely (`$0` data cost).
  2. **Real External Data**: If user data is absent or insufficient, Kimi crafts domain queries for **LIVE Keenable** (Search & Fetch) and pulls real rows from matching public **Hugging Face** datasets, cleaning and aligning them to the confirmed Input → Output format.
  3. **Synthetic Data (Last Resort Only)**: Avoid synthetic LLM-generated data unless real user + Keenable + Hugging Face data still cannot meet minimum viable training coverage or formatting requirements.
- Display a visible **Data Provenance Bar** showing the exact breakdown (`% User Seed` / `% Keenable & HF Real` / `% Synthetic`).

### 4. LIVE Verda Fine-Tuning, Kimi-Supervised Early Stopping & Live Progress/ETA
- **Model Selection & Training on LIVE Verda Cloud**:
  - Kimi selects the base SLM, Verda GPU tier, and LoRA/QLoRA training hyperparameters, then provisions real Verda GPU instances via Verda Cloud API (`https://api.verda.com/v1`), attaching a Verda Shared Filesystem (SFS) for saving weights.
  - Small budget-bounded exploration/pilot runs before the full fine-tuning run are allowed when justified by the selected plan and budget.
- **Active Mid-Training Monitoring, Early Stopping & Retraining (Supervised by Kimi)**:
  - Run a real training callback on the Verda GPU that periodically evaluates on a held-out validation split and streams live telemetry (step, epoch, train/val loss, validation accuracy, elapsed GPU time, accrued USD) back to the backend.
  - Kimi inspects live mid-training telemetry and triggers **early stopping** if:
    1. Validation accuracy/loss reaches the target quality threshold (save best checkpoint and terminate GPU immediately to stop Verda billing).
    2. Training diverges, overfits, or trends in the wrong direction — stop early, let Kimi diagnose the failure modes and adjust hyperparameters/data, and launch a bounded retrain within the remaining Verda compute budget.
    3. Accrued Verda GPU spend approaches the hard budget cap (save best checkpoint and exit cleanly so the job never goes negative).
  - Always terminate the Verda training GPU instance immediately upon completion or early stop.
- **Real-Time Progress & ETA UI**:
  - Throughout Steps 2 (Data Curation) and 3 (Verda Training & Evaluation), stream live **progress bars (0–100%)**, current stage status updates, Kimi decision logs, loss/accuracy telemetry, budget burn, and **estimated time remaining (ETA)** to the frontend via SSE.

### 5. Final Delivery: Download Weights OR Managed One-Click Deploy to Verda
- Once training finishes, present two clear actions in the frontend:
  1. **Download Model Weights**: Download the fine-tuned weights bundle (`adapter_model.safetensors`, `adapter_config.json`, tokenizer config, dataset, reproducible training script, and model card).
  2. **Deploy to Verda (Managed on Our Verda Account)**: Clicking Deploy automatically creates a **LIVE Verda Serverless Container** (`vLLM`) serving the fine-tuned weights from Verda SFS under our Verda project, waits for health check readiness, and returns:
     - An OpenAI-compatible **Endpoint URL**
     - A scoped **API Key** for the customer's application
     - A link to the **Verda Console** (`https://console.verda.com/containers`)
     - Ready-to-use `cURL` / Python / JS snippets and an interactive test box.
### Creem Agentic Marketplace (test store)

Use an isolated database, a Creem test-store product and listing, and `CREEM_SANDBOX_API_KEY`. Website checkout uses the Creem sandbox. A fulfilled test-store purchase can launch real Verda compute. Marketplace review credentials can check the account but cannot start training.

The Small training product buys one fine-tuning job with downloadable weights. Configure the
one-time product for seller-issued access (no Creem license, file, or credit add-on). Set
`MARKETPLACE_PRODUCT_ID` to its Creem product ID, `MARKETPLACE_LISTING_URL` to its purchase
listing, `PUBLIC_BASE_URL` to the public backend origin used by GPU workers, and
`CREEM_SANDBOX_WEBHOOK_SECRET` to the endpoint signing secret. Set `MARKETPLACE_KEY_SECRET` to a
separate random secret (for example, generate one with `openssl rand -hex 32`). Keep it
stable and backed up so a retried provision returns the same buyer key.

Register `POST /api/v1/billing/webhook` for `marketplace.grant.requested`. In the listing,
set the base URL to the backend origin, env name to `MOMENTUM_API_KEY`, auth to
`Authorization: Bearer {{MOMENTUM_API_KEY}}`, and the check and balance paths to
`GET /v1/me`. Creem's review keys can check the account and exercise top-up and revoke.
[Creem seller setup](https://docs.creem.io/features/agentic-marketplace.md)

After claiming the key, submit a job with one request. The caller chooses a fresh
idempotency key for each intended run and reuses it when retrying that submission.

```bash
curl -X POST "$MOMENTUM_BASE_URL/v1/train" \
  -H "Authorization: Bearer $MOMENTUM_API_KEY" \
  -H "Idempotency-Key: support-classifier-001" \
  -H 'Content-Type: application/json' \
  -d '{"task":"Categorize support tickets by department.","examples":[{"input":"My invoice is wrong","output":"billing"}]}'
```

A successful submission returns HTTP 202 with a job ID and a relative status URL. Poll
that URL with the same bearer token. When `download_url` appears, GET it with the same
token to retrieve the ZIP. Both reads are free. HTTP 402 includes the purchase URL.
A failure before training starts releases the reservation. Retry a failed submission
with a new idempotency key. A repeat purchase tops up the existing account.
