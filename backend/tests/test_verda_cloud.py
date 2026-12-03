"""Unit tests for VerdaCloudClient OAuth2, instances, and Serverless Container payloads."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.clients.verda_cloud import (
    VERDA_GPU_CATALOG,
    VerdaCloudClient,
    build_vllm_deployment_payload,
)
from app.config import Settings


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
                "status": "deploying",
            },
        )
    )

    client = VerdaCloudClient(settings)
    try:
        payload = build_vllm_deployment_payload(
            deployment_name="vf-saas-triage",
            model_path_or_id="Qwen/Qwen2.5-1.5B-Instruct",
            served_model_name="saas-triage",
            gpu=VERDA_GPU_CATALOG["RTX6000ADA"],
            min_replicas=0,
            max_replicas=2,
        )
        assert payload["compute"]["name"] == "General Compute"
        assert payload["scaling"]["min_replica_count"] == 0
        assert payload["containers"][0]["exposed_port"] == 8000
        assert payload["containers"][0]["healthcheck"]["path"] == "/health"

        created = await client.deploy_serverless_container(payload)
        assert created["endpoint_base_url"] == "https://containers.verda.com/vf-saas-triage"
        assert token_route.called
        assert deploy_route.called
    finally:
        await client.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_verda_cloud_training_instance_lifecycle() -> None:
    settings = Settings(
        verda_cloud_base_url="https://api.verda.com/v1",
        verda_client_id="cid_123",
        verda_client_secret="csec_456",
        verda_location_code="FIN-01",
        verda_sfs_volume_id="vol_sfs_99",
    )

    respx.post("https://api.verda.com/v1/oauth2/token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok_xyz", "expires_in": 3600})
    )
    respx.post("https://api.verda.com/v1/scripts").mock(
        return_value=httpx.Response(200, json={"id": "scr_001"})
    )
    inst_route = respx.post("https://api.verda.com/v1/instances").mock(
        return_value=httpx.Response(200, json={"id": "inst_777"})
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
            gpu=VERDA_GPU_CATALOG["L40S"],
            startup_script_id=sid,
            is_spot=True,
        )
        assert created["id"] == "inst_777"
        assert inst_route.called

        await client.delete_instance("inst_777")
        assert del_route.called
    finally:
        await client.aclose()
