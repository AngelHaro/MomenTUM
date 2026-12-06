import asyncio
import hashlib
import hmac
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from momentum.api.agents import dispatch_one
from momentum.config import Settings
from momentum.main import create_app
from momentum.pipeline.planner_agent import _fallback_task_spec
from momentum.schemas import UsageProfile


@pytest.fixture
async def api(tmp_path, monkeypatch):
    cfg = Settings(
        _env_file=None,
        database_path=str(tmp_path / "app.db"),
        runs_dir=str(tmp_path),
        creem_sandbox_webhook_secret="fixture",
        marketplace_product_id="small",
        marketplace_key_secret="issuing-secret",
        verda_client_id="fixture",
        verda_client_secret="fixture",
        llm_provider="verda",
        verda_inference_api_key="test",
    )
    # Drive the durable queue explicitly so the tests can inspect its transitions.
    monkeypatch.setattr("momentum.api.agents.dispatch_jobs", AsyncMock())
    app = create_app(settings=cfg)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client, app.state


async def grant(
    client,
    action="provision",
    grant_id="a",
    op="initial",
    order="order",
    test=False,
    secret=b"fixture",
):
    body = json.dumps(
        {
            "eventType": "marketplace.grant.requested",
            "object": {
                "grantId": grant_id,
                "operationId": op,
                "action": action,
                "productId": "small",
                "test": test,
                "order": {"id": order, "status": "paid"},
            },
        }
    ).encode()
    return await client.post(
        "/api/v1/billing/webhook",
        content=body,
        headers={"creem-signature": hmac.new(secret, body, hashlib.sha256).hexdigest()},
    )


def headers(response):
    return {
        "Authorization": "Bearer " + response.json()["env"]["MOMENTUM_API_KEY"],
        "Idempotency-Key": "one",
    }


body = {
    "task": "Classify each support ticket.",
    "examples": [{"input": "Charged twice", "output": "billing"}],
}


async def test_marketplace_grants_and_concurrent_reservations(api):
    client, state = api
    assert (await grant(client, secret=b"wrong")).status_code == 401
    first = await grant(client)
    assert (await grant(client)).json() == first.json()
    auth = headers(first)
    assert (await client.get("/v1/me", headers=auth)).json()["remaining_runs"] == 1
    replies = await asyncio.gather(
        *(client.post("/v1/train", headers=auth, json=body) for _ in range(5))
    )
    assert all(r.status_code == 202 and r.json() == replies[0].json() for r in replies)
    conflict = await client.post(
        "/v1/train", headers=auth, json={**body, "task": "A different task."}
    )
    assert conflict.status_code == 409
    repeat = {**auth, "Idempotency-Key": "two"}
    assert (await client.post("/v1/train", headers=repeat, json=body)).status_code == 402
    top = await grant(client, "top_up", op="top", order="second")
    assert top.json() == {"status": "ready"}
    assert (await grant(client, "top_up", op="top", order="second")).json() == top.json()
    await grant(client, "revoke_credit", op="refund", order="second")
    assert (await client.get("/v1/me", headers=auth)).json()["remaining_runs"] == 0
    outsider = headers(await grant(client, grant_id="b", op="other", order="other"))
    url = replies[0].json()["status_url"]
    for path in [url, url + "/download"]:
        assert (await client.get(path, headers=outsider)).status_code == 404
    review = headers(await grant(client, grant_id="review", op="review", order="review", test=True))
    assert (await client.get("/v1/me", headers=review)).json()["test"]
    assert (await client.post("/v1/train", headers=review, json=body)).status_code == 403
    await grant(client, "revoke", op="cancel")
    assert (await client.get("/v1/me", headers=auth)).status_code == 401
    assert not await state.marketplace.queued()


async def test_marketplace_pipeline(api, monkeypatch, tmp_path):
    client, state = api
    auth = headers(await grant(client))
    job = (await client.post("/v1/train", headers=auth, json=body)).json()["job_id"]
    proposal = {
        "model_id": "Qwen/Qwen2.5-0.5B-Instruct",
        "serving_gpu": "A100_40GB",
        "lora_r": 8,
        "learning_rate": 0.0001,
        "epochs": 1,
        "use_spot_for_pilot": False,
        "estimated_gpu_hours": 1,
        "pilot_runs": 1,
        "estimated_duration_minutes": 10,
        "expected_accuracy_range": "80-90%",
        "tradeoffs": "speed",
        "data_strategy": "seed",
        "target_dataset_examples": 60,
        "max_device_batch_size": 4,
    }
    replies = [
        {
            "task_spec": _fallback_task_spec(body["task"], UsageProfile()).model_dump(),
            "sample_io_pairs": body["examples"] * 3,
            "clarifying_questions": ["Format?"],
            "assistant_message": "Review examples",
        },
        {
            "assistant_message": "Ready",
            "option_proposals": [
                dict(proposal, option_id=t, recommended=t == "lean")
                for t in ("lean", "balanced", "max_accuracy")
            ],
        },
    ]
    monkeypatch.setattr(state.llm, "complete_json", AsyncMock(side_effect=replies))
    monkeypatch.setattr(state.verda_cloud, "get_instance_availability", AsyncMock(return_value=[]))
    compute = AsyncMock()
    monkeypatch.setattr(state.orchestrator, "_execute_live_run_pipeline", compute)
    await dispatch_one(state)
    await dispatch_one(state)
    compute.assert_awaited_once()
    run = await state.store.get_run(job)
    assert run.selected_option.option_id == "lean"
    assert (await client.get(f"/v1/jobs/{job}", headers=auth)).json()["status"] == run.status
    assert (await client.get("/api/v1/runs")).json() == []
    assert (await client.get("/api/v1/sessions")).json() == []
    for path in [f"/api/v1/runs/{job}/download", f"/api/v1/sessions/{job}"]:
        assert (await client.get(path)).status_code == 404
    assert (await client.get(f"/api/v1/runs/{job}/worker/dataset")).status_code == 401
    run.artifact_ready = True
    await state.store.save_run(run)
    package = tmp_path / "model.zip"
    package.write_bytes(b"fixture archive")
    monkeypatch.setattr(state.orchestrator.packager, "get_zip_path", lambda _: package)
    assert (
        await client.get(f"/v1/jobs/{job}/download", headers=auth)
    ).content == package.read_bytes()


async def test_failed_planning_restores_run(api, monkeypatch):
    client, state = api
    auth = headers(await grant(client))
    url = (await client.post("/v1/train", headers=auth, json=body)).json()["status_url"]
    monkeypatch.setattr(
        state.orchestrator.planner, "start_session", AsyncMock(side_effect=RuntimeError)
    )
    await dispatch_one(state)
    assert (await client.get(url, headers=auth)).json()["status"] == "failed"
    assert (await client.get("/v1/me", headers=auth)).json()["remaining_runs"] == 1


async def test_two_distinct_jobs_cannot_spend_the_same_purchase(api):
    client, _ = api
    auth = headers(await grant(client))
    replies = await asyncio.gather(
        *(
            client.post("/v1/train", headers={**auth, "Idempotency-Key": str(i)}, json=body)
            for i in range(2)
        )
    )
    assert sorted(response.status_code for response in replies) == [202, 402]


async def test_refund_arriving_before_top_up(api):
    client, _ = api
    auth = headers(await grant(client))
    await grant(client, "revoke_credit", op="reverse", order="returned")
    late = await grant(client, "top_up", op="late", order="returned")
    assert late.json()["status"] == "failed"
    assert (await client.get("/v1/me", headers=auth)).json()["remaining_runs"] == 1
