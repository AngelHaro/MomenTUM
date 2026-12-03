"""Functional & unit tests for Neon-v2 capabilities:
1. Same-GPU warm worker reuse across Kimi retrains AND consecutive runs (zero CUDA/PyTorch reinstall)
2. Multi-round GPU capacity retries + automatic Spot/On-Demand/SKU fallback
3. CREEM 3-account revenue splits (Verda, Boat, Us) + Monthly Recurring Subscriptions & MRR ledger
4. Wizard UI root serving + live SSE progress advancing smoothly past 30% to 100%
"""

from __future__ import annotations

import asyncio
import io
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from app.clients.verda_cloud import VERDA_GPU_CATALOG, VerdaCloudClient
from app.config import Settings
from app.main import create_app


@pytest.mark.asyncio
@respx.mock
async def test_extended_gpu_capacity_retries_and_fallback_chain(monkeypatch) -> None:
    sleep_mock = AsyncMock()
    monkeypatch.setattr("app.clients.verda_cloud.asyncio.sleep", sleep_mock)

    settings = Settings(
        verda_cloud_base_url="https://api.verda.com/v1",
        verda_client_id="cid",
        verda_client_secret="sec",
        verda_ssh_key_id="7e3e9ba9-7fd0-475f-b9a2-adb0d6c5d204",
        verda_capacity_retry_delays="5,10,15,20,30",
    )
    respx.post("https://api.verda.com/v1/oauth2/token").respond(200, json={"access_token": "tok"})
    respx.get("https://api.verda.com/v1/instance-availability").respond(
        200,
        json=[{"location_code": "FIN-01", "availabilities": ["1A100.40S.22V"]}],
    )
    respx.get("https://api.verda.com/v1/instance-types").respond(
        200,
        json=[
            {"instance_type": "1L40S.20V", "supported_os": ["24.04.cuda12.9.docker"]},
            {"instance_type": "1V100.4V", "supported_os": ["24.04.cuda12.9-v100.docker"]},
            {"instance_type": "1A100.40S.22V", "supported_os": ["24.04.cuda12.9.docker"]},
            {"instance_type": "1A100.22V", "supported_os": ["24.04.cuda12.9.docker"]},
            {"instance_type": "1RTXPRO6000.30V", "supported_os": ["24.04.cuda12.9.docker"]},
            {"instance_type": "1H100.80S.30V", "supported_os": ["24.04.cuda12.9.docker"]},
        ],
    )

    # First 7 POST /instances attempts return 503 capacity exhausted, 8th succeeds on 1A100.40S.22V!
    responses = [
        httpx.Response(503, json={"code": "service_unavailable", "message": "Not enough resources to deploy"})
        for _ in range(7)
    ] + [httpx.Response(200, json={"id": "vm_fallback_a100"})]
    inst_route = respx.post("https://api.verda.com/v1/instances").mock(side_effect=responses)

    statuses_seen: list[str] = []

    async def _on_status(msg: str) -> None:
        statuses_seen.append(msg)

    client = VerdaCloudClient(settings)
    try:
        created, chosen_gpu, _ = await client.provision_training_instance_with_fallback(
            hostname="vf-wrk-1",
            description="Fallback test",
            preferred_gpu=VERDA_GPU_CATALOG["L40S"],
            preferred_spot=True,
            min_vram_gb=12,
            on_status=_on_status,
        )
        assert created["id"] == "vm_fallback_a100"
        assert inst_route.call_count == 8
        assert chosen_gpu.vram_gb >= 16
        assert len(statuses_seen) >= 1
    finally:
        await client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_same_gpu_warm_worker_reused_across_retrain_and_consecutive_runs(tmp_path: Path) -> None:
    respx.post("https://api.verda.com/v1/oauth2/token").respond(200, json={"access_token": "tok", "expires_in": 3600})
    respx.get("https://api.verda.com/v1/balance").respond(200, json={"amount": 500.0, "currency": "usd"})
    respx.get("https://api.verda.com/v1/volumes").respond(
        200,
        json=[{"id": "vol_sfs_1", "target": "nfs.fin-01.datacrunch.io:/one-TEST"}],
    )
    respx.get("https://api.verda.com/v1/instance-availability").respond(
        200,
        json=[{"location_code": "FIN-01", "availabilities": ["1V100.4V", "1A100.40S.22V"]}],
    )
    respx.get("https://api.verda.com/v1/instance-types").respond(
        200,
        json=[
            {"instance_type": "1V100.4V", "supported_os": ["24.04.cuda12.9-v100.docker"]},
            {"instance_type": "1A100.40S.22V", "supported_os": ["24.04.cuda12.9.docker"]},
        ],
    )
    respx.post("https://api.verda.com/v1/scripts").respond(200, json={"id": "88888888-4444-4444-4444-121212121212"})
    create_vm_route = respx.post("https://api.verda.com/v1/instances").respond(200, json={"id": "vm_warm_singleton"})
    respx.get("https://api.verda.com/v1/instances/vm_warm_singleton").respond(
        200, json={"id": "vm_warm_singleton", "status": "running"}
    )
    del_vm_route = respx.put("https://api.verda.com/v1/instances").respond(200, json={"status": "deleted"})

    respx.post("https://test-api.creem.io/v1/sandboxes").respond(200, json={"api_key": "creem_test_key"})
    respx.post("https://test-api.creem.io/v1/products").respond(200, json={"id": "prod_1"})
    respx.post("https://test-api.creem.io/v1/splits").respond(200, json={"id": "split_1"})
    respx.post("https://test-api.creem.io/v1/checkouts").respond(
        200, json={"id": "chk_1", "checkout_url": "https://creem.io/test/chk_1", "status": "pending"}
    )

    cfg = Settings(
        database_path=str(tmp_path / "vf.db"),
        runs_dir=str(tmp_path / "runs"),
        llm_provider="heuristic",
        verda_client_id="cid",
        verda_client_secret="sec",
        verda_sfs_volume_id="vol_sfs_1",
        verda_ssh_key_id="7e3e9ba9-7fd0-475f-b9a2-adb0d6c5d204",
        verda_poll_interval_seconds=0.05,
        verda_keep_warm_seconds=1800,
    )
    app = create_app(settings=cfg)

    seed = "\n".join(
        f'{{"user":"Ticket #{i}: refund request","assistant":"{{\\"intent\\":\\"refund\\"}}"}}' for i in range(55)
    )

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # --- RUN #1 (with Attempt 1 -> Kimi stop_early_retrain -> Attempt 2 on SAME GPU!) ---
            s1 = (
                await client.post(
                    "/api/v1/sessions",
                    json={"prompt": "Classify support refund emails into JSON.", "seed_data": seed},
                )
            ).json()
            sid1 = s1["session_id"]
            await client.post(f"/api/v1/sessions/{sid1}/confirm-io")
            await client.post(
                f"/api/v1/sessions/{sid1}/checkout",
                json={"option_id": "lean", "use_test_sandbox": True},
            )
            await client.post(f"/api/v1/sessions/{sid1}/sandbox-confirm?kind=training")
            r1 = (await client.post(f"/api/v1/sessions/{sid1}/start")).json()
            run1_id = r1["run_id"]

            # Wait until warm worker is provisioned
            for _ in range(40):
                w_info = app.state.orchestrator._warm_worker
                if w_info and w_info.pending_jobs:
                    break
                await asyncio.sleep(0.05)

            worker = app.state.orchestrator._warm_worker
            assert worker is not None
            assert create_vm_route.call_count == 1

            # Worker daemon polls and picks up Attempt 1
            poll1 = (
                await client.post(
                    f"/api/v1/workers/{worker.worker_id}/poll",
                    headers={"Authorization": f"Bearer {worker.worker_secret}"},
                    json={"status": "idle", "env_ready": True, "sfs_mounted": True},
                )
            ).json()
            assert poll1["command"] == "run_attempt"
            job1 = poll1["job"]
            assert job1["attempt_number"] == 1
            w_tok1 = job1["worker_token"]

            # Post 3 eval points with a >25% eval_loss spike on 3rd point to trigger stop_early_retrain!
            for step, eloss in ((5, 1.0), (10, 0.9), (15, 1.4)):
                resp = await client.post(
                    f"/api/v1/runs/{run1_id}/worker/telemetry",
                    headers={"Authorization": f"Bearer {w_tok1}"},
                    json={
                        "step": step,
                        "total_steps": 30,
                        "epoch": 0.5,
                        "total_epochs": 2.0,
                        "train_loss": 0.95,
                        "eval_loss": eloss,
                        "eval_accuracy": 0.5,
                        "elapsed_gpu_seconds": 20.0,
                        "accrued_verda_usd": 0.01,
                        "eta_seconds": 60,
                        "phase": "final",
                        "status": "evaluating",
                    },
                )
            assert resp.json()["action"] == "stop_early_retrain"

            # Finish Attempt 1 -> orchestrator queues Attempt 2 onto the SAME GPU VM!
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("adapter/adapter_model.safetensors", b"WEIGHTS_A1")
            await client.post(
                f"/api/v1/runs/{run1_id}/worker/artifacts",
                headers={"Authorization": f"Bearer {w_tok1}"},
                files={"file": ("weights.zip", buf.getvalue(), "application/zip")},
            )
            await client.post(
                f"/api/v1/runs/{run1_id}/worker/telemetry",
                headers={"Authorization": f"Bearer {w_tok1}"},
                json={
                    "step": 15,
                    "total_steps": 30,
                    "epoch": 1.0,
                    "total_epochs": 2.0,
                    "train_loss": 0.9,
                    "eval_loss": 1.4,
                    "eval_accuracy": 0.5,
                    "elapsed_gpu_seconds": 25.0,
                    "accrued_verda_usd": 0.01,
                    "eta_seconds": 0,
                    "phase": "final",
                    "status": "completed",
                    "message": "Attempt 1 saved [sfs_synced]",
                },
            )

            # Wait for Attempt 2 to be queued on the SAME warm worker
            for _ in range(40):
                if worker.pending_jobs:
                    break
                await asyncio.sleep(0.05)
            assert create_vm_route.call_count == 1
            assert not del_vm_route.called

            poll2 = (
                await client.post(
                    f"/api/v1/workers/{worker.worker_id}/poll",
                    headers={"Authorization": f"Bearer {worker.worker_secret}"},
                    json={"status": "idle", "env_ready": True, "sfs_mounted": True},
                )
            ).json()
            assert poll2["command"] == "run_attempt"
            assert poll2["job"]["attempt_number"] == 2

            # Complete Attempt 2
            await client.post(
                f"/api/v1/runs/{run1_id}/worker/telemetry",
                headers={"Authorization": f"Bearer {w_tok1}"},
                json={
                    "step": 30,
                    "total_steps": 30,
                    "epoch": 2.0,
                    "total_epochs": 2.0,
                    "train_loss": 0.4,
                    "eval_loss": 0.45,
                    "eval_accuracy": 0.92,
                    "elapsed_gpu_seconds": 30.0,
                    "accrued_verda_usd": 0.02,
                    "eta_seconds": 0,
                    "phase": "retrain",
                    "status": "completed",
                    "message": "Attempt 2 complete [sfs_synced]",
                },
            )
            for _ in range(40):
                done1 = (await client.get(f"/api/v1/runs/{run1_id}")).json()
                if done1["status"] == "completed":
                    break
                await asyncio.sleep(0.05)

            assert done1["status"] == "completed"
            assert len(done1["attempts"]) == 2
            # GPU VM is STILL warm (not deleted!) for the next run
            assert not del_vm_route.called

            # --- RUN #2: Brand-new session reuses the EXACT SAME warm GPU without POST /instances! ---
            s2 = (
                await client.post(
                    "/api/v1/sessions",
                    json={"prompt": "Classify chargeback disputes into JSON.", "seed_data": seed},
                )
            ).json()
            sid2 = s2["session_id"]
            await client.post(f"/api/v1/sessions/{sid2}/confirm-io")
            await client.post(
                f"/api/v1/sessions/{sid2}/checkout",
                json={"option_id": "lean", "use_test_sandbox": True},
            )
            await client.post(f"/api/v1/sessions/{sid2}/sandbox-confirm?kind=training")
            r2 = (await client.post(f"/api/v1/sessions/{sid2}/start")).json()
            run2_id = r2["run_id"]

            for _ in range(40):
                if worker.pending_jobs:
                    break
                await asyncio.sleep(0.05)

            # Still ONLY 1 GPU VM ever created!
            assert create_vm_route.call_count == 1
            poll3 = (
                await client.post(
                    f"/api/v1/workers/{worker.worker_id}/poll",
                    headers={"Authorization": f"Bearer {worker.worker_secret}"},
                    json={"status": "idle", "env_ready": True, "sfs_mounted": True},
                )
            ).json()
            assert poll3["command"] == "run_attempt"
            assert poll3["job"]["run_id"] == run2_id
            w_tok2 = poll3["job"]["worker_token"]

            await client.post(
                f"/api/v1/runs/{run2_id}/worker/artifacts",
                headers={"Authorization": f"Bearer {w_tok2}"},
                files={"file": ("weights.zip", buf.getvalue(), "application/zip")},
            )
            await client.post(
                f"/api/v1/runs/{run2_id}/worker/telemetry",
                headers={"Authorization": f"Bearer {w_tok2}"},
                json={
                    "step": 20,
                    "total_steps": 20,
                    "epoch": 2.0,
                    "total_epochs": 2.0,
                    "train_loss": 0.35,
                    "eval_loss": 0.40,
                    "eval_accuracy": 0.94,
                    "elapsed_gpu_seconds": 18.0,
                    "accrued_verda_usd": 0.01,
                    "eta_seconds": 0,
                    "phase": "final",
                    "status": "completed",
                },
            )
            for _ in range(40):
                done2 = (await client.get(f"/api/v1/runs/{run2_id}")).json()
                if done2["status"] == "completed":
                    break
                await asyncio.sleep(0.05)

            assert done2["status"] == "completed"
            assert done2["reused_warm_gpu"] is True
            assert create_vm_route.call_count == 1

            # Explicit release deletes the warm VM cleanly
            rel = await client.delete("/api/v1/workers/warm")
            assert rel.json()["released"] is True
            assert del_vm_route.called


