"""End-to-end FastAPI tests for VerdaForge autonomous fine-tuning, SSE streaming, weights ZIP, and Verda deployment."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest
import respx

from app.config import Settings
from app.main import create_app


@pytest.mark.asyncio
@respx.mock
async def test_full_fine_tune_sse_download_and_verda_deploy(tmp_path: Path) -> None:
    # Mock external Keenable keyless search/fetch and HuggingFace dataset lookup
    respx.post("https://api.keenable.ai/v1/search/public").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "SaaS Support Triage Taxonomy Guide",
                        "url": "https://example.com/saas-triage-guide",
                        "snippet": "Enterprise SaaS support teams route tickets into billing, security, technical_bug, and feature_request with strict SLA tiers.",
                    }
                ]
            },
        )
    )
    respx.post("https://api.keenable.ai/v1/fetch/public").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://example.com/saas-triage-guide",
                        "title": "SaaS Support Triage Taxonomy Guide",
                        "content": (
                            "Billing incidents include duplicate invoices, failed credit card charges, and prorated upgrades. "
                            "Security incidents include unauthorized API tokens, SSO rotation lockouts, and audit log anomalies."
                        ),
                        "total_chars": 210,
                    }
                ]
            },
        )
    )
    respx.get("https://huggingface.co/api/datasets").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": "bitext/Bitext-customer-support-llm-chatbot-training-dataset",
                    "downloads": 54000,
                    "likes": 210,
                    "tags": ["customer-support", "english"],
                }
            ],
        )
    )

    cfg = Settings(
        database_path=str(tmp_path / "verdaforge.db"),
        runs_dir=str(tmp_path / "runs"),
        llm_provider="heuristic",
        sandbox_step_delay_seconds=0.0,
    )
    app = create_app(settings=cfg)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Status & Plan preview
            status_resp = await client.get("/api/v1/status")
            assert status_resp.status_code == 200
            status_data = status_resp.json()
            assert status_data["app_name"] == "VerdaForge"
            assert len(status_data["gpu_catalog"]) >= 4
            assert len(status_data["slm_catalog"]) >= 6

            plan_resp = await client.post(
                "/api/v1/runs/plan",
                json={
                    "prompt": "Fine-tune a fast JSON classifier for B2B SaaS support tickets.",
                    "budget_usd": 25.0,
                    "has_seed_data": True,
                },
            )
            assert plan_resp.status_code == 200
            assert plan_resp.json()["budget_plan"]["total_budget_usd"] == 25.0

            # 2. Full autonomous SSE stream with user seed data + budget cap
            seed_jsonl = "\n".join(
                [
                    json.dumps({"user": "Duplicate invoice on Pro plan", "assistant": '{"category":"billing"}'}),
                    json.dumps({"user": "Leaked API token in audit log", "assistant": '{"category":"security"}'}),
                ]
            )
            sse_resp = await client.post(
                "/api/v1/runs/stream",
                json={
                    "prompt": "Fine-tune a fast SLM that classifies SaaS support tickets into strict JSON with billing, technical_bug, security, or feature_request.",
                    "budget_usd": 18.0,
                    "seed_data": seed_jsonl,
                    "size_preference": "small",
                },
            )
            assert sse_resp.status_code == 200
            body = sse_resp.text
            assert "event: plan_ready" in body
            assert "event: data_ready" in body
            assert "event: trial_completed" in body
            assert "event: final_run_completed" in body
            assert "event: run_complete" in body

            # Extract run_complete JSON payload
            run_complete_payload = None
            for block in body.split("\n\n"):
                if "event: run_complete" in block:
                    for line in block.splitlines():
                        if line.startswith("data:"):
                            run_complete_payload = json.loads(line[5:].strip())
            assert run_complete_payload is not None
            run_id = run_complete_payload["run_id"]

            # Verify hard budget cap respected & seed data preserved + enriched + patched
            assert run_complete_payload["budget"]["spent_usd"] <= 18.0
            assert run_complete_payload["dataset"]["user_seed_count"] == 2
            assert run_complete_payload["dataset"]["keenable_count"] >= 16
            assert run_complete_payload["dataset"]["patch_count"] >= 6
            assert run_complete_payload["final_trial"]["evaluation"]["accuracy"] > run_complete_payload["final_trial"]["evaluation"]["baseline_accuracy"]

            # 3. Download weights ZIP & inspect adapter_model.safetensors + train_slm.py
            dl_resp = await client.get(f"/api/v1/runs/{run_id}/download")
            assert dl_resp.status_code == 200
            assert dl_resp.headers["content-type"] == "application/zip"
            with zipfile.ZipFile(io.BytesIO(dl_resp.content)) as zf:
                names = zf.namelist()
                assert any(n.endswith("adapter_model.safetensors") for n in names)
                assert any(n.endswith("adapter_config.json") for n in names)
                assert any(n.endswith("train_slm.py") for n in names)
                assert any(n.endswith("dataset/train.jsonl") for n in names)

            # 4. One-click Deploy on Verda -> get Endpoint URL + API Key
            dep_resp = await client.post(
                f"/api/v1/runs/{run_id}/deploy",
                json={"min_replicas": 0, "max_replicas": 2, "is_spot": False},
            )
            assert dep_resp.status_code == 200
            dep = dep_resp.json()
            assert dep["api_key"].startswith("vrd_slm_")
            assert dep["chat_completions_url"].endswith("/v1/chat/completions")
            assert dep["verda_console_url"] == "https://console.verda.com/containers"

            # 5. Call deployed endpoint: rejected without key (401), succeeds with issued key (200)
            dep_id = dep["deployment_id"]
            unauth = await client.post(
                f"/api/v1/deployments/{dep_id}/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "Unauthorized token alert"}]},
            )
            assert unauth.status_code == 401

            auth_ok = await client.post(
                f"/api/v1/deployments/{dep_id}/v1/chat/completions",
                headers={"Authorization": f"Bearer {dep['api_key']}"},
                json={"messages": [{"role": "user", "content": "Unauthorized API token appeared in security logs"}]},
            )
            assert auth_ok.status_code == 200
            completion = auth_ok.json()
            assert completion["object"] == "chat.completion"
            content = completion["choices"][0]["message"]["content"]
            parsed_out = json.loads(content)
            assert parsed_out["category"] == "security"

            # 6. Persisted runs history lists this run as deployed
            list_resp = await client.get("/api/v1/runs")
            assert list_resp.status_code == 200
            items = list_resp.json()
            assert len(items) == 1
            assert items[0]["run_id"] == run_id
            assert items[0]["deployed"] is True
