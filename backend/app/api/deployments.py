"""Verda Serverless Container deployment & OpenAI-compatible fine-tuned SLM endpoint routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from app.api.deps import get_orchestrator, get_store, get_verda_cloud
from app.clients.verda_cloud import VerdaCloudClient, VerdaCloudError
from app.pipeline.orchestrator import SLMForgeOrchestrator
from app.schemas import ChatCompletionRequest, DeployRequest, VerdaDeployment
from app.storage import RunStore

router = APIRouter(tags=["deployments"])


@router.post("/api/v1/runs/{run_id}/deploy", response_model=VerdaDeployment)
async def deploy_run_on_verda(
    run_id: str,
    payload: DeployRequest,
    request: Request,
    orchestrator: SLMForgeOrchestrator = Depends(get_orchestrator),
) -> VerdaDeployment:
    """One-click deploy the fine-tuned SLM to Verda Serverless Containers -> returns Endpoint + API Key."""
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    public_origin = f"{proto}://{host}".rstrip("/")

    try:
        return await orchestrator.deploy_on_verda(
            run_id=run_id,
            deploy_req=payload,
            public_origin=public_origin,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/v1/deployments", response_model=list[VerdaDeployment])
async def list_deployments(
    store: RunStore = Depends(get_store),
) -> list[VerdaDeployment]:
    return await store.list_deployments(limit=30)


@router.get("/api/v1/deployments/{deployment_id}", response_model=VerdaDeployment)
async def get_deployment(
    deployment_id: str,
    store: RunStore = Depends(get_store),
) -> VerdaDeployment:
    dep = await store.get_deployment(deployment_id)
    if dep is None:
        raise HTTPException(status_code=404, detail=f"Deployment {deployment_id!r} not found.")
    return dep


@router.delete("/api/v1/deployments/{deployment_id}")
async def delete_deployment(
    deployment_id: str,
    store: RunStore = Depends(get_store),
    verda_cloud: VerdaCloudClient = Depends(get_verda_cloud),
) -> dict[str, Any]:
    dep = await store.get_deployment(deployment_id)
    if dep is None:
        raise HTTPException(status_code=404, detail=f"Deployment {deployment_id!r} not found.")
    if dep.execution_mode == "live" and verda_cloud.configured:
        try:
            await verda_cloud.delete_container_deployment(dep.deployment_name)
        except VerdaCloudError:
            pass
    await store.delete_deployment(deployment_id)
    return {"deleted": True, "deployment_id": deployment_id}


@router.post("/api/v1/deployments/{deployment_id}/v1/chat/completions")
async def deployed_chat_completions(
    deployment_id: str,
    payload: ChatCompletionRequest,
    authorization: str | None = Header(default=None),
    store: RunStore = Depends(get_store),
    orchestrator: SLMForgeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """OpenAI-compatible /v1/chat/completions endpoint secured with the deployment's Bearer API key."""
    dep = await store.get_deployment(deployment_id)
    if dep is None:
        raise HTTPException(status_code=404, detail=f"Deployment {deployment_id!r} not found.")

    expected_token = dep.api_key
    provided = ""
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if provided != expected_token:
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing Bearer API key for this Verda deployment endpoint.",
        )

    return await orchestrator.infer_deployed_model(deployment=dep, req=payload)
