"""Health, provider status, and Verda GPU/SLM catalog endpoints."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends

from app.api.deps import get_app_settings
from app.clients.verda_cloud import SLM_CATALOG, VERDA_GPU_CATALOG
from app.config import Settings

router = APIRouter(tags=["health"])


@router.get("/health")
async def healthcheck() -> dict[str, str]:
    return {"status": "ok", "service": "VerdaForge"}


@router.get("/api/v1/status")
async def system_status(settings: Settings = Depends(get_app_settings)) -> dict[str, Any]:
    fast_model, strong_model = settings.active_llm_models
    return {
        "app_name": settings.app_name,
        "env": settings.app_env,
        "keenable_mode": settings.keenable_mode,
        "active_llm_provider": settings.active_llm_provider,
        "active_llm_models": {"fast": fast_model, "strong": strong_model},
        "verda_cloud_configured": settings.verda_cloud_configured,
        "verda_execution_mode": settings.effective_execution_mode,
        "verda_location_code": settings.verda_location_code,
        "verda_console_url": settings.verda_console_url,
        "creem_enabled": settings.creem_enabled,
        "gpu_catalog": [asdict(g) for g in VERDA_GPU_CATALOG.values()],
        "slm_catalog": [asdict(m) for m in SLM_CATALOG],
    }
