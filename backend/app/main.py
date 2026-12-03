"""FastAPI application entrypoint for LiveVerify backend."""

from __future__ import annotations

import io
import logging
import re
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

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

ROOT_DIR = Path(__file__).resolve().parents[2]
FRONTEND_DIR = ROOT_DIR / "frontend"
EXTENSION_DIR = ROOT_DIR / "extension"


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
        version="0.2.0",
        description=(
            "Real-time website claim extraction, historical snapshot diffing, "
            "and cross-web fact-checking backend powered by Keenable, Anthropic/Verda, Boat, and CREEM."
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

    @app.get("/api/v1/extension/download", tags=["extension"])
    async def download_chrome_extension(request: Request) -> Response:
        """Download the Chrome MV3 extension ZIP pre-configured to this server's public URL."""
        if not EXTENSION_DIR.is_dir():
            raise HTTPException(status_code=404, detail="Chrome extension directory not found.")

        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        public_origin = f"{proto}://{host}".rstrip("/")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for file_path in sorted(EXTENSION_DIR.rglob("*")):
                if not file_path.is_file():
                    continue
                rel = file_path.relative_to(EXTENSION_DIR).as_posix()
                if rel == "popup.js":
                    text = file_path.read_text(encoding="utf-8")
                    patched = re.sub(
                        r'const DEFAULT_API_BASE = ".*?";',
                        f'const DEFAULT_API_BASE = "{public_origin}";',
                        text,
                        count=1,
                    )
                    zf.writestr(f"liveverify-extension/{rel}", patched.encode("utf-8"))
                else:
                    zf.write(file_path, arcname=f"liveverify-extension/{rel}")

        return Response(
            content=buf.getvalue(),
            media_type="application/zip",
            headers={
                "Content-Disposition": 'attachment; filename="liveverify-chrome-extension.zip"'
            },
        )

    if FRONTEND_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        async def serve_frontend() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

    return app


app = create_app()
