"""Local mode: an OpenAI-compatible model, simulated checkout and a worker on this machine.

These tests need neither torch nor network access. ``test_local_training_e2e.py`` trains for real.
"""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest
import respx

from momentum.config import Settings
from momentum.main import create_app
from momentum.pipeline.planner_agent import _fallback_task_spec
from momentum.schemas import UsageProfile

from .intake_fixture import complete_proposals

SEED = "\n".join(
    json.dumps(
        {
            "user": f"Support ticket #{i}: invoice issue #{100 + i}",
            "assistant": json.dumps(
                {"category": ["billing", "security"][i % 2], "priority": "normal"}
            ),
        }
    )
    for i in range(55)
)


def _local_settings(tmp_path: Path, **overrides) -> Settings:
    return Settings(
        database_path=str(tmp_path / "local.db"),
        runs_dir=str(tmp_path / "runs"),
        local_job_root=str(tmp_path / "worker"),
        llm_provider="openai",
        openai_base_url="https://ollama.test/v1",
        checkout_provider="local",
        compute_provider="local",
        verda_poll_interval_seconds=0.05,
        **overrides,
    )


def openai_reply(body: dict, supervisor_action: str = "stop_early_success") -> dict:
    """What a well-behaved OpenAI-compatible model returns for the planner and the supervisor."""
    assert "reasoning_effort" not in body  # Verda-only parameter
    if "Training Supervisor" in body["messages"][0]["content"]:
        content = {"action": supervisor_action, "reasoning": "Fixture."}
    else:
        examples = [
            {"input_text": t, "output_text": json.dumps({"category": c, "priority": "normal"})}
            for t, c in [
                ("Charged twice.", "billing"),
                ("Crash on login.", "security"),
                ("Refund?", "billing"),
            ]
        ]
        content = {
            "sample_io_pairs": examples,
            "task_spec": _fallback_task_spec(
                "Classify support tickets", UsageProfile()
            ).model_dump(),
            "clarifying_questions": ["Are the categories right?"],
            "assistant_message": "Review the examples.",
            "io_confirmed": True,
            "option_proposals": complete_proposals("lean"),
        }
    return {"choices": [{"message": {"content": json.dumps(content)}}]}


def _mock_openai(supervisor_action: str = "stop_early_success") -> respx.Route:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=openai_reply(json.loads(request.content), supervisor_action)
        )

    return respx.post("https://ollama.test/v1/chat/completions").mock(side_effect=respond)


class _FakeProcess:
    pid = 4242
    returncode = None

    def terminate(self) -> None:
        self.returncode = -15

    def kill(self) -> None:
        self.returncode = -9

    async def wait(self) -> int:
        return self.returncode or 0


