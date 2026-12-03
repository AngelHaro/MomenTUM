"""FastAPI dependency helpers reading shared services from app.state."""

from __future__ import annotations

from fastapi import Request

from app.clients.creem import CreemClient
from app.config import Settings
from app.pipeline.verifier import LiveVerifyPipeline
from app.storage import ReportStore


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_pipeline(request: Request) -> LiveVerifyPipeline:
    return request.app.state.pipeline


def get_report_store(request: Request) -> ReportStore:
    return request.app.state.store


def get_creem_client(request: Request) -> CreemClient:
    return request.app.state.creem
