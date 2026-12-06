# Backend delivery handoff

> **Written during the hackathon (3–4 Dec 2026).** Kept as the team wrote it. Since then the package moved from `backend/app/` to `src/momentum/` (modules `app.*` are now `momentum.*`, and `PYTHONPATH=backend` is no longer needed after `pip install -e .`).

Starting revision 3ce8a3b. The original backend suite passed 21 tests in 3.02 seconds on this checkout. A local ASGI replay used the paid-run fixture, acknowledged the adapter upload, posted step 60 of 60 and withheld terminal telemetry. Polling still returned training, artifact_ready=true and 98.0 percent. The upload handler persisted the ZIP but only terminal telemetry woke the attempt waiter. This reproduction uses mocked providers. There is no production trainer log or comparable GPU timing in the checkout.

## API samples for both frontend owners

Polling exposes the progress object under run.progress. The SSE progress event carries the same object. Sample values for the proposed additional fields follow.

```json
{"run_id":"run_example","revision":8,"state":"training","stage":"packaging","stage_number":6,"stage_count":6,"status_text":"Validating adapter","progress_pct":95.0,"heartbeat":"2026-12-03T12:00:00Z","eta_seconds":30,"elapsed_seconds":250,"error":null}
```

A stale heartbeat indicates the time of the last persisted update. Poll GET /api/v1/runs/{id} after reconnect. On failure retain the last percentage and display error. Download the adapter from the existing download endpoint. A signed Mac package needs independent compatibility, size, SHA-256 and readiness metadata.

## External acceptance evidence

Record per-run provisioning, environment setup, download, GPU load, first batch, wall time and provider invoice minutes for at least three cold, shared-cache and warm starts with identical model revision, GPU and data. Shared pip and Hugging Face caches require a mounted volume. The virtual environment and its readiness marker live on the instance. No live timing or cost reduction has been measured.

Verda bills replica usage including startup and shutdown. Zero replicas incur zero usage. Catalog estimates and inference token counts cannot substantiate a customer debit. A verified per-deployment usage record, currency, rate and billing interval are required before enabling charges. [Verda billing](https://docs.verda.com/serverless-containers/)

No Mac configuration has passed offline acceptance. The development Mac has no valid signing identity. Release requires evidence for the exact base revision and redistribution terms, pinned runtime, adapter versus merged and quantized output, signed and notarized disk image, clean-machine Gatekeeper launch, offline relaunch, peak RAM, free disk and first-response time.

## Implemented contracts

* Existing run and stream endpoints retain their event and field names. Ignore a revision at or below the last rendered revision. A joined completion payload on the worker artifact POST carries final evaluation, phase, shared storage sync and immutable base revision. Older workers can still send separate telemetry. Failed training stays below 100%. A packaging heartbeat older than 240 seconds fails the attempt. The general attempt heartbeat limit defaults to 900 seconds.
* POST /api/v1/runs/{id}/deploy reserves a persistent deployment before calling Verda. GET /api/v1/runs/{id} restores the deployment record. GET /api/v1/deployments/{id} refreshes provider state. Show the provider console link only when supplied. A catalog GPU hourly price is an estimate. GET /api/v1/deployments/{id}/usage reports verified invoice cost separately from the training payment and customer charges. A failed or uncertain provider POST retains its reservation. Check the named resource before deleting or activating again.
* Training checkout and optional fixed-price monthly Creem hosting are separate. Host on Verda opens the selected plan’s hosting checkout. Configure live Creem credentials and the signed subscription.paid webhook for production. A verified paid period permits 120% of the 30-day request estimate. The gateway rejects excess requests with HTTP 429 and inactive periods with HTTP 402. Provider errors release the reserved request. Verda invoice reconciliation below is internal cost accounting.
* Review invoice lines against the provider billing history. Then run `PYTHONPATH=backend python -m app.pipeline.hosting_usage data/verdaforge.db reviewed.jsonl`. Each USD line contains provider_line_id, deployment_id, replica_minutes, usd_per_replica_minute and invoice_usd. The importer validates the total and deduplicates by provider line. A conflicting duplicate requires review. This accrues provider cost only. Verda documents project balance and billing history separately. [Verda account data](https://docs.verda.com/account/security/switching-and-data-portability/)
* Poll GET /api/v1/runs/{id}/mac-export or submit POST at the same path. States are unsupported, available, queued, exporting, ready and failed. On ready use the returned URL to download the DMG. The adapter download remains independent.

## Mac release workflow

Set MAC_RELEASE_POLICY on the API only after reviewing a particular architecture, exact 40-character base revision, licenses and release inputs. The API and release worker share the same absolute runs directory. On the Apple Silicon release machine, run `python mac/export_model.py /absolute/runs /absolute/policy.json` after job submission. Rerunning the worker resumes interrupted jobs. The policy's content hash versions the export for the immutable trained run.

The JSON policy requires model_id, revision, version (numeric bundle version), compatibility (verified macOS, RAM, and disk requirements), licenses (directory containing the reviewed model and runtime notices), converter (llama.cpp convert_hf_to_gguf.py), quantizer (llama-quantize), runtime (self-contained arm64 llama-cli), and converter_sha256, quantizer_sha256 and runtime_sha256. Use absolute release-machine paths. Stage the approved base snapshot in the Hugging Face cache. Install compatible torch, transformers, peft, huggingface_hub and llama.cpp converter dependencies on the builder. Supply SIGNING_IDENTITY and NOTARY_PROFILE through the signing machine's environment. Keep the approved policy absent on systems awaiting qualification.

The build compares greedy adapter and merged FP16 responses for every held-out prompt and requires the Q4_K_M model to pass the task's accuracy threshold. The packaging script targets macOS 13 on arm64 and requires a self-contained runtime. This is a compilation target. Supported configurations, offline quality, latency and RAM require measured release evidence. No model is currently qualified. The existing local Qwen 0.5B adapter lacks an immutable revision. Check the terms at the approved revision and include all applicable notices. [Qwen license](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/blob/main/LICENSE)

## Local curation measurements

Run `PYTHONPATH=backend python scripts/benchmark_curator.py`. The table shows medians of five iterations using identical inputs with in-memory providers. Every accepted row parsed as JSON. Neither implementation incurred provider cost. These measurements exclude network delay, paid inference, and human relevance review.

| Fixture | Baseline ms | Branch ms | Baseline accepted | Branch accepted | Branch synthetic | Branch duplicates |
|---|---:|---:|---:|---:|---:|---:|
| 60 balanced seeds | 0.352 | 0.513 | 60 | 60 | 0 | 0 |
| 8 seeds and sparse sources | 0.326 | 0.429 | 23 | 24 | 16 | 0 |
| 8 seeds and repeated boilerplate | 0.429 | 0.531 | 9 | 24 | 16 | 0 |

The branch spends more local time validating seeds. In the noisy fixture the old path counted repeated passages toward minimum coverage before deduplication and returned nine rows. The new path deduplicates before calculating shortfall and discloses generated examples. Live throughput, cost per approved row and relevance targets remain open.

## Acceptance record

Verda ceilings for this test campaign are $20 small, $60 middle and $120 big, inclusive of repeats and hosting. Local development used no paid Verda resources. The checkout has no Verda Cloud client ID or secret, and its public callback setting is localhost. No live payment-return, training, container inference, startup comparison, resource console link or deletion receipt has been verified. Reconcile all live charges before running another benchmark.