@pytest.mark.asyncio
@respx.mock
async def test_local_checkout_and_worker_complete_a_run(tmp_path: Path, monkeypatch) -> None:
    llm = _mock_openai()
    creem = respx.route(host="test-api.creem.io")
    verda = respx.route(host="api.verda.com")
    spawned: list[dict] = []

    async def fake_exec(*args, env, **kwargs):
        spawned.append({"args": args, "env": env})
        return _FakeProcess()

    monkeypatch.setattr("momentum.pipeline.orchestrator.asyncio.create_subprocess_exec", fake_exec)
    cfg = _local_settings(
        tmp_path, local_base_model="HuggingFaceTB/SmolLM2-135M-Instruct", local_max_steps=7
    )
    app = create_app(settings=cfg)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:8000"
        ) as client:
            status = (await client.get("/api/v1/status")).json()
            assert status["mode"] == {
                "llm": "openai",
                "checkout": "local",
                "compute": "local",
                "local_base_model": "HuggingFaceTB/SmolLM2-135M-Instruct",
            }
            assert status["creem_mode"] == "local"

            sess = (
                await client.post(
                    "/api/v1/sessions", json={"prompt": "Classify tickets.", "seed_data": SEED}
                )
            ).json()
            sid = sess["session_id"]
            sess = (await client.post(f"/api/v1/sessions/{sid}/confirm-io")).json()
            assert [o["option_id"] for o in sess["options"] if o["recommended"]] == ["lean"]

            assert (await client.post(f"/api/v1/sessions/{sid}/start")).status_code == 402
            chk = (
                await client.post(
                    f"/api/v1/sessions/{sid}/checkout",
                    json={"option_id": "lean", "delivery_mode": "download"},
                )
            ).json()
            assert chk["creem_mode"] == "local" and chk["checkout_status"] == "pending"
            assert chk["checkout_url"].endswith(f"?session_id={sid}&paid=1")
            paid = (await client.get(f"/api/v1/sessions/{sid}/checkout/status")).json()
            assert paid["checkout_status"] == "completed"

            run = (await client.post(f"/api/v1/sessions/{sid}/start")).json()
            run_id = run["run_id"]
            for _ in range(60):
                worker = app.state.orchestrator._warm_worker
                if worker and worker.pending_jobs:
                    break
                await asyncio.sleep(0.05)
            assert len(spawned) == 1
            env = spawned[0]["env"]
            assert spawned[0]["args"][1:] == ("-m", "momentum.pipeline.worker_daemon")
            assert env["MOMENTUM_CALLBACK_URL"] == "http://127.0.0.1:8000"
            assert env["MOMENTUM_BASE_MODEL"] == "HuggingFaceTB/SmolLM2-135M-Instruct"
            assert env["MOMENTUM_MAX_STEPS"] == "7"
            assert "MOMENTUM_SHUTDOWN_ON_EXIT" not in env

            # The daemon's first poll receives the job, exactly as on a Verda VM.
            poll = (
                await client.post(
                    f"/api/v1/workers/{worker.worker_id}/poll",
                    headers={"Authorization": f"Bearer {env['MOMENTUM_WORKER_SECRET']}"},
                    json={"status": "idle", "env_ready": True},
                )
            ).json()
            assert poll["command"] == "run_attempt"
            job = poll["job"]
            assert job["gpu_hourly_usd"] == 0.0
            assert "MODEL_ID = 'HuggingFaceTB/SmolLM2-135M-Instruct'" in job["train_script_code"]
            auth = {"Authorization": f"Bearer {job['worker_token']}"}

            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr(
                    "adapter/adapter_config.json",
                    json.dumps(
                        {
                            "peft_type": "LORA",
                            "base_model_name_or_path": "HuggingFaceTB/SmolLM2-135M-Instruct",
                        }
                    ),
                )
                zf.writestr("adapter/adapter_model.safetensors", b"weights")
            completion = {
                "step": 7,
                "total_steps": 7,
                "epoch": 1,
                "total_epochs": 1,
                "train_loss": 0.3,
                "eval_loss": 0.3,
                "eval_accuracy": 0.95,
                "elapsed_gpu_seconds": 30,
                "accrued_verda_usd": 0,
                "eta_seconds": 0,
                "status": "completed",
                "base_revision": "b" * 40,
            }
            done = await client.post(
                f"/api/v1/runs/{run_id}/worker/artifacts",
                headers=auth,
                files={"file": ("weights.zip", buf.getvalue(), "application/zip")},
                data={"completion": json.dumps(completion)},
            )
            assert done.status_code == 200
            for _ in range(60):
                final = (await client.get(f"/api/v1/runs/{run_id}")).json()
                if final["status"] in {"completed", "failed"}:
                    break
                await asyncio.sleep(0.05)
            assert final["status"] == "completed", final.get("error_message")
            assert final["attempts"][0]["model_id"] == "HuggingFaceTB/SmolLM2-135M-Instruct"

            archive = (await client.get(f"/api/v1/runs/{run_id}/download")).content
            with zipfile.ZipFile(io.BytesIO(archive)) as zf:
                card = next(
                    zf.read(n).decode() for n in zf.namelist() if n.endswith("MODEL_CARD.md")
                )
            assert "Base model: HuggingFaceTB/SmolLM2-135M-Instruct" in card
            assert "## How to use it" in card and "PeftModel.from_pretrained" in card

            assert (await client.delete("/api/v1/workers/warm")).json()["released"] is True

    assert llm.called and not creem.called and not verda.called


