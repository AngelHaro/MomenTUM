"""End-to-end FastAPI tests for VerdaForge Neon-attempt: Kimi planning, Sample I/O, CREEM checkout/webhook, live Verda worker early-stop, weights download, and managed Verda deploy."""

from __future__ import annotations

import asyncio
import hmac
import io
import json
import time
import zipfile
from pathlib import Path

import httpx
import pytest
import respx

from momentum.config import Settings
from momentum.main import create_app
from momentum.pipeline.hosting_usage import InvoiceLine, reconcile

from .intake_fixture import register_inference_response


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    [
        "success",
        "failed_evaluation",
        "provider_failure",
        "budget",
        "missing_provider",
        "stalled_upload",
    ],
)
@respx.mock
async def test_full_neon_attempt_workflow_end_to_end(tmp_path: Path, scenario: str) -> None:
    # Mock Verda Cloud OAuth, availability, balance, VM lifecycle, Container deploy & live inference
    respx.post("https://api.verda.com/v1/oauth2/token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok_live", "expires_in": 3600})
    )
    respx.get("https://api.verda.com/v1/balance").mock(
        return_value=httpx.Response(200, json={"amount": 542.79, "currency": "usd"})
    )
    respx.get("https://api.verda.com/v1/instance-availability").mock(
        return_value=httpx.Response(
            200,
            json=[{"location_code": "FIN-01", "availabilities": ["1A100.40S.22V", "1A100.22V"]}],
        )
    )
    respx.get("https://api.verda.com/v1/instance-types").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"instance_type": instance_type, "supported_os": ["24.04.cuda12.9.docker"]}
                for instance_type in ("1A100.40S.22V", "1A100.22V")
            ],
        )
    )
    respx.delete(url__regex=r"https://api.verda.com/v1/scripts/.+").respond(200)
    respx.post("https://api.verda.com/v1/scripts").mock(
        return_value=httpx.Response(200, json={"id": "scr_live_1"})
    )
    respx.post("https://api.verda.com/v1/instances").mock(
        return_value=httpx.Response(200, json={"id": "vm_live_42"})
    )
    respx.get("https://api.verda.com/v1/instances/vm_live_42").mock(
        return_value=httpx.Response(200, json={"id": "vm_live_42", "status": "running"})
    )
    del_vm_route = respx.put("https://api.verda.com/v1/instances").mock(
        return_value=httpx.Response(200, json={"status": "deleted"})
    )
    respx.post("https://api.verda.com/v1/container-deployments").mock(
        return_value=httpx.Response(
            200,
            json={
                "name": "vf-saas-triage",
                "endpoint_base_url": "https://containers.verda.com/vf-saas-triage",
                "status": "deploying",
            },
        )
    )
    respx.post("https://containers.verda.com/vf-saas-triage/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "chatcmpl-verda-live",
                "object": "chat.completion",
                "model": "saas-triage",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": '{"category":"security","priority":"high"}',
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 18, "completion_tokens": 12, "total_tokens": 30},
            },
        )
    )

    respx.get("https://api.verda.com/v1/volumes").respond(
        200,
        json=[
            {
                "id": "2dfd05ec-7976-4404-b579-12d96fcedd0c",
                "target": "nfs.fin-01.verda.com:/fixture",
            }
        ],
    )

    # Mock CREEM live product + checkout creation
    respx.post("https://test-api.creem.io/v1/sandboxes").mock(
        return_value=httpx.Response(200, json={"api_key": "creem_test_key_abc"})
    )
    product_route = respx.post("https://test-api.creem.io/v1/products").mock(
        return_value=httpx.Response(200, json={"id": "prod_vf_1"})
    )
    respx.post("https://test-api.creem.io/v1/splits").respond(200, json={"id": "spl_vf_1"})
    respx.post("https://test-api.creem.io/v1/checkouts").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "chk_vf_999",
                "checkout_url": "https://checkout.creem.io/test/chk_vf_999",
                "status": "pending",
            },
        )
    )

    cfg = Settings(
        creem_sandbox_api_key="creem_test_key_abc",
        creem_sandbox_webhook_secret="fixture-secret",
        database_path=str(tmp_path / "verdaforge.db"),
        runs_dir=str(tmp_path / "runs"),
        llm_provider="verda",
        verda_inference_base_url="https://inference.test/v1",
        verda_client_id="cid_test",
        verda_client_secret="csec_test",
        verda_inference_api_key="dc_test_inf",
        verda_sfs_volume_id="2dfd05ec-7976-4404-b579-12d96fcedd0c",
        verda_ssh_key_id="7e3e9ba9-7fd0-475f-b9a2-adb0d6c5d204",
        verda_poll_interval_seconds=0.05,
        public_base_url="https://boat-demo.example.com",
    )
    register_inference_response()
    app = create_app(settings=cfg)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 0. Status returns live Verda balance
            st = (await client.get("/api/v1/status")).json()
            assert st["verda_balance_usd"] == 542.79

            # 1. Hybrid intake with 55 clean user seed rows (>=50 skips Keenable!)
            seed_55 = "\n".join(
                json.dumps(
                    {
                        "user": f"Support ticket #{i}: billing invoice issue #{100 + i}",
                        "assistant": json.dumps(
                            {"category": ["billing", "security"][i % 2], "priority": "normal"}
                        ),
                    }
                )
                for i in range(55)
            )
            sess_resp = await client.post(
                "/api/v1/sessions",
                json={
                    "prompt": "Fine-tune a fast SaaS support ticket JSON classifier.",
                    "budget_usd": 25.0,
                    "usage": {"requests_per_day": 10000, "request_shape": "structured_json"},
                    "seed_data": seed_55,
                },
            )
            assert sess_resp.status_code == 200
            sess = sess_resp.json()
            sid = sess["session_id"]
            assert sess["seed_audit"]["is_sufficient"] is True
            assert len(sess["sample_io_pairs"]) == 3

            # 1b. The user edits the examples directly; the edits are stored as written
            edited = [
                {"input_text": p["input_text"], "output_text": p["output_text"]}
                for p in sess["sample_io_pairs"]
            ]
            edited[0] = {
                "input_text": "Edited ticket text",
                "output_text": '{"category": "billing", "priority": "normal"}',
            }
            edit_resp = await client.post(
                f"/api/v1/sessions/{sid}/sample-io", json={"pairs": edited}
            )
            assert edit_resp.status_code == 200
            pairs = edit_resp.json()["sample_io_pairs"]
            assert pairs[0]["input_text"] == "Edited ticket text"
            assert pairs[0]["id"] == sess["sample_io_pairs"][0]["id"]
            assert (
                await client.post(f"/api/v1/sessions/{sid}/sample-io", json={"pairs": []})
            ).status_code == 422
            assert (
                await client.post("/api/v1/sessions/sess_missing/sample-io", json={"pairs": edited})
            ).status_code == 404

            # 2. Confirm Sample I/O -> generates 3 fixed-price options with $0 Keenable data cost
            conf_resp = await client.post(f"/api/v1/sessions/{sid}/confirm-io")
            assert conf_resp.status_code == 200
            sess = conf_resp.json()
            assert sess["io_confirmed"] is True
            assert len(sess["options"]) == 3
            balanced = next(o for o in sess["options"] if o["option_id"] == "balanced")
            assert balanced["pricing"]["keenable_data_usd"] == 0.0
            assert (
                balanced["pricing"]["fixed_customer_price_usd"]
                > balanced["pricing"]["base_cogs_usd"]
            )

            # 3. Cannot start training BEFORE CREEM payment (402 Payment Required)
            unpaid_start = await client.post(f"/api/v1/sessions/{sid}/start")
            assert unpaid_start.status_code == 402

            # 4. Create CREEM Checkout & trigger CREEM webhook checkout.completed
            chk_resp = await client.post(
                f"/api/v1/sessions/{sid}/checkout",
                json={"option_id": "balanced", "use_test_sandbox": True},
            )
            assert chk_resp.status_code == 200
            assert json.loads(product_route.calls.last.request.content)["price"] == 2000
            assert chk_resp.json()["checkout_id"] == "chk_vf_999"

            body = json.dumps(
                {
                    "eventType": "checkout.completed",
                    "object": {"id": "chk_vf_999", "metadata": {"session_id": sid}},
                }
            ).encode()
            signature = hmac.digest(b"fixture-secret", body, "sha256").hex()
            wh_resp = await client.post(
                "/api/v1/billing/webhook", content=body, headers={"creem-signature": signature}
            )
            assert wh_resp.status_code == 200
            assert wh_resp.json()["status"] == "paid"

            # 5. Start paid live Verda training run
            if scenario == "budget":
                session = await app.state.store.get_session(sid)
                selected = next(
                    opt for opt in session.options if opt.option_id == session.selected_option_id
                )
                selected.pricing.verda_training_usd = 61
                await app.state.store.save_session(session)
            elif scenario == "missing_provider":
                cfg.verda_client_id = ""
            start_resp = await client.post(f"/api/v1/sessions/{sid}/start")
            if scenario in {"budget", "missing_provider"}:
                assert start_resp.status_code == 428
                assert not respx.calls.last.request.url.path.endswith("/instances")
                return
            assert start_resp.status_code == 200
            run = start_resp.json()
            run_id = run["run_id"]
            assert "worker_token" not in run
            w_tok = (await app.state.store.get_run(run_id)).worker_token

            # Wait briefly for curation + Verda VM provisioning
            for _ in range(40):
                latest = (await client.get(f"/api/v1/runs/{run_id}")).json()
                if latest["attempts"]:
                    break
                await asyncio.sleep(0.05)

            # 6. Simulate real Verda GPU worker downloading dataset, sending eval telemetry (early-stop!), and uploading real weights ZIP
            ds_resp = await client.get(
                f"/api/v1/runs/{run_id}/worker/dataset?split=train",
                headers={"Authorization": f"Bearer {w_tok}"},
            )
            assert ds_resp.status_code == 200
            assert len(ds_resp.text.splitlines()) >= 40

            # Upload real adapter weights ZIP from Verda GPU
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("adapter/adapter_config.json", '{"peft_type":"LORA","r":32}')
                zf.writestr("adapter/adapter_model.safetensors", b"ST_REAL_WEIGHTS")
            if scenario == "stalled_upload":
                cfg.verda_upload_timeout_seconds = 0.05
                await client.post(
                    f"/api/v1/runs/{run_id}/worker/telemetry",
                    headers={"Authorization": f"Bearer {w_tok}"},
                    json={
                        "step": 60,
                        "total_steps": 60,
                        "epoch": 1,
                        "total_epochs": 1,
                        "train_loss": 0.1,
                        "elapsed_gpu_seconds": 1,
                        "accrued_verda_usd": 0,
                        "eta_seconds": 0,
                    },
                )
                for _ in range(60):
                    failed = (await client.get(f"/api/v1/runs/{run_id}")).json()
                    if failed["status"] == "failed":
                        break
                    await asyncio.sleep(0.05)
                assert (
                    failed["status"] == "failed"
                    and "packaging heartbeat" in failed["error_message"]
                )
                assert failed["progress"]["progress_pct"] < 100 and del_vm_route.called
                return
            up_resp = await client.post(
                f"/api/v1/runs/{run_id}/worker/artifacts",
                headers={"Authorization": f"Bearer {w_tok}"},
                files={"file": ("weights.zip", buf.getvalue(), "application/zip")},
            )
            assert up_resp.status_code == 200

            invalid = await client.post(
                f"/api/v1/runs/{run_id}/worker/artifacts",
                headers={"Authorization": f"Bearer {w_tok}"},
                files={"file": ("weights.zip", b"broken", "application/zip")},
            )
            assert invalid.status_code == 422
            # Post mid-training eval reaching target_accuracy -> triggers Kimi stop_early_success!
            tel_resp = await client.post(
                f"/api/v1/runs/{run_id}/worker/telemetry",
                headers={"Authorization": f"Bearer {w_tok}"},
                json={
                    "step": 20,
                    "total_steps": 60,
                    "epoch": 1.8,
                    "total_epochs": 3.0,
                    "train_loss": 0.42,
                    "eval_loss": 0.48,
                    "eval_accuracy": 0.93,
                    "format_compliance": 0.98,
                    "elapsed_gpu_seconds": 360.0,
                    "accrued_verda_usd": 0.18,
                    "eta_seconds": 600,
                    "phase": "final",
                    "status": "evaluating",
                },
            )
            assert tel_resp.status_code == 200
            assert tel_resp.json()["action"] == "stop_early_success"

            assert not del_vm_route.called
            completion = json.loads(tel_resp.request.content)
            completion["status"] = "completed"
            completion["base_revision"] = "a" * 40
            completion["message"] = "[sfs_synced]"
            if scenario == "failed_evaluation":
                completion["eval_accuracy"] = 0.1
            done = await client.post(
                f"/api/v1/runs/{run_id}/worker/artifacts",
                headers={"Authorization": f"Bearer {w_tok}"},
                files={"file": ("weights.zip", buf.getvalue(), "application/zip")},
                data={"completion": json.dumps(completion)},
            )
            assert done.status_code == 200

            if scenario == "failed_evaluation":
                for _ in range(40):
                    pending = (await client.get(f"/api/v1/runs/{run_id}")).json()
                    if len(pending["attempts"]) == 2:
                        break
                    await asyncio.sleep(0.05)
                assert len(pending["attempts"]) == 2
                completion["phase"] = "retrain"
                retried = await client.post(
                    f"/api/v1/runs/{run_id}/worker/artifacts",
                    headers={"Authorization": f"Bearer {w_tok}"},
                    files={"file": ("weights.zip", buf.getvalue(), "application/zip")},
                    data={"completion": json.dumps(completion)},
                )
                assert retried.status_code == 200

            # Wait for background run teardown & completion
            for _ in range(40):
                final_run = (await client.get(f"/api/v1/runs/{run_id}")).json()
                if final_run["status"] in {"completed", "failed"}:
                    break
                await asyncio.sleep(0.05)

            if scenario == "failed_evaluation":
                assert final_run["status"] == "completed"
                assert final_run["progress"]["progress_pct"] == 100
                assert len(final_run["attempts"]) == 2
                assert final_run["final_accuracy"] == 0.1
                assert final_run["progress"]["status_text"] == "Your model is ready to download."
                assert (await client.get(f"/api/v1/runs/{run_id}/download")).status_code == 200
                return
            assert final_run["status"] == "completed"
            snapshot = final_run["progress"]
            assert snapshot["state"] == "completed" and snapshot["stage_number"] == 6
            assert snapshot["revision"] > run["progress"]["revision"]
            replay = await client.post(
                f"/api/v1/runs/{run_id}/worker/telemetry",
                headers={"Authorization": f"Bearer {w_tok}"},
                json=completion,
            )
            assert replay.status_code == 200
            assert (await client.get(f"/api/v1/runs/{run_id}")).json()["progress"] == snapshot
            assert (await client.post(f"/api/v1/runs/{run_id}/mac-export")).json()[
                "state"
            ] == "unsupported"
            assert del_vm_route.called
            assert final_run["early_stop_savings_usd"] > 0.0

            # 7. Internal Verda & CREEM Billing Ledger shows positive profit + early-stop margin bonus
            ledger = (await client.get("/api/v1/billing/ledger")).json()
            assert ledger["summary"]["jobs_count"] == 1
            assert ledger["summary"]["net_profit_usd"] > 0.0
            assert ledger["summary"]["early_stop_margin_bonus_usd"] > 0.0

            # 8. Download weights ZIP
            dl = await client.get(f"/api/v1/runs/{run_id}/download")
            assert dl.status_code == 200
            with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
                assert any(n.endswith("adapter_model.safetensors") for n in zf.namelist())

            # 9. Managed One-Click Deploy to Verda + Bearer-authenticated Live Container Forwarding
            assert (await client.post(f"/api/v1/runs/{run_id}/deploy", json={})).status_code == 428
            now = int(time.time())
            await app.state.store.save_hosting_period(sid, now - 60, now + 3600, 1)
            if scenario == "provider_failure":
                create = respx.post("https://api.verda.com/v1/container-deployments").respond(503)
                failed = await client.post(f"/api/v1/runs/{run_id}/deploy", json={})
                assert failed.status_code == 503
                again = await client.post(f"/api/v1/runs/{run_id}/deploy", json={})
                assert again.json()["status"] == "error" and again.json()["error"]
                assert create.call_count == 1
                return
            dep_resp = await client.post(
                f"/api/v1/runs/{run_id}/deploy",
                json={"min_replicas": 0, "max_replicas": 2, "is_spot": False},
            )
            assert dep_resp.status_code == 200
            dep = dep_resp.json()
            assert dep["api_key"].startswith("vrd_vf_")
            assert dep["status"] == "deploying"
            assert dep["verda_console_url"] == "https://console.verda.com/containers"
            dep_id = dep["deployment_id"]
            repeat = await client.post(f"/api/v1/runs/{run_id}/deploy", json={})
            assert repeat.json()["deployment_id"] == dep_id
            assert not dep["usage_billing_enabled"]
            assert (await client.get(f"/api/v1/runs/{run_id}")).json()["deployment"][
                "deployment_id"
            ] == dep_id

            usage_path = f"/api/v1/deployments/{dep_id}/usage"
            assert (await client.get(usage_path)).json()["verified_usage_usd"] == 0
            line = InvoiceLine(
                provider_line_id="invoice-1#line-1",
                deployment_id=dep_id,
                replica_minutes=5,
                usd_per_replica_minute="0.04",
                invoice_usd="0.20",
            )
            assert await reconcile(cfg.database_path, line)
            assert not await reconcile(cfg.database_path, line)
            usage = (await client.get(usage_path)).json()
            assert usage["verified_usage_usd"] == 0.20 and usage["customer_charged_usd"] == 0
            unauth = await client.post(
                f"/api/v1/deployments/{dep_id}/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "Unauthorized token alert"}]},
            )
            assert unauth.status_code == 401

            path = f"/api/v1/deployments/{dep_id}/v1/chat/completions"
            kwargs = {
                "headers": {"Authorization": f"Bearer {dep['api_key']}"},
                "json": {"messages": [{"role": "user", "content": "Classify ticket"}]},
            }
            route = respx.post("https://containers.verda.com/vf-saas-triage/v1/chat/completions")
            route.respond(503)
            assert (await client.post(path, **kwargs)).status_code == 503
            route.respond(200, json={"id": "chatcmpl-verda-live"})
            responses = await asyncio.gather(
                client.post(path, **kwargs), client.post(path, **kwargs)
            )
            assert sorted(r.status_code for r in responses) == [200, 429]
            assert route.call_count == 2  # Failed inference and one successful request.
            await app.state.store.save_hosting_period(sid, now - 60, now + 3600, 1)
            assert (await client.post(path, **kwargs)).status_code == 429
            # A new paid period starts with a fresh allowance.
            await app.state.store.save_hosting_period(sid, now, now + 30 * 86400, 1)
            assert (await client.post(path, **kwargs)).status_code == 200
            assert (await client.post(path, **kwargs)).status_code == 429
