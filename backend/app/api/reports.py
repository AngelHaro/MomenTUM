"""Persisted verification report retrieval and Markdown export endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse

from app.api.deps import get_report_store
from app.pipeline.report import render_markdown_report
from app.schemas import ReportListItem, VerificationReport
from app.storage import ReportStore

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


@router.get("", response_model=list[ReportListItem])
async def list_reports(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    domain: str | None = Query(default=None),
    store: ReportStore = Depends(get_report_store),
) -> list[ReportListItem]:
    return await store.list_recent(limit=limit, offset=offset, domain=domain)


@router.get("/{report_id}", response_model=VerificationReport)
async def get_report(
    report_id: str,
    store: ReportStore = Depends(get_report_store),
) -> VerificationReport:
    report = await store.get(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail=f"Report '{report_id}' not found.")
    return report


@router.get("/{report_id}/markdown", response_class=PlainTextResponse)
async def get_report_markdown(
    report_id: str,
    store: ReportStore = Depends(get_report_store),
) -> PlainTextResponse:
    report = await store.get(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail=f"Report '{report_id}' not found.")
    return PlainTextResponse(content=render_markdown_report(report), media_type="text/markdown")


@router.delete("/{report_id}")
async def delete_report(
    report_id: str,
    store: ReportStore = Depends(get_report_store),
) -> dict[str, bool]:
    deleted = await store.delete(report_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Report '{report_id}' not found.")
    return {"deleted": True}
