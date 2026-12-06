"""Unit tests for VerdaCloudClient OAuth2, verified FIN-01 GPU catalog, instances, and Serverless Containers."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, call

import httpx
import pytest
import respx

from momentum.clients.verda_cloud import (
    VERDA_GPU_CATALOG,
    VerdaCloudClient,
    VerdaCloudError,
    build_vllm_deployment_payload,
)
from momentum.config import Settings


@pytest.mark.asyncio
@respx.mock
async def test_verda_cloud_oauth_and_container_deploy() -> None:
    settings = Settings(
        verda_cloud_base_url="https://api.verda.com/v1",
        verda_client_id="cid_123",
        verda_client_secret="csec_456",
        verda_location_code="FIN-01",
    )

    token_route = respx.post("https://api.verda.com/v1/oauth2/token").mock(
        return_value=httpx.Response(
            200,
            json={"access_token": "tok_verda_abc", "expires_in": 3600},
        )
    )
    deploy_route = respx.post("https://api.verda.com/v1/container-deployments").mock(
        return_value=httpx.Response(
            200,
            json={
                "name": "vf-saas-triage",
                "endpoint_base_url": "https://containers.verda.com/vf-saas-triage",
                "status": "running",
            },
        )
    )

    client = VerdaCloudClient(settings)
    try:
        payload = build_vllm_deployment_payload(
            deployment_name="vf-saas-triage",
            model_path_or_id="/mnt/one/verdaforge/run_1/merged",
            served_model_name="saas-triage",
            gpu=VERDA_GPU_CATALOG["L40S"],
            min_replicas=0,
            max_replicas=2,
            sfs_volume_id="2dfd05ec-7976-4404-b579-12d96fcedd0c",
            sfs_mount_path="/mnt/one",
        )
        assert payload["compute"]["name"] == "L40S"
        assert payload["scaling"]["min_replica_count"] == 0
        assert payload["containers"][0]["exposed_port"] == 8000
        assert payload["containers"][0]["healthcheck"]["path"] == "/health"
        assert payload["containers"][0]["volume_mounts"][0]["mount_path"] == "/mnt/one"

        created = await client.deploy_serverless_container(payload)
        assert created["endpoint_base_url"] == "https://containers.verda.com/vf-saas-triage"
        assert token_route.called
        assert deploy_route.called
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("statuses", "expected_delays"),
    [([503, 503, 200], [5, 15]), ([503] * 4, [5, 15, 30]), ([400], [])],
)
@respx.mock
async def test_training_instance_capacity_retry(statuses, expected_delays, monkeypatch) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr("momentum.clients.verda_cloud.asyncio.sleep", sleep)
    settings = Settings(
        verda_cloud_base_url="https://api.verda.com/v1",
        verda_client_id="cid",
        verda_client_secret="secret",
        verda_ssh_key_id="7e3e9ba9-7fd0-475f-b9a2-adb0d6c5d204",
    )
    respx.post("https://api.verda.com/v1/oauth2/token").respond(200, json={"access_token": "token"})
    route = respx.post("https://api.verda.com/v1/instances").mock(
        side_effect=[
            httpx.Response(
                status,
                json=(
                    {"id": "instance"}
                    if status == 200
                    else {"message": "Not enough resources to deploy"}
                ),
            )
            for status in statuses
        ]
    )
    client = VerdaCloudClient(settings)
    try:

        async def create():
            return await client.create_training_instance(
                hostname="worker",
                description="test",
                gpu=VERDA_GPU_CATALOG["V100"],
                image="24.04.cuda12.9-v100.docker",
            )

        if statuses[-1] == 200:
            assert (await create())["id"] == "instance"
        else:
            with pytest.raises(VerdaCloudError) as error:
                await create()
            assert error.value.status_code == statuses[-1]
        assert route.call_count == len(statuses)
        assert sleep.await_args_list == [call(delay) for delay in expected_delays]
        assert len({request.request.content for request in route.calls}) == 1
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("gpu_code", "supported_images", "expected_image"),
    [
        ("A100_40GB", ["24.04.cuda12.9.docker", "26.04.cuda13.4.docker"], "24.04.cuda12.9.docker"),
        ("V100", ["24.04.base", "24.04.cuda12.9-v100.docker"], "24.04.cuda12.9-v100.docker"),
    ],
)
@respx.mock
async def test_verda_cloud_training_instance_lifecycle(
    gpu_code: str, supported_images: list[str], expected_image: str
) -> None:
    """The configured VERDA_CUDA_IMAGE is used when Verda lists it for the instance type."""
    gpu = VERDA_GPU_CATALOG[gpu_code]
    settings = Settings(
        verda_cloud_base_url="https://api.verda.com/v1",
        verda_client_id="cid_123",
        verda_client_secret="csec_456",
        verda_location_code="FIN-01",
        verda_cuda_image=expected_image,
        verda_sfs_volume_id="2dfd05ec-7976-4404-b579-12d96fcedd0c",
        verda_ssh_key_id="7e3e9ba9-7fd0-475f-b9a2-adb0d6c5d204",
    )

    respx.post("https://api.verda.com/v1/oauth2/token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok_xyz", "expires_in": 3600})
    )
    respx.post("https://api.verda.com/v1/scripts").mock(
        return_value=httpx.Response(200, json={"id": "scr_001"})
    )
    respx.get("https://api.verda.com/v1/instance-types").mock(
        return_value=httpx.Response(
            200, json=[{"instance_type": gpu.instance_type, "supported_os": supported_images}]
        )
    )
    inst_route = respx.post("https://api.verda.com/v1/instances").mock(
        return_value=httpx.Response(200, json={"id": "inst_777"})
    )
    get_route = respx.get("https://api.verda.com/v1/instances/inst_777").mock(
        return_value=httpx.Response(200, json={"id": "inst_777", "status": "running"})
    )
    del_route = respx.put("https://api.verda.com/v1/instances").mock(
        return_value=httpx.Response(200, json={"status": "deleted"})
    )

    client = VerdaCloudClient(settings)
    try:
        sid = await client.create_startup_script(name="vf-train", script="#!/bin/bash\necho hi")
        assert sid == "scr_001"

        created = await client.create_training_instance(
            hostname="vf-run-1",
            description="Pilot run",
            gpu=gpu,
            startup_script_id=sid,
            is_spot=True,
        )
        assert created["id"] == "inst_777"
        assert inst_route.called
        assert json.loads(inst_route.calls.last.request.content)["image"] == expected_image

        vm = await client.get_instance("inst_777")
        assert vm["status"] == "running"
        assert get_route.called

        await client.delete_instance("inst_777")
        assert del_route.called
    finally:
        await client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_incompatible_cuda_image_fails_closed() -> None:
    """Verda never receives an image that it does not list for the instance type."""
    from momentum.clients.verda_cloud import VerdaCloudError

    gpu = VERDA_GPU_CATALOG["V100"]
    respx.post("https://api.verda.com/v1/oauth2/token").respond(
        200, json={"access_token": "t", "expires_in": 3600}
    )
    respx.get("https://api.verda.com/v1/instance-types").respond(
        200,
        json=[{"instance_type": gpu.instance_type, "supported_os": ["24.04.cuda12.9-v100.docker"]}],
    )
    create = respx.post("https://api.verda.com/v1/instances").respond(200, json={"id": "never"})
    client = VerdaCloudClient(
        Settings(
            verda_client_id="c",
            verda_client_secret="s",
            verda_cuda_image="24.04.cuda12.9.docker",
            verda_ssh_key_id="7e3e9ba9-7fd0-475f-b9a2-adb0d6c5d204",
        )
    )
    try:
        with pytest.raises(VerdaCloudError, match="incompatible"):
            await client.create_training_instance(
                hostname="h", description="d", gpu=gpu, startup_script_id="s", is_spot=False
            )
    finally:
        await client.aclose()
    assert not create.called


@pytest.mark.asyncio
async def test_readiness_requires_named_adapter_and_chat_response():
    from momentum.clients.verda_cloud import VerdaCloudError

    advertised = ["base"]

    def reply(request):
        assert request.headers["Authorization"] == "Bearer fixture"
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": name} for name in advertised]})
        assert json.loads(request.content)["model"] == "refund-adapter"
        return httpx.Response(
            200, json={"model": "refund-adapter", "choices": [{"message": {"content": "OK"}}]}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
        cloud = VerdaCloudClient(Settings(verda_inference_api_key="fixture"), http_client=http)
        with pytest.raises(VerdaCloudError, match="did not list"):
            await cloud.verify_hosted_adapter("https://container.example", "refund-adapter")
        advertised.append("refund-adapter")
        assert await cloud.verify_hosted_adapter("https://container.example", "refund-adapter")
