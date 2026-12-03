# Person 1 · Training, data and model delivery

[MomenTUM main at edcc1c9](https://github.com/JuliGH6/MomenTUM/tree/edcc1c9) · Implementation plan only

## Agree once, then work in parallel

Spend 30 minutes agreeing on these proposed additions to the existing API. Person 1 owns backend changes. Person 2 owns the browser experience and can start with fixtures immediately. Preserve existing clients and the adapter ZIP.

- **Progress** — Use the same snapshot for polling and server-sent events. Include run ID, increasing revision, state, stage number and count, stage label, overall percentage, last heartbeat and actionable error. Ignore stale revisions. Only successful completion earns 100%.
- **Deployment** — Agree on deployment ID, readiness, endpoint, console link and error fields. Starting a deployment twice for the same request must reuse the original result.
- **Mac export** — Report availability separately from training. Return state (unavailable, preparing, ready or failed), compatibility, byte size, checksum, download URL when ready and a reason when unavailable. Export failure must leave the original download usable.
- **Integration** — Share fixtures for running, stale, failed and complete jobs on day one. Before release, use the same real training run to verify paid return, completion, Verda inference and offline Mac inference. Record run ID, timings and redacted evidence. Use test payments and agreed compute limits.

**Branch** `feature/pipeline-optimization` · Own backend, API schemas, training images, export tooling, agent documentation and backend tests. Keep frontend edits with Person 2.

## 1. Resolve the 6/6 stall and support Verda output · P0

- [ ] Reproduce the 98% stall. Correlate trainer logs, adapter upload, archive validation, persisted state, cleanup, event delivery and polling by run ID. Identify the last successful operation before changing behavior.
- [ ] In `backend/app/pipeline/orchestrator.py` and `trainer.py`, map local stage progress into one overall value. Start with boundaries 0, 5, 25, 35, 45, 95 and 100 percent. Calibrate against actual timings. Handle skipped stages and retries without regression.
- [ ] Persist terminal state before emitting completion. Verify the promised training artifact is readable. Add stage-specific deadlines, heartbeat monitoring and recoverable errors. Exercise lost callbacks, duplicate completion, upload failure and reconnects.
- [ ] Support Person 2’s Verda investigation. Trace deploy request through container readiness and a real inference response. Correct backend failures, missing URLs or status mismatches. Return actionable errors and prevent duplicate billable deployments.

**Done when** a missed final event recovers through polling, a stalled upload exits with a reason, and the same trained model responds through Verda. Confirm cleanup after testing.

## 2. Deliver a ready-to-run Mac download · P0

The trainer currently packages a LoRA adapter and tokenizer. The customer should be able to download one package, open it and enter a prompt without finding base weights, installing Python or using Terminal.

- [ ] Target Apple Silicon first. Establish minimum macOS, RAM and disk requirements per supported model. Confirm rights to redistribute the base weights and runtime before offering each package.
- [ ] Merge the adapter into its exact base model revision using suitable precision. Preserve tokenizer, special tokens and chat template. Compare outputs with the original adapter-enabled model on fixed evaluation prompts.
- [ ] For supported architectures, convert to GGUF and evaluate a 4-bit quantization against the same prompts. Document quality and memory thresholds before selecting a default.
- [ ] Bundle the model with a signed, notarized Mac app containing a compatible local inference runtime and simple prompt window. Package it as a downloadable disk image. Coordinate the signing identity early. A GGUF file alone does not satisfy the one-open experience.
- [ ] Generate exports asynchronously, reuse by model revision and export version, publish atomically and expose the agreed metadata. Keep credentials and training data out of the bundle. Explain unsupported models and retain the adapter option.

**Done when** a clean supported Mac with no developer tools or model runner installed can open the downloaded app through normal macOS checks, disconnect from the internet, answer a task-specific prompt and relaunch successfully. Record hardware, first-response time, package size and quality comparison. Flag signing or licensing blockers explicitly.

## 3. Reduce GPU startup time · P1

- [ ] Time provisioning, environment setup, model download, GPU loading and first training batch separately. Compare fresh instances, shared-cache starts and warm reuse on the same GPU and model.
- [ ] Inspect the local virtual environment readiness marker and existing shared pip and Hugging Face caches in `trainer.py`. Check which survive instance replacement. Avoid reinstalling compatible libraries.
- [ ] Verify Verda image support. Benchmark a pinned prebuilt image against the current bootstrap, including image pull time. Validate driver and GPU compatibility, invalidate stale caches and retain a tested fallback.
- [ ] Prepare data before allocating the GPU where possible. Keep teardown and spending controls intact.

**Done when** a before/after report covers at least three comparable runs per tested path, time to first batch and billed idle time. Aim for 70% less repeat dependency setup time without increasing overall startup cost.

## 4. Improve extraction efficiency · P1

- [ ] Profile `backend/app/pipeline/curator.py` by source. Preserve existing concurrent searches and deduplication. Benchmark sufficient seeds, sparse seeds and noisy external results.
- [ ] Audit schema, cleanliness and balance first. Skip external searches for at least 50 clean, balanced examples per the spec. Rank and deduplicate URLs before fetching, strip boilerplate and remove near-duplicates before expensive processing.
- [ ] Bound concurrent requests, batch compatible examples, cache permitted results and stop when coverage is met. Record provenance, license, rejection reasons and source failures.
- [ ] Compare accepted examples per minute, cost per accepted row, duplicates, format validity and human-reviewed relevance on identical inputs.

**Done when** accepted rows all validate and quality holds. Proposed targets are 50% less elapsed time, 30% lower cost per accepted row and under 2% duplicates.

## 5. Expand the agent constitution · P1

- [ ] Write `docs/AGENT_CONSTITUTION.md` and task instructions for planning, curation, training, evaluation and deployment. Align `prompts.py` and the relevant pipeline modules.
- [ ] For every task specify objective, inputs, allowed actions, prohibited actions, output schema, success evidence, failure behavior, retry limit, spending limit and escalation owner.
- [ ] Cover confirmed examples, source provenance, synthetic-data disclosure, model choice, evaluation thresholds, early stopping, retraining, verified payment, resource cleanup and honest reporting.
- [ ] Enforce financial and operational limits in code. Add tests for insufficient data, exceeded budget, failed evaluation and unavailable providers.

**Handoff** — Supply API examples, regression tests, benchmarks, supported Mac configurations and a reproducible release candidate to Person 2.