@pytest.mark.asyncio
@respx.mock
async def test_local_checkout_session_is_refused_by_a_hosted_server(tmp_path: Path) -> None:
    """A session paid through local checkout cannot unlock training on a Creem-configured server."""
    _mock_openai()
    local = create_app(settings=_local_settings(tmp_path))
    async with local.router.lifespan_context(local):
        transport = httpx.ASGITransport(app=local)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            sid = (
                await client.post(
                    "/api/v1/sessions",
                    json={"prompt": "Classify support tickets.", "seed_data": SEED},
                )
            ).json()["session_id"]
            await client.post(f"/api/v1/sessions/{sid}/confirm-io")
            await client.post(
                f"/api/v1/sessions/{sid}/checkout",
                json={"option_id": "lean", "delivery_mode": "download"},
            )

    hosted_cfg = _local_settings(tmp_path, creem_sandbox_api_key="key")
    hosted_cfg.checkout_provider = "creem"
    hosted = create_app(settings=hosted_cfg)
    async with hosted.router.lifespan_context(hosted):
        transport = httpx.ASGITransport(app=hosted)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get(f"/api/v1/sessions/{sid}/checkout/status")
            assert resp.status_code in {400, 402, 403}
            assert (await client.post(f"/api/v1/sessions/{sid}/start")).status_code == 402


def test_bootstrap_embeds_the_shared_worker_daemon() -> None:
    from momentum.pipeline.trainer import generate_persistent_worker_bootstrap_script

    daemon = (
        Path(__file__).parents[1] / "src" / "momentum" / "pipeline" / "worker_daemon.py"
    ).read_text(encoding="utf-8")
    script = generate_persistent_worker_bootstrap_script(
        worker_id="w1", worker_secret="s", callback_base_url="https://x"
    )
    assert daemon in script
    assert "export MOMENTUM_SHUTDOWN_ON_EXIT=1" in script
    assert script.rstrip().endswith(
        "exec /opt/momentum/venv/bin/python /opt/momentum/worker_daemon.py"
    )


@pytest.mark.asyncio
@respx.mock
async def test_supervisor_cannot_order_a_retrain_before_half_the_steps(
    tmp_path: Path, monkeypatch
) -> None:
    """The case seen on a laptop run: a retrain at the first evaluation threw the attempt away."""
    _mock_openai(supervisor_action="stop_early_retrain")

    async def fake_exec(*args, env, **kwargs):
        return _FakeProcess()

    monkeypatch.setattr("momentum.pipeline.orchestrator.asyncio.create_subprocess_exec", fake_exec)
    app = create_app(settings=_local_settings(tmp_path))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:8000"
        ) as client:
            sid = (
                await client.post(
                    "/api/v1/sessions",
                    json={"prompt": "Classify support tickets.", "seed_data": SEED},
                )
            ).json()["session_id"]
            await client.post(f"/api/v1/sessions/{sid}/confirm-io")
            await client.post(
                f"/api/v1/sessions/{sid}/checkout",
                json={"option_id": "lean", "delivery_mode": "download"},
            )
            await client.get(f"/api/v1/sessions/{sid}/checkout/status")
            run_id = (await client.post(f"/api/v1/sessions/{sid}/start")).json()["run_id"]
            worker = None
            for _ in range(60):
                worker = app.state.orchestrator._warm_worker
                if worker and worker.pending_jobs:
                    break
                await asyncio.sleep(0.05)
            job = (
                await client.post(
                    f"/api/v1/workers/{worker.worker_id}/poll",
                    headers={"Authorization": f"Bearer {worker.worker_secret}"},
                    json={"status": "idle", "env_ready": True},
                )
            ).json()["job"]
            auth = {"Authorization": f"Bearer {job['worker_token']}"}

            def point(step: int) -> dict:
                return {
                    "step": step,
                    "total_steps": 40,
                    "epoch": step / 3,
                    "total_epochs": 13,
                    "train_loss": 1.9,
                    "eval_loss": 1.7,
                    "eval_accuracy": 0.0,
                    "elapsed_gpu_seconds": 10.0 * step,
                    "accrued_verda_usd": 0.0,
                    "eta_seconds": 100,
                    "status": "training",
                }

            url = f"/api/v1/runs/{run_id}/worker/telemetry"
            early = (await client.post(url, headers=auth, json=point(10))).json()
            assert early["action"] == "continue"
            assert "not consulted" in early["reasoning"]
            half = (await client.post(url, headers=auth, json=point(20))).json()
            assert half["action"] == "stop_early_retrain"
