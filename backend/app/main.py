"""FastAPI application entrypoint for LiveVerify backend."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import billing, health, reports, verify
from app.clients.creem import CreemClient
from app.clients.keenable import KeenableClient
from app.clients.llm import LLMClient
from app.config import Settings, get_settings
from app.pipeline.verifier import LiveVerifyPipeline
from app.storage import ReportStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)


def create_app(
    *,
    settings: Settings | None = None,
    keenable_client: KeenableClient | None = None,
    llm_client: LLMClient | None = None,
    creem_client: CreemClient | None = None,
    report_store: ReportStore | None = None,
) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        keenable = keenable_client or KeenableClient(cfg)
        llm = llm_client or LLMClient(cfg)
        creem = creem_client or CreemClient(cfg)
        store = report_store or ReportStore(cfg.database_path)
        await store.init()

        app.state.settings = cfg
        app.state.keenable = keenable
        app.state.llm = llm
        app.state.creem = creem
        app.state.store = store
        app.state.pipeline = LiveVerifyPipeline(
            settings=cfg,
            keenable=keenable,
            llm=llm,
            creem=creem,
            store=store,
        )
        try:
            yield
        finally:
            if keenable_client is None:
                await keenable.aclose()
            if llm_client is None:
                await llm.aclose()
            if creem_client is None:
                await creem.aclose()

    app = FastAPI(
        title="LiveVerify API",
        version="0.1.0",
        description=(
            "Real-time website claim extraction, historical Time Machine diffing, "
            "and cross-web fact-checking backend powered by Keenable, Anthropic/Verda, and CREEM."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)
    app.include_router(verify.router)
    app.include_router(reports.router)
    app.include_router(billing.router)

    return app


app = create_app()