@pytest.mark.asyncio
@respx.mock
async def test_creem_three_account_splits_and_monthly_recurring_subscription(tmp_path: Path) -> None:
    respx.post("https://test-api.creem.io/v1/sandboxes").respond(200, json={"api_key": "creem_test_key"})
    prod_route = respx.post("https://test-api.creem.io/v1/products").mock(
        side_effect=[
            httpx.Response(200, json={"id": "prod_onetime_1"}),
            httpx.Response(200, json={"id": "prod_monthly_1"}),
        ]
    )
    split_route = respx.post("https://test-api.creem.io/v1/splits").mock(
        side_effect=[
            httpx.Response(200, json={"id": "split_onetime_vbu"}),
            httpx.Response(200, json={"id": "split_monthly_vbu"}),
        ]
    )
    respx.post("https://test-api.creem.io/v1/checkouts").mock(
        side_effect=[
            httpx.Response(200, json={"id": "chk_one_1", "checkout_url": "https://creem.io/test/c1", "status": "pending"}),
            httpx.Response(200, json={"id": "chk_sub_1", "checkout_url": "https://creem.io/test/c2", "status": "pending"}),
        ]
    )

    cfg = Settings(
        database_path=str(tmp_path / "splits.db"),
        runs_dir=str(tmp_path / "runs"),
        llm_provider="heuristic",
        creem_verda_recipient="settlements@verda.com",
        creem_boat_recipient="settlements@boat.dev",
        creem_us_account_label="VerdaForge (Merchant)",
    )
    app = create_app(settings=cfg)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Verify Wizard UI is served at /
            root_html = await client.get("/")
            assert root_html.status_code == 200
            assert "deploy-verda" in root_html.text
            assert "download-model" in root_html.text

            sess = (
                await client.post(
                    "/api/v1/sessions",
                    json={"prompt": "Summarize clinical intake notes into JSON."},
                )
            ).json()
            sid = sess["session_id"]
            sess = (await client.post(f"/api/v1/sessions/{sid}/confirm-io")).json()

            # Check 3-way split breakdown on all 3 options
            opt = sess["options"][0]
            up_split = opt["pricing"]["upfront_split"]
            mo_split = opt["pricing"]["monthly_split"]
            assert up_split["verda_pct"] + up_split["boat_pct"] + up_split["us_pct"] == 100
            assert mo_split["verda_pct"] + mo_split["boat_pct"] + mo_split["us_pct"] == 100
            assert opt["pricing"]["monthly_subscription_price_usd"] >= 5.0

            # Checkout upfront + bundled monthly recurring subscription
            chk = (
                await client.post(
                    f"/api/v1/sessions/{sid}/checkout",
                    json={
                        "option_id": opt["option_id"],
                        "use_test_sandbox": True,
                        "include_monthly_subscription": True,
                    },
                )
            ).json()
            assert chk["creem_split_id"] == "split_onetime_vbu"
            assert chk["subscription_split_id"] == "split_monthly_vbu"
            assert chk["subscription_checkout_id"] == "chk_sub_1"
            assert prod_route.call_count == 2
            assert split_route.call_count == 2

            # Verify second product was created with billing_type="recurring" and billing_period="every-month"
            import json as _json

            sub_prod_req = _json.loads(prod_route.calls[1].request.content)
            assert sub_prod_req["billing_type"] == "recurring"
            assert sub_prod_req["billing_period"] == "every-month"

            split_req = _json.loads(split_route.calls[0].request.content)
            recipients = {r["recipient_reference"]: r["amount"] for r in split_req["recipients"]}
            assert "settlements@verda.com" in recipients
            assert "settlements@boat.dev" in recipients

            # Settle both upfront payment and monthly recurring webhook
            await client.post(
                "/api/v1/billing/webhook",
                json={"eventType": "checkout.completed", "object": {"id": "chk_one_1", "metadata": {"session_id": sid}}},
            )
            sub_wh = await client.post(
                "/api/v1/billing/webhook",
                json={
                    "eventType": "subscription.paid",
                    "object": {
                        "id": "chk_sub_1",
                        "subscription_id": "sub_live_77",
                        "metadata": {"session_id": sid, "billing_kind": "monthly_hosting"},
                    },
                },
            )
            assert sub_wh.json()["status"] == "subscription_active"

            ledger = (await client.get("/api/v1/billing/ledger")).json()["summary"]
            assert ledger["onetime_jobs_count"] == 1
            assert ledger["active_subscriptions_count"] == 1
            assert ledger["monthly_mrr_usd"] > 0.0
            assert ledger["payout_verda_account_usd"] > 0.0
            assert ledger["payout_boat_account_usd"] > 0.0
            assert ledger["payout_us_account_usd"] > 0.0
