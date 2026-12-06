"""Managed hosting of a trained adapter on Verda serverless containers, behind a bearer-key gateway."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from momentum.api.deps import get_orchestrator, get_store, get_verda_cloud
from momentum.clients.creem import CreemError
from momentum.clients.verda_cloud import VerdaCloudClient, VerdaCloudError
from momentum.pipeline.orchestrator import VerdaForgeOrchestrator
from momentum.schemas import ChatCompletionRequest, DeployRequest, VerdaDeployment
from momentum.storage import HostingAccessError, RunStore

router = APIRouter(tags=["deployments"])


@router.post("/api/v1/runs/{run_id}/deploy", response_model=VerdaDeployment)
async def deploy_run_on_verda(
    run_id: str,
    payload: DeployRequest,
    request: Request,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> VerdaDeployment:
    """Managed one-click LIVE deploy to Verda Serverless Containers (vLLM + SFS weights) -> Endpoint + API Key."""
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = (
        request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    )
    public_origin = f"{proto}://{host}".rstrip("/")

    try:
        return await orchestrator.deploy_on_verda(
            run_id=run_id,
            deploy_req=payload,
            public_origin=public_origin,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=428, detail=str(exc)) from exc
    except (CreemError, VerdaCloudError) as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.get("/api/v1/deployments", response_model=list[VerdaDeployment])
async def list_deployments(
    store: RunStore = Depends(get_store),
) -> list[VerdaDeployment]:
    return await store.list_deployments(limit=30)


@router.get("/api/v1/deployments/{deployment_id}", response_model=VerdaDeployment)
async def get_deployment(
    deployment_id: str,
    store: RunStore = Depends(get_store),
    verda_cloud: VerdaCloudClient = Depends(get_verda_cloud),
) -> VerdaDeployment:
    dep = await store.get_deployment(deployment_id)
    if dep is None:
        raise HTTPException(status_code=404, detail=f"Deployment {deployment_id!r} not found.")
    if verda_cloud.configured and dep.status == "deploying":
        try:
            if not dep.verda_container_url:
                remote = await verda_cloud.get_container_deployment(dep.deployment_name)
                dep.verda_container_url = (
                    remote.get("endpoint_base_url") or remote.get("endpoint_url") or ""
                ).rstrip("/")
            if dep.verda_container_url and await verda_cloud.verify_hosted_adapter(
                dep.verda_container_url, dep.model_name
            ):
                dep.status = "healthy"
                dep.error = None
                await store.save_deployment(dep)
                run = await store.get_run(dep.run_id)
                if run:
                    run.deployment = dep
                    await store.save_run(run)
        except VerdaCloudError as exc:
            if exc.status_code not in {408, 429, 502, 503, 504}:
                dep.error = str(exc)
            await store.save_deployment(dep)
    rates = (await store.hosting_usage(deployment_id))["verified_rates_usd_per_minute"]
    dep.verified_rate_usd = rates[0] if len(rates) == 1 else None
    return dep


@router.get("/api/v1/deployments/{deployment_id}/usage")
async def get_hosting_usage(deployment_id: str, store: RunStore = Depends(get_store)) -> dict:
    if not await store.get_deployment(deployment_id):
        raise HTTPException(404, "Deployment not found.")
    return await store.hosting_usage(deployment_id)


@router.delete("/api/v1/deployments/{deployment_id}")
async def delete_deployment(
    deployment_id: str,
    store: RunStore = Depends(get_store),
    verda_cloud: VerdaCloudClient = Depends(get_verda_cloud),
) -> dict[str, Any]:
    dep = await store.get_deployment(deployment_id)
    if dep is None:
        raise HTTPException(status_code=404, detail=f"Deployment {deployment_id!r} not found.")
    if not verda_cloud.configured:
        raise HTTPException(
            status_code=503, detail="Provider credentials required to delete deployment."
        )
    try:
        await verda_cloud.delete_container_deployment(dep.deployment_name)
    except VerdaCloudError as exc:
        if exc.status_code != 404:
            raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
    await store.delete_deployment(deployment_id)
    return {"deleted": True, "deployment_id": deployment_id}


@router.post("/api/v1/deployments/{deployment_id}/v1/chat/completions")
async def deployed_chat_completions(
    deployment_id: str,
    payload: ChatCompletionRequest,
    authorization: str | None = Header(default=None),
    store: RunStore = Depends(get_store),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """OpenAI-compatible managed gateway: validates scoped customer API key and forwards to LIVE Verda vLLM container."""
    dep = await store.get_deployment(deployment_id)
    if dep is None:
        raise HTTPException(status_code=404, detail=f"Deployment {deployment_id!r} not found.")

    provided = ""
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if provided != dep.api_key:
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing Bearer API key for this Verda deployment endpoint.",
        )

    try:
        return await orchestrator.infer_deployed_model(deployment=dep, req=payload)
    except HostingAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except VerdaCloudError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
