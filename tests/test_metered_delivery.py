from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest

from momentum.clients.hosting_catalog import training_product
from momentum.config import Settings
from momentum.main import create_app
from momentum.pipeline.planner_agent import _build_three_options, _fallback_task_spec
from momentum.schemas import (
    ChatCompletionRequest,
    CreateSessionRequest,
    FineTuneRun,
    PlanningSession,
    ProgressUpdate,
    SeedAudit,
    UsageProfile,
    VerdaDeployment,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("delivery", ["download", "hosted"])
async def test_delivery_checkout_and_usage(tmp_path, delivery):
    cfg = Settings(
        database_path=str(tmp_path / "store.db"),
        runs_dir=str(tmp_path / "runs"),
        creem_sandbox_api_key="test-key",
        creem_enable_splits=False,
    )
    creem = AsyncMock()
    creem.ensure_live_api_key.return_value = ("test-key", "test_sandbox")
    creem.catalog_product.return_value = "prod_1"
    creem.catalog_split.return_value = None
    creem.create_checkout.return_value = {
        "id": "ch_1",
        "checkout_url": "https://checkout.example.test/",
    }
    creem.get_checkout.return_value = {"id": "ch_1", "status": "completed", "subscription": "sub_1"}
    now = datetime.now(UTC)
    creem.get_subscription.return_value = {
        "id": "sub_1",
        "product": "prod_1",
        "customer": {"id": "cust_1"},
        "status": "trialing",
        "current_period_start_date": (now - timedelta(minutes=1)).isoformat(),
        "current_period_end_date": (now + timedelta(days=30)).isoformat(),
    }
    cloud = AsyncMock()
    cloud.forward_inference.return_value = {"choices": []}
    app = create_app(settings=cfg, creem_client=creem, verda_cloud_client=cloud)
    async with app.router.lifespan_context(app):
        store, orch = app.state.store, app.state.orchestrator
        usage = UsageProfile(requests_per_day=100)
        spec = _fallback_task_spec("Classify support tickets", usage)
        options = _build_three_options(
            task_spec=spec,
            usage=usage,
            seed_audit=SeedAudit(),
            settings=cfg,
            budget_usd=25,
            kimi_proposals=[
                dict(
                    option_id=tier,
                    recommended=tier == "lean",
                    model_id="Qwen/Qwen2.5-1.5B-Instruct",
                    serving_gpu="A100_40GB",
                    lora_r=16,
                    learning_rate=0.0002,
                    epochs=2,
                    use_spot_for_pilot=True,
                    estimated_gpu_hours=1,
                    pilot_runs=1,
                    estimated_duration_minutes=60,
                    expected_accuracy_range="80–90%",
                    tradeoffs="Lower cost",
                    data_strategy="Curated examples",
                    target_dataset_examples=96,
                    max_device_batch_size=8,
                )
                for tier in ("lean", "balanced", "max_accuracy")
            ],
        )
        session = PlanningSession(
            session_id="test",
            request=CreateSessionRequest(prompt="Classify support tickets"),
            task_spec=spec,
            seed_audit=SeedAudit(),
            options=options,
        )
        await store.save_session(session)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test.example"
        ) as client:
            response = await client.post(
                "/api/v1/sessions/test/checkout",
                json={"option_id": "lean", "delivery_mode": delivery},
            )
        if delivery == "hosted":
            assert response.status_code == 400
            assert "coming soon" in response.json()["detail"]
            creem.create_checkout.assert_not_awaited()
            # Exercise an existing subscriber through the original billing lifecycle.
            session.delivery_mode = "hosted"
            session.selected_option_id = "lean"
            session.checkout_status = "pending"
            session.checkout_id = session.subscription_checkout_id = "ch_1"
            session.checkout_product_id = session.subscription_product_id = "prod_1"
            session.creem_mode = session.subscription_creem_mode = "test_sandbox"
            await store.save_session(session)
        else:
            assert response.status_code == 200 and response.json()["delivery_mode"] == delivery
            definition = creem.catalog_product.await_args.args[0]
            assert definition == training_product("lean")
            assert definition["price"] == 500
            assert "usage_prices" not in definition
        session = await orch.verify_checkout_and_mark_paid("test")
        assert session.checkout_status == "completed"
        assert creem.create_checkout.await_count == (1 if delivery == "download" else 0)
        if delivery == "download":
            assert not await store.has_hosting_period("test")
            assert await store.pending_usage() == []
            return
        assert session.hosting_customer_id == "cust_1" and await store.has_hosting_period("test")
        assert await store.get_ledger_by_session("test") is None
        run = FineTuneRun(
            run_id="r",
            session_id="test",
            status="completed",
            worker_token="private",
            selected_option=options[0],
            task_spec=spec,
            sfs_output_dir="/mnt/one/test",
            progress=ProgressUpdate(
                stage="completed", status_text="Done", progress_pct=100, eta_seconds=0
            ),
        )
        await store.save_run(run)
        await store.save_run(run)
        dep = VerdaDeployment(
            deployment_id="d",
            run_id="r",
            deployment_name="test",
            status="healthy",
            model_name="test",
            base_model_id="test",
            sfs_weights_path="/mnt/test",
            gpu_type="L40S",
            gpu_hourly_usd=1,
            api_key="fixture",
            verda_container_url="https://example.test",
            customer_endpoint_url="https://example.test",
            chat_completions_url="https://example.test/chat",
        )
        req = ChatCompletionRequest(messages=[{"role": "user", "content": "Hello"}])
        await orch.infer_deployed_model(deployment=dep, req=req)
        cloud.forward_inference.side_effect = RuntimeError("unavailable")
        with pytest.raises(RuntimeError, match="unavailable"):
            await orch.infer_deployed_model(deployment=dep, req=req)
        events = [event for _, event in await store.pending_usage()]
        assert [e["name"] for e in events] == ["vf_training_completed", "api_call"]
        assert all(
            e["customer_id"] == "cust_1" and e["properties"]["subscription_id"] == "sub_1"
            for e in events
        )
