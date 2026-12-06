"""Health check and system status: active modes, provider readiness and catalogues."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends

from momentum.api.deps import get_app_settings, get_orchestrator, get_verda_cloud
from momentum.clients.verda_cloud import (
    SLM_CATALOG,
    VERDA_GPU_CATALOG,
    VerdaCloudClient,
    VerdaCloudError,
)
from momentum.config import Settings
from momentum.pipeline.orchestrator import VerdaForgeOrchestrator

router = APIRouter(tags=["health"])


@router.get("/health")
async def healthcheck() -> dict[str, str]:
    return {"status": "ok", "service": "MomenTUM", "provider_failure_policy": "fail_closed"}


@router.get("/api/v1/status")
async def system_status(
    settings: Settings = Depends(get_app_settings),
    verda_cloud: VerdaCloudClient = Depends(get_verda_cloud),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    fast_model, strong_model = settings.active_llm_models
    verda_balance_usd: float | None = None
    if verda_cloud.configured:
        try:
            bal = await verda_cloud.get_balance()
            if bal.get("amount") is not None:
                verda_balance_usd = round(float(bal["amount"]), 2)
        except VerdaCloudError:
            verda_balance_usd = None

    return {
        "app_name": settings.app_name,
        "branch": "main",
        "mode": {
            "llm": settings.active_llm_provider,
            "checkout": settings.checkout_provider,
            "compute": settings.compute_provider,
            "local_base_model": settings.local_base_model if settings.local_compute else None,
        },
        "keenable_mode": settings.keenable_mode,
        "active_llm_provider": settings.active_llm_provider,
        "active_llm_models": {"fast": fast_model, "strong": strong_model},
        "verda_cloud_configured": settings.verda_cloud_configured,
        "verda_balance_usd": verda_balance_usd,
        "verda_location_code": settings.verda_location_code,
        "verda_cuda_image": settings.verda_cuda_image,
        "verda_sfs_volume_id": settings.verda_sfs_volume_id,
        "verda_sfs_mount_path": settings.verda_sfs_mount_path,
        "verda_console_url": settings.verda_console_url,
        "warm_gpu_worker": orchestrator.get_warm_worker_info(),
        "creem_configured": bool(settings.creem_sandbox_api_key),
        "creem_mode": "local" if settings.local_checkout else "test_sandbox",
        "creem_split_accounts": {
            "verda": settings.creem_verda_recipient,
            "boat": settings.creem_boat_recipient,
            "us": settings.creem_us_account_label,
        },
        "platform_margin_pct": round(settings.platform_margin_pct * 100, 1),
        "gpu_catalog": [asdict(g) for g in VERDA_GPU_CATALOG.values()],
        "slm_catalog": [asdict(m) for m in SLM_CATALOG],
    }
