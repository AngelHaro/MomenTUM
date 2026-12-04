# MomenTUM

MomenTUM turns a task description and example inputs and outputs into a fine-tuned small language model. This README covers the `new-site-frontend-test-payment-and-API` branch. It combines the new website, Creem test checkout and a prepaid training API. Customers receive a downloadable model ZIP. Managed model hosting is marked **coming soon**.

## Choose a workflow

| Entry point | What happens | External services |
| --- | --- | --- |
| Website at `/` | Describe the task, review examples, choose a plan, check out, follow training and download the result. Small, Medium and Big training plans are $5, $20 and $50 respectively. | Creem processes a test payment. The backend can use real inference, source data and paid Verda GPU time. |
| Browser demo at `/?demo=1` | Walk through the website with simulated checkout, training and delivery. | The frontend supplies simulated responses. Use this for a UI walkthrough. |
| Marketplace API at `/v1` | A buyer redeems a Creem grant for a bearer key and spends one prepaid run on a Small model. | The API uses a separately configured Marketplace product. A review key can check its balance. A fulfilled purchase with a compute-enabled key can start real training. |

The browser demo is the quickest way to explore the product. For an integration test of checkout, open the ordinary homepage and use the Creem test store. The website prices above apply to website plans. The Marketplace product has its own price in Creem.

## Run locally

