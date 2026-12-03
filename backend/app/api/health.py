"""Health, live Verda balance/GPU catalog, Kimi, CREEM, and Keenable readiness endpoints."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends

from app.api.deps import get_app_settings, get_verda_cloud
from app.clients.verda_cloud import (
    SLM_CATALOG,
    VERDA_GPU_CATALOG,
    VerdaCloudClient,
    VerdaCloudError,
)
from app.config import Settings

router = APIRouter(tags=["health"])


@router.get("/health")
async def healthcheck() -> dict[str, str]:
    return {"status": "ok", "service": "VerdaForge"}


@router.get("/api/v1/status")
async def system_status(
    settings: Settings = Depends(get_app_settings),
    verda_cloud: VerdaCloudClient = Depends(get_verda_cloud),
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
        "branch": "Neon-attempt",
        "keenable_mode": settings.keenable_mode,
        "active_llm_provider": settings.active_llm_provider,
        "active_llm_models": {"fast": fast_model, "strong": strong_model},
        "verda_cloud_configured": settings.verda_cloud_configured,
        "verda_balance_usd": verda_balance_usd,
        "verda_location_code": settings.verda_location_code,
        "verda_sfs_volume_id": settings.verda_sfs_volume_id,
        "verda_sfs_mount_path": settings.verda_sfs_mount_path,
        "verda_console_url": settings.verda_console_url,
        "creem_configured": bool(settings.creem_api_key),
        "creem_mode": "test" if settings.creem_test_mode else "live_production",
        "platform_margin_pct": round(settings.platform_margin_pct * 100, 1),
        "gpu_catalog": [asdict(g) for g in VERDA_GPU_CATALOG.values()],
        "slm_catalog": [asdict(m) for m in SLM_CATALOG],
    }
