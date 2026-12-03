# Backend delivery handoff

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
