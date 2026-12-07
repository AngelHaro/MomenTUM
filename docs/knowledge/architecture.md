# Architecture

MomenTUM is one FastAPI application (`src/momentum`) that serves the website and the API, keeps its state in SQLite and drives everything else through clients for external services. Training happens in a separate worker process that only talks HTTP to the backend.

```text
 browser ──REST/SSE──▶ FastAPI app (main.py)
                         │  api/sessions   brief, examples, plans, checkout, start
                         │  api/runs       progress, SSE stream, downloads, worker callbacks
                         │  api/billing    Creem webhook, ledger
                         │  api/agents     Marketplace buyer API (/v1/*)
                         ▼
                 MomentumOrchestrator (pipeline/orchestrator.py)
          ┌──────────────┼────────────────┬───────────────────┐
          ▼              ▼                ▼                   ▼
   KimiPlannerAgent   DataCurator     job queue ◀──poll── worker daemon ──runs──▶ train_slm.py
   (planner_agent)    (curator)       (warm worker)        (Verda VM or local)      (generated)
          │              │                ▲                                            │
     LLMClient     Keenable, HF,          └──────── telemetry, adapter ZIP ◀────────────┘
                     LLMClient
                         │
                    RunStore (SQLite) + data/runs/<run>/ (datasets, ZIP)
```

## A run, step by step

| # | Stage | Code | Leaves behind |
|---|---|---|---|
| 1 | The brief becomes a task specification and three examples | `KimiPlannerAgent.start_session` | `PlanningSession` with `TaskSpec`, `sample_io_pairs` |
| 2 | The customer edits or confirms the examples; the agent prices three plans | `update_sample_io`, `handle_chat`, `_build_three_options`, `compute_fixed_pricing` | three `PlanOption`s, one recommended |
| 3 | Checkout (Creem or local) and its confirmation | `create_session_checkout`, `verify_checkout_and_mark_paid`, webhook | `checkout_status = completed`, a ledger entry |
| 4 | Curation of the dataset in the confirmed format | `DataCurator.curate_strict_real` | `train.jsonl`, `val.jsonl`, `DatasetSummary` with provenance |
| 5 | A worker is acquired and the attempt queued | `_acquire_or_provision_worker`, `generate_live_training_script` | `TrainingAttempt`, a job for the worker |
| 6 | Training with telemetry and supervision | worker daemon, `train_slm.py`, `_process_worker_telemetry` | loss curve, decisions, accrued cost |
| 7 | Upload, validation and packaging | `process_worker_artifact_upload`, `ArtifactPackager` | `<slug>-weights.zip` |
| 8 | Optional retrain, then the run closes | `_execute_live_run_pipeline` | `FineTuneRun` completed or failed |

Stages 1–3 are synchronous HTTP calls. From stage 4 on the run continues as an `asyncio` task in the backend, and the browser follows it by polling `GET /api/v1/runs/{id}` or through the SSE stream.

## The worker protocol

The worker never receives inbound connections; it calls the backend, which is why a GPU VM anywhere (or a process on the same laptop) can train. The backend must therefore be reachable from the worker: `PUBLIC_BASE_URL` in the cloud, `127.0.0.1` in local mode.

1. **Poll.** `POST /api/v1/workers/{worker_id}/poll` with the worker secret every 1–3 s. The answer is `idle`, `shutdown` or `run_attempt` with a job: run id, attempt number, phase, a per-run token and the full training script.
2. **Dataset.** `GET /api/v1/runs/{id}/worker/dataset?split=train|val` with the run token.
3. **Telemetry.** The training script posts step, loss, evaluation accuracy, format compliance, elapsed time and accrued cost to `POST /api/v1/runs/{id}/worker/telemetry`. The answer is a directive: `continue`, `stop_early_success`, `stop_early_retrain` or `stop_budget_cap`, which the script obeys at the next log step.
4. **Artifact.** `POST /api/v1/runs/{id}/worker/artifacts` with the adapter ZIP and a JSON completion record (final metrics and the base model's 40-character revision).

The backend fails an attempt whose heartbeat is older than 900 s (240 s while packaging) or that exceeds its time or budget ceiling.

## Where state lives

- **SQLite** (`DATABASE_PATH`): sessions, runs (as JSON payloads), the billing ledger, hosting periods, usage events and the Marketplace tables.
- **Run folders** (`RUNS_DIR/<run_id>/`): the curated `train.jsonl` and `val.jsonl` and the final ZIP. The download is served from here, independent of the worker.
- **In memory**: the warm worker, SSE subscribers and the per-run completion events. A restart forgets a warm worker; the run records survive.

## Modes

`config.py` selects each external dependency independently:

| Setting | Values | Effect |
|---|---|---|
| `LLM_PROVIDER` | `verda`, `anthropic`, `openai` | which model plans, extracts web data and supervises training |
| `CHECKOUT_PROVIDER` | `creem`, `local` | real test checkout or a simulated one |
| `COMPUTE_PROVIDER` | `verda`, `local` | GPU VM on Verda or a subprocess on this machine |

The cloud configuration is fail-closed: it requires Verda inference for planning and refuses sessions paid through local checkout. Local mode accepts any configured inference provider. See [local mode](../manuals/local-mode.md).

## Specifications

One page per stage, with its contract and rules:

- [2.1 Planning](spec/2.1-planning.md)
- [2.2 Pricing and checkout](spec/2.2-pricing-and-checkout.md)
- [2.3 Data curation](spec/2.3-data-curation.md)
- [2.4 Training and supervision](spec/2.4-training-and-supervision.md)
- [2.5 Delivery](spec/2.5-delivery.md)
- [2.6 Marketplace API](spec/2.6-marketplace-api.md)

In the first hours of the hackathon the product was called VerdaForge; the code was renamed to MomenTUM after the event, and the old name survives only in the historical documents. `Kimi` is the model served by Verda that planned, extracted and supervised in the cloud.
