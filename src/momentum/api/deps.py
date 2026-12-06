"""FastAPI dependencies that hand routes the shared application state."""

from __future__ import annotations

from fastapi import Request

from momentum.clients.creem import CreemClient
from momentum.clients.verda_cloud import VerdaCloudClient
from momentum.config import Settings
from momentum.pipeline.orchestrator import VerdaForgeOrchestrator
from momentum.storage import RunStore


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_orchestrator(request: Request) -> VerdaForgeOrchestrator:
    return request.app.state.orchestrator


def get_store(request: Request) -> RunStore:
    return request.app.state.store


def get_verda_cloud(request: Request) -> VerdaCloudClient:
    return request.app.state.verda_cloud


def get_creem(request: Request) -> CreemClient:
    return request.app.state.creem
