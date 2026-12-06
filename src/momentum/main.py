"""FastAPI application entry point: builds the clients, the orchestrator, the routes and the static site."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from momentum import __version__
from momentum.api import agents, billing, deployments, health, runs, sessions
from momentum.clients.creem import CreemClient
from momentum.clients.huggingface import HuggingFaceClient
from momentum.clients.keenable import KeenableClient
from momentum.clients.llm import LLMClient, LLMError
from momentum.clients.verda_cloud import VerdaCloudClient
from momentum.config import Settings, get_settings
from momentum.marketplace import MarketplaceStore
from momentum.pipeline.orchestrator import VerdaForgeOrchestrator
from momentum.storage import RunStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)

ROOT_DIR = Path(__file__).resolve().parents[2]
FRONTEND_DIR = ROOT_DIR / "frontend"


def create_app(
    *,
    settings: Settings | None = None,
    keenable_client: KeenableClient | None = None,
    hf_client: HuggingFaceClient | None = None,
    llm_client: LLMClient | None = None,
    verda_cloud_client: VerdaCloudClient | None = None,
    creem_client: CreemClient | None = None,
    run_store: RunStore | None = None,
) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        keenable = keenable_client or KeenableClient(cfg)
        hf = hf_client or HuggingFaceClient(token=cfg.hf_token)
        llm = llm_client or LLMClient(cfg)
        verda_cloud = verda_cloud_client or VerdaCloudClient(cfg)
        creem = creem_client or CreemClient(cfg)
        store = run_store or RunStore(cfg.database_path)
        await store.init()
        app.state.marketplace = MarketplaceStore(store.database_path)
        await app.state.marketplace.init()

        app.state.settings = cfg
        app.state.keenable = keenable
        app.state.hf = hf
        app.state.llm = llm
        app.state.verda_cloud = verda_cloud
        app.state.creem = creem
        app.state.store = store
        app.state.orchestrator = VerdaForgeOrchestrator(
            settings=cfg,
            keenable=keenable,
            hf=hf,
            llm=llm,
            verda_cloud=verda_cloud,
            creem=creem,
            store=store,
        )

        async def send_usage_events():
            while True:
                for mode, event in await store.pending_usage():
                    try:
                        await creem.ingest_usage(event, mode)
                    except Exception:
                        logging.exception("Could not deliver usage event %s", event["event_id"])
                        await store.record_usage_delivery(event["event_id"], False)
                    else:
                        await store.record_usage_delivery(event["event_id"], True)
                await asyncio.sleep(5)

        usage_sender = asyncio.create_task(send_usage_events())
        senders = [usage_sender]
        if cfg.marketplace_product_id:
            senders.append(asyncio.create_task(agents.dispatch_jobs(app.state)))
        try:
            yield
        finally:
            for sender in senders:
                sender.cancel()
            await asyncio.gather(*senders, return_exceptions=True)
            await app.state.orchestrator.shutdown()
            if keenable_client is None:
                await keenable.aclose()
            if hf_client is None:
                await hf.aclose()
            if llm_client is None:
                await llm.aclose()
            if verda_cloud_client is None:
                await verda_cloud.aclose()
            if creem_client is None:
                await creem.aclose()

    app = FastAPI(
        title="MomenTUM API",
        version=__version__,
        description=(
            "Fine-tune a small language model for one task from a plain-language brief: planning agent, "
            "checkout (Creem or local), curation from seed data, Hugging Face and Keenable, LoRA training "
            "on a Verda GPU or a local worker, and delivery of the adapter."
        ),
        lifespan=lifespan,
    )

    @app.exception_handler(LLMError)
    async def inference_error(request, exc):
        logging.getLogger(__name__).warning("Inference request failed: %s", exc)
        return JSONResponse(
            status_code=502,
            content={"detail": "Provider failed to return the required result. Please retry."},
        )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(health.router)

    async def wizard_resource(request: Request):
        resource = request.path_params.get("run_id") or request.path_params.get("session_id") or ""
        if resource.startswith("agent_") and "/{run_id}/worker/" not in request.scope["route"].path:
            raise HTTPException(404, "Resource not found")

    app.include_router(agents.router)
    app.include_router(sessions.router, dependencies=[Depends(wizard_resource)])
    app.include_router(runs.router, dependencies=[Depends(wizard_resource)])
    app.include_router(deployments.router, dependencies=[Depends(wizard_resource)])
    app.include_router(billing.router)

    if FRONTEND_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        async def serve_frontend() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "site.html")

        @app.get("/wizard", include_in_schema=False)
        async def serve_wizard() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "wizard.html")

        @app.get("/studio", include_in_schema=False)
        async def serve_classic_studio() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

    return app


app = create_app()