Use Python 3.11 or later on Linux or macOS. The Marketplace dispatcher uses the Unix `fcntl` module. Run these commands from the repository root in a checkout of this branch.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
cp -n .env.example .env
PYTHONPATH=backend python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [the local demo](http://127.0.0.1:8000/?demo=1) for a walkthrough, [the local website](http://127.0.0.1:8000/) for the connected flow, or [the API explorer](http://127.0.0.1:8000/docs) for request and response schemas. FastAPI serves the checked-in site directly. The previous wizard and Studio remain available at `/wizard` and `/studio`.

## How a run works

1. **Plan.** The website collects the user's brief, constraints and optional training data. The backend uses the configured inference provider to produce sample input/output pairs for review.
2. **Check out.** The user selects a model and completes Creem test checkout. On the Marketplace path, Creem grants the buyer access and each accepted training submission reserves one prepaid order.
3. **Curate.** The backend gathers task-relevant examples from configured sources including Keenable and Hugging Face, then validates their format. The progress log shows whether a delay occurred during collection, GPU provisioning or training.
4. **Train.** The backend orchestrates a Verda GPU worker. The worker reports progress to the public backend and uploads the trained artifact. A test payment can therefore incur real infrastructure costs.
5. **Deliver.** The website offers the ZIP when the archive is ready. API clients poll their job and fetch its download URL using the same bearer key. Boat serves the archive independently of the GPU's local working directory.

## Configuration

Start with [.env.example](.env.example). Keep private values in the deployment environment or a private local `.env`. Restart the backend after changing its configuration.

| Purpose | Settings and expectations |
| --- | --- |
| Origins | `PUBLIC_BASE_URL` is the externally reachable backend HTTPS origin used by GPU workers. Set `FRONTEND_BASE_URL` to the customer-facing origin for checkout returns. Both can point to the same Boat host. A remote GPU cannot call a laptop's localhost. |
| Persistent state | `DATABASE_PATH` defaults to `data/verdaforge.db`; `RUNS_DIR` defaults to `data/runs`. Preserve both across releases. Give this test deployment its own database and artifact directory. |
| Planning and curation | Configure `LLM_PROVIDER`, `VERDA_INFERENCE_API_KEY` and `KEENABLE_API_KEY`. Supply `HF_TOKEN` when the selected Hugging Face resources require authenticated access. |
| GPU provisioning | Configure `VERDA_CLIENT_ID` and `VERDA_CLIENT_SECRET`. The documented deployment uses FIN-01, an A100 SXM 40 GB and `VERDA_CUDA_IMAGE=24.04.cuda12.9.docker`. Download-only runs use local GPU disk and upload the resulting ZIP to Boat. |
| Test checkout | Use `CREEM_SANDBOX_API_KEY` from the intended test store. Set `CREEM_SANDBOX_WEBHOOK_SECRET` to the signing secret for this backend's webhook endpoint. |
| Marketplace | Set `MARKETPLACE_PRODUCT_ID`, `MARKETPLACE_LISTING_URL` and a stable, private `MARKETPLACE_KEY_SECRET`. The product ID enables the submission dispatcher. |
| Boat provisioning | The deployment machine uses `BOAT_API_KEY` to create the sandbox and expose its port. The public website runs on Boat independently of the deployment machine. |

## Configure Creem Marketplace fulfillment

1. In the intended Creem test store, configure a one-time Small training product for seller-issued access and associate it with the listing. Each purchase grants one run. The app handles the buyer credential and balance.
2. Register the backend's public `POST /api/v1/billing/webhook` endpoint for Marketplace grant delivery. Store its signing secret in `CREEM_SANDBOX_WEBHOOK_SECRET`. The receiver verifies the `creem-signature` header before processing a grant.
3. Set the listing base URL to the backend origin, credential name to `MOMENTUM_API_KEY`, authentication to `Authorization: Bearer {{MOMENTUM_API_KEY}}`, and the account check and balance paths to `GET /v1/me`.
4. Generate a separate `MARKETPLACE_KEY_SECRET` (for example with `openssl rand -hex 32`) and keep it stable across redeployments. A retried provision uses it to reproduce the original credential. Set the product ID and purchase listing URL from the same store.
5. Verify fulfillment with a Creem-issued grant and call `GET /v1/me` using the returned buyer key. An unsigned webhook returning HTTP 401 confirms the receiver enforces signatures. End-to-end verification requires an accepted signed event and a usable buyer key.

The receiver supports provisioning, top-ups, account revocation and individual credit revocation. Replayed grant operations are idempotent. [Creem seller documentation](https://docs.creem.io/features/agentic-marketplace.md)

## Use the buyer API

Set `MOMENTUM_BASE_URL` to your backend origin and load `MOMENTUM_API_KEY` from the buyer's grant. The merchant's Creem key belongs on the server. First check the account and its remaining runs.

```sh
curl -fsS "$MOMENTUM_BASE_URL/v1/me" \
  -H "Authorization: Bearer $MOMENTUM_API_KEY"
```

To spend one run, supply a task of 10–4,000 characters and 1–500 examples. Each example has nonempty string fields `input` and `output`. Choose a fresh idempotency key for each intended job. Reuse that key and the same payload if the network drops during submission.

```sh
curl -sS -X POST "$MOMENTUM_BASE_URL/v1/train" \
  -H "Authorization: Bearer $MOMENTUM_API_KEY" \
  -H 'Idempotency-Key: support-classifier-001' \
  -H 'Content-Type: application/json' \
  -d '{"task":"Categorize support tickets by department.","examples":[{"input":"My invoice is wrong","output":"billing"}]}'
```

HTTP 202 returns a `job_id` and relative `status_url`. Set `JOB_ID` to that returned ID. Poll the status endpoint until `download_url` is populated, then download the ZIP.

```sh
curl -fsS "$MOMENTUM_BASE_URL/v1/jobs/$JOB_ID" \
  -H "Authorization: Bearer $MOMENTUM_API_KEY"

curl -fL "$MOMENTUM_BASE_URL/v1/jobs/$JOB_ID/download" \
  -H "Authorization: Bearer $MOMENTUM_API_KEY" -o model.zip
```

| API response | Meaning and next action |
| --- | --- |
| 401 | Supply the active buyer bearer key. On the webhook route, check the endpoint signing secret and signature instead. |
| 402 | No unspent run is available. The response includes the configured purchase URL. |
| 403 on training | This is a Marketplace review key. Use it for account verification. |
| 404 on job lookup | Check the job ID and use the account that submitted it. |
| 409 on submission | The same idempotency key was already used with a different payload. |
| 422 | Check the validation detail, example count, field lengths and combined dataset size. |

If dispatch fails before a run record exists, the reservation is released. Submit a new intended attempt with a new idempotency key. A repeat submission with the original key returns the original job.

## Deploy and operate

For a **fresh Boat instance**, configure the local deployment environment and ensure the new sandbox can clone the repository. The following command requests a four-hour sandbox and exposes port 8000. Save the sandbox ID, public URL and webhook URL printed by the script.

```sh
.venv/bin/python scripts/deploy_boat.py \
  --branch new-site-frontend-test-payment-and-API \
  --name momentum-newsite-test-api --port 8000 --ttl 14400
```

For an **existing working instance**, use its own sandbox ID, public origin, active configuration and persistent data paths. Check for active runs and queued work before restarting. The deployment runbook covers staging an exact revision, preserving the process environment and private files, backing up SQLite, checking health and rolling back. Its baseline table and example public URLs refer to an older deployment. [Boat deployment runbook](docs/boat-deployment.md)

For a **separate Cloudflare Pages frontend**, set the build's API origin to the test Boat host and the backend's checkout return origin to the Pages preview. Build from the repository root and use the preview deployment procedure in the runbook.

```sh
python scripts/build_site.py --pages "${TEST_BOAT_URL:?Set the public test backend HTTPS origin}"
```

After deployment, check the homepage, `/health`, and `/api/v1/status`. Verify checkout returns to the intended frontend and worker callbacks reach the backend. A passing health check establishes that FastAPI is serving requests. Payment fulfillment, GPU execution and archive delivery each require their own check.

## Troubleshooting

| Symptom | Where to look |
| --- | --- |
| Planning stalls or curation yields too few examples | Check backend progress and source-provider responses. Confirm inference and Keenable credentials, inspect dataset availability, and use relevant seed examples when available. |
| Verda rejects instance creation for storage quota | Check boot-volume quota and volumes in the Verda trash. A download-only job still needs a VM boot disk. Review stored data before deleting anything. |
| GPU bootstrap or callbacks fail | Check the selected GPU/image combination, dependency installation logs and reachability of `PUBLIC_BASE_URL` from the worker. |
| A test checkout works but the buyer has no API grant | Verify the Marketplace product, listing, store, webhook destination and signing secret together. Browser checkout and Marketplace fulfillment have separate flows. |
| The site opens but a completed ZIP is missing after deployment | Check that the release uses the original database **and** runs directory. Inspect the artifact upload and readiness state for that job. |

## Development and verification

Run the backend tests from the repository root after installing the development dependencies. The focused Marketplace suite exercises grants, balances, concurrent reservations, job submission and refunds using test fixtures.

```sh
python -m pytest -q backend/tests/test_marketplace.py
python -m pytest -q
```

| Location | Responsibility |
| --- | --- |
| [frontend/site](frontend/site/README.md) | Website sections, CSS and JavaScript. Edit the section sources and run `python scripts/build_site.py` to regenerate the homepage. |
| [backend/app/api](backend/app/api/) | FastAPI routes for website sessions, worker callbacks, downloads, billing and the buyer API. |
| [backend/app/marketplace.py](backend/app/marketplace.py) | SQLite-backed buyer accounts, order reservations and queued submissions. |
| [backend/app/pipeline](backend/app/pipeline/) | Planning, dataset curation, pricing, training orchestration and artifact handling. |
| [backend/app/clients](backend/app/clients/) | Provider integrations for payments, cloud infrastructure, inference and data collection. |
| [deploy/pages](deploy/pages/) | Generated assets for the separate Cloudflare frontend. |
| [backend/tests](backend/tests/) | Backend regression suites. |
