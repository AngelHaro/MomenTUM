"""Verification API routes: synchronous report, live SSE stream, and single-claim check."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from app.api.deps import get_pipeline
from app.pipeline.verifier import LiveVerifyPipeline
from app.schemas import (
    ClaimVerificationResult,
    VerificationReport,
    VerifyPageRequest,
    VerifySingleClaimRequest,
)

router = APIRouter(prefix="/api/v1", tags=["verify"])


@router.post("/verify", response_model=VerificationReport)
async def verify_page(
    body: VerifyPageRequest,
    pipeline: LiveVerifyPipeline = Depends(get_pipeline),
) -> VerificationReport:
    """Extract all verifiable claims on a page, fact-check them against past snapshots and external pages, and return the full report."""
    try:
        return await pipeline.verify_page(body)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/verify/stream")
async def verify_page_stream(
    body: VerifyPageRequest,
    pipeline: LiveVerifyPipeline = Depends(get_pipeline),
) -> StreamingResponse:
    """Live Server-Sent Events (SSE) stream emitting claims and verdicts as each finishes."""

    async def _sse_generator() -> AsyncIterator[str]:
        async for event_name, payload in pipeline.verify_page_stream(body):
            encoded = json.dumps(payload, default=str)
            yield f"event: {event_name}\ndata: {encoded}\n\n"

    return StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/verify/claim", response_model=ClaimVerificationResult)
async def verify_single_claim(
    body: VerifySingleClaimRequest,
    pipeline: LiveVerifyPipeline = Depends(get_pipeline),
) -> ClaimVerificationResult:
    """Fast single-claim verification (ideal for highlighted page text or live transcript claims)."""
    return await pipeline.verify_single_claim(body)
