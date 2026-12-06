"""Training runs: start, progress and SSE stream, worker callbacks and downloads."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from momentum.api.deps import get_orchestrator, get_store
from momentum.pipeline.mac_export import export_state
from momentum.pipeline.orchestrator import VerdaForgeOrchestrator
from momentum.schemas import (
    EarlyStopDirective,
    FineTuneRun,
    LiveTelemetryPayload,
    MacExport,
    RunListItem,
)
from momentum.storage import RunStore

logger = logging.getLogger(__name__)
router = APIRouter(tags=["runs"])


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _extract_bearer(authorization: str | None) -> str:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return ""


def _public_origin(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = (
        request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    )
    return f"{proto}://{host}".rstrip("/")


@router.post(
    "/api/v1/sessions/{session_id}/start",
    response_model=FineTuneRun,
    response_model_exclude={"worker_token"},
)
async def start_paid_training_run(
    session_id: str,
    request: Request,
    retry_failed_run: str | None = None,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> FineTuneRun:
    """Kick off strict real-data curation + live Verda GPU training after CREEM payment is confirmed."""
    try:
        return await orchestrator.start_paid_run(
            session_id=session_id,
            public_origin=_public_origin(request),
            retry_failed_run=retry_failed_run,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=402, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=428, detail=str(exc)) from exc


@router.get("/api/v1/runs/{run_id}/stream")
async def stream_run_progress(
    run_id: str,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> StreamingResponse:
    """Live SSE stream of Data Curation & Verda GPU progress bars, ETAs, telemetry, and Kimi early-stop decisions."""

    async def event_gen() -> AsyncGenerator[str, None]:
        try:
            async for event_name, payload in orchestrator.stream_run_events(run_id):
                yield _format_sse(event_name, payload)
        except Exception as exc:
            logger.exception("SSE stream error on run %s", run_id)
            yield _format_sse("error", {"code": "stream_error", "message": str(exc)})

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/api/v1/runs", response_model=list[RunListItem])
async def list_runs(
    limit: int = Query(default=25, ge=1, le=100),
    store: RunStore = Depends(get_store),
) -> list[RunListItem]:
    return await store.list_runs(limit=limit)


@router.get(
    "/api/v1/runs/{run_id}", response_model=FineTuneRun, response_model_exclude={"worker_token"}
)
async def get_run(
    run_id: str,
    request: Request,
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
    store: RunStore = Depends(get_store),
) -> FineTuneRun:
    run = await store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id!r} not found.")
    run.mac_export, _ = await run_in_threadpool(
        export_state, run, orchestrator.packager, request.app.state.settings.mac_release_policy
    )
    return run


@router.post("/api/v1/runs/{run_id}/mac-export", response_model=MacExport)
@router.get("/api/v1/runs/{run_id}/mac-export", response_model=MacExport)
async def mac_export_status(
    run_id: str,
    request: Request,
    store: RunStore = Depends(get_store),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> MacExport:
    run = await store.get_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    state, _ = await run_in_threadpool(
        export_state,
        run,
        orchestrator.packager,
        request.app.state.settings.mac_release_policy,
        submit=request.method == "POST",
    )
    return state


@router.get("/api/v1/runs/{run_id}/mac-export/download")
async def download_mac_export(
    run_id: str,
    request: Request,
    store: RunStore = Depends(get_store),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> FileResponse:
    run = await store.get_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    state, path = await run_in_threadpool(
        export_state, run, orchestrator.packager, request.app.state.settings.mac_release_policy
    )
    if state.state != "ready" or path is None:
        raise HTTPException(409, state.failure_reason or state.state)
    return FileResponse(
        path, filename=f"{run.task_spec.slug}.dmg", media_type="application/x-apple-diskimage"
    )


@router.delete("/api/v1/runs/{run_id}")
async def delete_run(
    run_id: str,
    store: RunStore = Depends(get_store),
) -> dict[str, Any]:
    deleted = await store.delete_run(run_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Run {run_id!r} not found.")
    return {"deleted": True, "run_id": run_id}


# ------------------------------------------------------------------
# Authenticated Callbacks Called by the Running Verda GPU Worker VM
# ------------------------------------------------------------------


@router.get("/api/v1/runs/{run_id}/worker/dataset")
async def worker_download_dataset(
    run_id: str,
    split: str = Query(default="train"),
    authorization: str | None = Header(default=None),
    store: RunStore = Depends(get_store),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> FileResponse:
    run = await store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    if _extract_bearer(authorization) != run.worker_token:
        raise HTTPException(status_code=401, detail="Invalid worker token.")
    path = orchestrator.packager.get_dataset_path(run_id, split=split)
    if path is None:
        raise HTTPException(status_code=404, detail=f"Dataset split {split!r} not ready.")
    return FileResponse(path=path, media_type="application/x-ndjson", filename=f"{split}.jsonl")


@router.post("/api/v1/runs/{run_id}/worker/telemetry", response_model=EarlyStopDirective)
async def worker_post_telemetry(
    run_id: str,
    payload: LiveTelemetryPayload,
    authorization: str | None = Header(default=None),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> EarlyStopDirective:
    """Receive live loss/accuracy telemetry from the Verda GPU and return Kimi's early-stop directive."""
    try:
        return await orchestrator.process_worker_telemetry(
            run_id=run_id,
            worker_token=_extract_bearer(authorization),
            telemetry=payload,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.post("/api/v1/runs/{run_id}/worker/artifacts")
async def worker_upload_artifacts(
    run_id: str,
    file: UploadFile = File(...),
    completion: str | None = Form(None),
    store: RunStore = Depends(get_store),
    authorization: str | None = Header(default=None),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """Receive the real LoRA adapter weights ZIP uploaded from the Verda GPU VM."""
    stored = await store.get_run(run_id)
    if stored is None:
        raise HTTPException(404, "Run not found.")
    if _extract_bearer(authorization) != stored.worker_token:
        raise HTTPException(401, "Invalid worker token.")
    try:
        return await orchestrator.process_worker_artifact_upload(
            run_id=run_id,
            worker_token=_extract_bearer(authorization),
            raw_zip_bytes=file.file,
            completion=LiveTelemetryPayload.model_validate_json(completion) if completion else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


# ------------------------------------------------------------------
# User Downloads (Model Weights ZIP & Curated Dataset)
# ------------------------------------------------------------------


@router.get("/api/v1/runs/{run_id}/download")
async def download_model_weights(
    run_id: str,
    store: RunStore = Depends(get_store),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> FileResponse:
    run = await store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id!r} not found.")
    zip_path = orchestrator.packager.get_zip_path(run)
    if not run.artifact_ready or zip_path is None:
        raise HTTPException(
            status_code=404, detail="Model weights bundle not yet uploaded by Verda GPU."
        )
    return FileResponse(
        path=zip_path,
        media_type="application/zip",
        filename=f"{run.task_spec.slug}-weights.zip",
    )


@router.get("/api/v1/runs/{run_id}/dataset")
async def download_curated_dataset(
    run_id: str,
    store: RunStore = Depends(get_store),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> FileResponse:
    run = await store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id!r} not found.")
    path = orchestrator.packager.get_dataset_path(run_id, split="train")
    if path is None:
        raise HTTPException(status_code=404, detail="Dataset file not found.")
    return FileResponse(
        path=path,
        media_type="application/x-ndjson",
        filename=f"{run.task_spec.slug}-train.jsonl",
    )


# ------------------------------------------------------------------
# Persistent Warm Verda GPU Worker Pool Endpoints
# ------------------------------------------------------------------


@router.post("/api/v1/workers/{worker_id}/poll")
async def poll_warm_worker_jobs(
    worker_id: str,
    payload: dict[str, Any],
    authorization: str | None = Header(default=None),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """Authenticated long-lived Verda GPU daemon heartbeat & next-job dispatch."""
    try:
        return await orchestrator.handle_worker_poll(
            worker_id=worker_id,
            worker_secret=_extract_bearer(authorization),
            payload=payload,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.get("/api/v1/workers/warm")
async def get_warm_worker_status(
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    return {"warm_worker": orchestrator.get_warm_worker_info()}


@router.delete("/api/v1/workers/warm")
async def release_warm_worker(
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    released = await orchestrator.release_warm_worker()
    return {"released": released}
