# VerdaForge — Autonomous SLM Fine-Tuning Studio

**VerdaForge** lets anyone fine-tune and deploy a custom **Small Language Model (SLM)** on **Verda Cloud GPUs** from a **single natural-language request** and a **dollar budget**.

---

## How It Works

```
Single Prompt (+ Optional Seed Data + USD Budget)
  ├── Stage 1: Task Spec & Budget Planner   (Splits budget: Data · Exploration Pilots · Final Run · Reserve)
  ├── Stage 2: Data Curation & Enrichment   (Keenable Web Search/Fetch + HF Datasets + Seed Enrichment)
  ├── Stage 3: Verda Exploration Loop       (Spot GPU QLoRA pilots -> Accuracy check -> Error diagnosis ->
  │                                          Hyperparameter tuning + Hard-example dataset patching)
  ├── Stage 4: Final Exploitation Training  (Winning SLM + tuned params on dedicated Verda GPU)
  └── Stage 5: Ship Your Model
        ├── Option A: Download Weights ZIP  (adapter_model.safetensors, adapter_config.json, train_slm.py, dataset)
        └── Option B: Deploy on Verda       (One-click Verda Serverless Container vLLM -> Endpoint URL + API Key)
```

---

## Key Capabilities

1. **Single-Prompt Fine-Tuning & Optional Seed Enrichment**:
   - Describe your SLM use case in plain English (e.g., *"Classify B2B SaaS tickets into strict JSON"*).
   - Optionally attach/paste seed examples (`.jsonl`, `.json`, `.csv`). The agent preserves your exact schema and enriches it with real-world domain examples curated via **Keenable Search & Fetch** and **Hugging Face Hub**.
2. **Budget-Aware Exploration vs. Exploitation Planning**:
   - Set any hard USD budget cap (`$2`–`$500`).
   - Upfront, the agent allocates ~32–40% of GPU spend to fast **Verda Spot GPU** exploration pilots across candidate SLMs (`Qwen2.5-0.5B/1.5B/3B/7B`, `Llama-3.2-1B/3B`, `SmolLM2-1.7B`, `Mistral-7B`), reserves ~52–60% for the dedicated **On-Demand Verda GPU** final run, and enforces the hard cap in a live spend ledger.
3. **Autonomous Accuracy Checking & Self-Modification**:
   - After every exploration trial, the agent evaluates held-out validation accuracy, F1, format compliance, and loss curves.
   - It diagnoses failure modes and autonomously modifies LoRA rank (`r`/`alpha`), learning rate, epochs, candidate model size, and synthesizes targeted **hard-negative training examples** before the final run.
4. **Download Weights OR One-Click Deploy on Verda**:
   - **Download Weights Bundle (`.zip`)**: Includes `adapter_model.safetensors`, `adapter_config.json`, `tokenizer_config.json`, `train_slm.py` (self-contained PyTorch/TRL/PEFT QLoRA script), `train.jsonl`/`val.jsonl`, `verda_vllm_deployment.json`, and `MODEL_CARD.md`.
   - **Deploy on Verda**: One click provisions a **Verda Serverless Container** (`docker.io/vllm/vllm-openai`) with scale-to-zero and immediately hands you an **OpenAI-compatible Endpoint URL**, **Bearer API Key**, copy-paste `cURL`/Python/JS snippets, a direct link to the **Verda Console**, and a live inference test playground.

---

## Quick Start

```bash
uv venv
uv pip install --python .venv/bin/python -e ".[dev]"

# Lint & Tests
.venv/bin/ruff check backend
.venv/bin/pytest -v

# Start Studio + API Server
PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Open `http://localhost:8000` for the **VerdaForge Studio** UI and `/docs` for OpenAPI docs.

### Live vs. Sandbox Mode
- **Out of the box (Sandbox Mode):** Works immediately with zero credentials! Runs real Keenable keyless data curation, full budget planning, autonomous hyperparameter/data optimization, downloadable SafeTensors ZIP bundles, and a live Bearer-authenticated OpenAI-compatible `/v1/chat/completions` deployment endpoint.
- **Verda Live Cloud Mode:** Set `VERDA_CLIENT_ID` and `VERDA_CLIENT_SECRET` (from `https://console.verda.com`) plus optionally `VERDA_INFERENCE_API_KEY` or `ANTHROPIC_API_KEY` in `.env` to provision real Verda GPU training VMs and Serverless Container vLLM deployments via `https://api.verda.com/v1`.

---

## API Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Health probe |
| `GET` | `/api/v1/status` | Active providers, Verda GPU catalog, and SLM catalog |
| `POST` | `/api/v1/runs/plan` | Instant Exploration vs. Exploitation budget plan preview |
| `POST` | `/api/v1/runs/stream` | Live **SSE stream** of the full autonomous fine-tuning loop |
| `POST` | `/api/v1/runs` | Synchronous fine-tuning run returning `FineTuneRun` JSON |
| `GET` | `/api/v1/runs` | List persisted runs |
| `GET` | `/api/v1/runs/{run_id}` | Get full run details |
| `GET` | `/api/v1/runs/{run_id}/download` | Download model weights & recipe `.zip` bundle |
| `GET` | `/api/v1/runs/{run_id}/dataset` | Download curated & enriched `train.jsonl` |
| `POST` | `/api/v1/runs/{run_id}/deploy` | One-click **Deploy on Verda** -> returns Endpoint URL + API Key |
| `POST` | `/api/v1/deployments/{id}/v1/chat/completions` | OpenAI-compatible deployed SLM endpoint (Bearer auth) |