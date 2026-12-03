"""Fine-tuning run orchestration (SSE + sync), budget preview, history, and weights download endpoints."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse

from app.api.deps import get_orchestrator, get_store
from app.pipeline.orchestrator import SLMForgeOrchestrator
from app.schemas import CreateRunRequest, FineTuneRun, PlanPreviewRequest, RunListItem
from app.storage import RunStore

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/runs", tags=["runs"])


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/plan")
async def preview_budget_plan(
    payload: PlanPreviewRequest,
    orchestrator: SLMForgeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """Instantly compute the Exploration vs. Exploitation budget plan before launching."""
    return await orchestrator.preview_plan(
        prompt=payload.prompt,
        budget_usd=payload.budget_usd,
        size_preference=payload.size_preference,
        has_seed_data=payload.has_seed_data,
    )


@router.post("/stream")
async def stream_fine_tune_run(
    payload: CreateRunRequest,
    orchestrator: SLMForgeOrchestrator = Depends(get_orchestrator),
) -> StreamingResponse:
    """Launch an autonomous SLM fine-tuning run on Verda with live Server-Sent Events."""

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            async for event_name, event_data in orchestrator.stream_run(payload):
                yield _format_sse(event_name, event_data)
        except Exception as exc:
            logger.exception("Unhandled error in SSE fine-tuning stream")
            yield _format_sse("error", {"code": "pipeline_error", "message": str(exc)})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("", response_model=FineTuneRun)
async def create_fine_tune_run(
    payload: CreateRunRequest,
    orchestrator: SLMForgeOrchestrator = Depends(get_orchestrator),
) -> FineTuneRun:
    """Run the full autonomous fine-tuning pipeline synchronously and return the final FineTuneRun."""
    return await orchestrator.execute_run(payload)


@router.get("", response_model=list[RunListItem])
async def list_runs(
    limit: int = Query(default=25, ge=1, le=100),
    store: RunStore = Depends(get_store),
) -> list[RunListItem]:
    return await store.list_runs(limit=limit)


@router.get("/{run_id}", response_model=FineTuneRun)
async def get_run(
    run_id: str,
    store: RunStore = Depends(get_store),
) -> FineTuneRun:
    run = await store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id!r} not found.")
    return run


@router.delete("/{run_id}")
async def delete_run(
    run_id: str,
    store: RunStore = Depends(get_store),
) -> dict[str, Any]:
    deleted = await store.delete_run(run_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Run {run_id!r} not found.")
    return {"deleted": True, "run_id": run_id}


@router.get("/{run_id}/download")
async def download_model_weights(
    run_id: str,
    store: RunStore = Depends(get_store),
    orchestrator: SLMForgeOrchestrator = Depends(get_orchestrator),
) -> FileResponse:
    """Download the fine-tuned LoRA weights, adapter_config, training recipe, and dataset ZIP."""
    run = await store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id!r} not found.")
    zip_path = orchestrator.packager.get_zip_path(run)
    if zip_path is None:
        raise HTTPException(status_code=404, detail="Weights bundle not found for this run.")
    return FileResponse(
        path=zip_path,
        media_type="application/zip",
        filename=f"{run.task_spec.slug}-weights.zip",
    )


@router.get("/{run_id}/dataset")
async def download_curated_dataset(
    run_id: str,
    store: RunStore = Depends(get_store),
    orchestrator: SLMForgeOrchestrator = Depends(get_orchestrator),
) -> FileResponse:
    """Download the curated, enriched, and hard-example patched train.jsonl dataset."""
    run = await store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id!r} not found.")
    path = orchestrator.packager.get_train_jsonl_path(run_id)
    if path is None:
        raise HTTPException(status_code=404, detail="Dataset file not found for this run.")
    return FileResponse(
        path=path,
        media_type="application/x-ndjson",
        filename=f"{run.task_spec.slug}-train.jsonl",
    )
