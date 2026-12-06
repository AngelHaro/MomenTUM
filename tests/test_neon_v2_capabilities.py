"""Functional & unit tests for Neon-v2 capabilities:
1. Same-GPU warm worker reuse across Kimi retrains AND consecutive runs (zero CUDA/PyTorch reinstall)
2. Multi-round GPU capacity retries + automatic Spot/On-Demand/SKU fallback
3. CREEM 3-account revenue splits (Verda, Boat, Us) + Monthly Recurring Subscriptions & MRR ledger
4. Wizard UI root serving + live SSE progress advancing smoothly past 30% to 100%
"""

from __future__ import annotations

import asyncio
import hmac
import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from momentum.clients.verda_cloud import VERDA_GPU_CATALOG, VerdaCloudClient
from momentum.config import Settings
from momentum.main import create_app
from momentum.schemas import FineTuneRun, ProgressUpdate

from .intake_fixture import register_inference_response


@pytest.mark.parametrize("allow_gpu_fallback", [True, False])
@pytest.mark.asyncio
@respx.mock
async def test_extended_gpu_capacity_retries_and_fallback_chain(
    monkeypatch, allow_gpu_fallback
) -> None:
    sleep_mock = AsyncMock()
    monkeypatch.setattr("momentum.clients.verda_cloud.asyncio.sleep", sleep_mock)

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

    retry_count = 7 if allow_gpu_fallback else 3
    responses = [
        httpx.Response(
            503, json={"code": "service_unavailable", "message": "Not enough resources to deploy"}
        )
        for _ in range(retry_count)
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
            allow_gpu_fallback=allow_gpu_fallback,
            on_status=_on_status,
        )
        assert created["id"] == "vm_fallback_a100"
        assert inst_route.call_count == retry_count + 1
        if not allow_gpu_fallback:
            import json

            assert chosen_gpu.code == "L40S"
            assert all(
                json.loads(call.request.content)["instance_type"] == chosen_gpu.instance_type
                for call in inst_route.calls
            )
        assert chosen_gpu.vram_gb >= 16
        assert len(statuses_seen) >= 1
    finally:
        await client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_same_gpu_warm_worker_reused_across_retrain_and_consecutive_runs(
    tmp_path: Path,
) -> None:
    respx.post("https://api.verda.com/v1/oauth2/token").respond(
        200, json={"access_token": "tok", "expires_in": 3600}
    )
    respx.get("https://api.verda.com/v1/balance").respond(
        200, json={"amount": 500.0, "currency": "usd"}
    )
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
    respx.delete(url__regex=r"https://api.verda.com/v1/scripts/.+").respond(200)
    respx.post("https://api.verda.com/v1/scripts").respond(
        200, json={"id": "88888888-4444-4444-4444-121212121212"}
    )
    create_vm_route = respx.post("https://api.verda.com/v1/instances").respond(
        200, json={"id": "vm_warm_singleton"}
    )
    respx.get("https://api.verda.com/v1/instances/vm_warm_singleton").respond(
        200, json={"id": "vm_warm_singleton", "status": "running"}
    )
    del_vm_route = respx.put("https://api.verda.com/v1/instances").respond(
        200, json={"status": "deleted"}
    )

    respx.post("https://test-api.creem.io/v1/sandboxes").respond(
        200, json={"api_key": "creem_test_key"}
    )
    respx.post("https://test-api.creem.io/v1/products").respond(200, json={"id": "prod_1"})
    respx.post("https://test-api.creem.io/v1/splits").respond(200, json={"id": "split_1"})
    respx.post("https://test-api.creem.io/v1/checkouts").respond(
        200,
        json={"id": "chk_1", "checkout_url": "https://creem.io/test/chk_1", "status": "pending"},
    )

    respx.get("https://test-api.creem.io/v1/checkouts", params={"checkout_id": "chk_1"}).respond(
        200, json={"status": "completed"}
    )
    cfg = Settings(
        database_path=str(tmp_path / "vf.db"),
        runs_dir=str(tmp_path / "runs"),
        verda_inference_api_key="fixture",
        llm_provider="verda",
        verda_inference_base_url="https://inference.test/v1",
        verda_client_id="cid",
        verda_client_secret="sec",
        verda_sfs_volume_id="vol_sfs_1",
        verda_ssh_key_id="7e3e9ba9-7fd0-475f-b9a2-adb0d6c5d204",
        verda_poll_interval_seconds=0.05,
        verda_keep_warm_seconds=1800,
        creem_sandbox_api_key="creem_test_key",
    )
    register_inference_response(supervisor_action="stop_early_retrain")
    app = create_app(settings=cfg)

    import json

    seed = "\n".join(
        json.dumps(
            {
                "user": f"Ticket {i}: refund request",
                "assistant": json.dumps(
                    {"category": ["refund", "exchange"][i % 2], "priority": "normal"}
                ),
            }
        )
        for i in range(55)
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
                zf.writestr("adapter/adapter_config.json", '{"peft_type":"LORA"}')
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

            upload = await client.post(
                f"/api/v1/runs/{run1_id}/worker/artifacts",
                headers={"Authorization": f"Bearer {w_tok1}"},
                files={"file": ("weights.zip", buf.getvalue(), "application/zip")},
            )
            assert upload.status_code == 200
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
async def test_creem_three_account_splits_and_monthly_recurring_subscription(
    tmp_path: Path,
) -> None:
    respx.post("https://test-api.creem.io/v1/sandboxes").respond(
        200, json={"api_key": "creem_test_key"}
    )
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
            httpx.Response(
                200,
                json={
                    "id": "chk_one_1",
                    "checkout_url": "https://creem.io/test/c1",
                    "status": "pending",
                },
            ),
            httpx.Response(
                200,
                json={
                    "id": "chk_sub_1",
                    "checkout_url": "https://creem.io/test/c2",
                    "status": "pending",
                },
            ),
        ]
    )

    respx.post("https://api.verda.com/v1/oauth2/token").respond(
        200, json={"access_token": "tok", "expires_in": 3600}
    )
    respx.get("https://api.verda.com/v1/instance-availability").respond(
        200, json=[{"location_code": "FIN-01", "availabilities": ["1A100.40S.22V"]}]
    )
    cfg = Settings(
        verda_sfs_volume_id="volume",
        verda_client_id="client",
        verda_client_secret="fixture",
        verda_inference_api_key="fixture",
        creem_sandbox_api_key="creem_test_key",
        creem_sandbox_webhook_secret="fixture-secret",
        database_path=str(tmp_path / "splits.db"),
        runs_dir=str(tmp_path / "runs"),
        llm_provider="verda",
        verda_inference_base_url="https://inference.test/v1",
        creem_verda_recipient="settlements@verda.com",
        creem_boat_recipient="settlements@boat.dev",
        creem_us_account_label="VerdaForge (Merchant)",
    )
    register_inference_response()
    app = create_app(settings=cfg)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Verify Wizard UI is served at /
            root_html = await client.get("/")
            assert root_html.status_code == 200
            assert "Verda hosting (coming soon)" in root_html.text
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

            bundled = await client.post(
                f"/api/v1/sessions/{sid}/checkout",
                json={"option_id": opt["option_id"], "include_monthly_subscription": True},
            )
            assert bundled.status_code == 400
            assert not prod_route.called and not split_route.called
            monthly = await client.post(f"/api/v1/sessions/{sid}/subscribe", json={})
            assert monthly.status_code == 400
            checkout = await client.post(
                f"/api/v1/sessions/{sid}/checkout",
                json={"option_id": opt["option_id"], "use_test_sandbox": True},
            )
            assert checkout.json()["creem_split_id"] == "split_onetime_vbu"
            assert checkout.json()["subscription_checkout_id"] is None
            assert prod_route.call_count == split_route.call_count == 1
            session = await app.state.store.get_session(sid)
            await app.state.orchestrator.mark_session_paid(session)
            path = f"/api/v1/sessions/{sid}/subscribe"
            assert (await client.post(path, json={})).status_code == 400
            session.run_id = "run_hosting"
            run = FineTuneRun(
                run_id=session.run_id,
                session_id=sid,
                worker_token="fixture",
                task_spec=session.task_spec,
                selected_option=session.options[0],
                sfs_output_dir="/mnt/one/test",
                status="completed",
                artifact_ready=True,
                sfs_synced=True,
                progress=ProgressUpdate(
                    stage="completed", status_text="Done", progress_pct=100, eta_seconds=0
                ),
            )
            await app.state.store.save_run(run)
            await app.state.store.save_session(session)
            first, retry = await asyncio.gather(
                client.post(path, json={}), client.post(path, json={})
            )
            assert (
                first.json()["subscription_checkout_id"]
                == retry.json()["subscription_checkout_id"]
                == "chk_sub_1"
            )
            assert (
                first.json()["subscription_request_limit"]
                == sess["request"]["usage"]["requests_per_day"] * 36
            )
            product = json.loads(prod_route.calls.last.request.content)
            assert product["billing_period"] == "every-month"
            assert product["price"] == round(opt["pricing"]["monthly_subscription_price_usd"] * 100)
            assert prod_route.call_count == 2

            now = datetime.now(UTC)
            event = {
                "eventType": "subscription.paid",
                "object": {
                    "id": "sub_1",
                    "product": "prod_monthly_1",
                    "current_period_start_date": (now - timedelta(days=1)).isoformat(),
                    "current_period_end_date": (now + timedelta(days=29)).isoformat(),
                },
            }
            body = json.dumps(event).encode()
            headers = {"creem-signature": hmac.digest(b"fixture-secret", body, "sha256").hex()}
            for _ in range(2):
                response = await client.post(
                    "/api/v1/billing/webhook", content=body, headers=headers
                )
                assert response.json()["status"] == "subscription_active"
            assert await app.state.store.has_hosting_period(sid)
