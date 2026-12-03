"""API integration tests using httpx ASGITransport against the FastAPI application."""

from __future__ import annotations

import httpx
import respx

from app.clients.creem import CreemClient
from app.clients.keenable import KeenableClient
from app.clients.llm import LLMClient
from app.config import Settings
from app.main import create_app
from app.storage import ReportStore


@respx.mock
async def test_api_health_status_verify_and_reports_lifecycle(tmp_path) -> None:
    # Mock keyless Keenable Search for external fact check
    respx.post("https://api.keenable.ai/v1/search/public").mock(
        return_value=httpx.Response(
            200,
            json={
                "query": "test",
                "mode": "realtime",
                "results": [
                    {
                        "title": "Independent Consumer Watch",
                        "url": "https://consumerwatch.example/acme",
                        "snippet": "Verified: AcmeCloud has offered $29/mo since 2024.",
                        "acquired_at": "2026-11-30T00:00:00Z",
                    }
                ],
            },
        )
    )

    settings = Settings(
        keenable_api_key="",
        anthropic_api_key="",
        verda_inference_api_key="",
        enable_wayback_fallback=False,
        database_path=str(tmp_path / "api.db"),
    )

    async with httpx.AsyncClient() as external_http:
        app = create_app(
            settings=settings,
            keenable_client=KeenableClient(settings, http_client=external_http),
            llm_client=LLMClient(settings, http_client=external_http),
            creem_client=CreemClient(settings, http_client=external_http),
            report_store=ReportStore(settings.database_path),
        )

        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1) Web UI, Health & Status
                r_ui = await client.get("/")
                assert r_ui.status_code == 200
                assert "LiveVerify" in r_ui.text

                r_js = await client.get("/static/app.js")
                assert r_js.status_code == 200

                r_zip = await client.get(
                    "/api/v1/extension/download",
                    headers={"host": "live.example.com", "x-forwarded-proto": "https"},
                )
                assert r_zip.status_code == 200
                assert r_zip.headers["content-type"] == "application/zip"
                import io
                import zipfile

                with zipfile.ZipFile(io.BytesIO(r_zip.content)) as zf:
                    names = set(zf.namelist())
                    assert "liveverify-extension/manifest.json" in names
                    assert "liveverify-extension/highlighter.js" in names
                    popup_src = zf.read("liveverify-extension/popup.js").decode()
                    assert 'const DEFAULT_API_BASE = "https://live.example.com";' in popup_src

                r_health = await client.get("/health")
                assert r_health.status_code == 200
                assert r_health.json() == {"status": "ok"}

                r_status = await client.get("/api/v1/status")
                assert r_status.status_code == 200
                assert r_status.json()["keenable_mode"] == "keyless"

                # 2) Verify with raw_content (simulating Chrome extension DOM capture)
                r_verify = await client.post(
                    "/api/v1/verify",
                    json={
                        "url": "https://acmecloud.example/pricing",
                        "page_title": "AcmeCloud Pricing",
                        "raw_content": (
                            "LIMITED TIME 50% OFF — Pro plan was $58/mo, now $29/mo!\n"
                            "We offer a 30-day money-back guarantee and never sell your data."
                        ),
                        "check_history": False,
                        "max_claims": 4,
                    },
                )
                assert r_verify.status_code == 200
                report = r_verify.json()
                report_id = report["report_id"]
                assert report["domain"] == "acmecloud.example"
                assert len(report["claims"]) >= 2

                # 3) Fetch persisted report & Markdown export
                r_get = await client.get(f"/api/v1/reports/{report_id}")
                assert r_get.status_code == 200
                assert r_get.json()["report_id"] == report_id

                r_md = await client.get(f"/api/v1/reports/{report_id}/markdown")
                assert r_md.status_code == 200
                assert "# LiveVerify Claim Audit: AcmeCloud Pricing" in r_md.text

                r_list = await client.get("/api/v1/reports")
                assert r_list.status_code == 200
                assert any(item["report_id"] == report_id for item in r_list.json())

                # 4) SSE Streaming endpoint
                r_stream = await client.post(
                    "/api/v1/verify/stream",
                    json={
                        "url": "https://acmecloud.example/pricing",
                        "raw_content": "Pro plan is $29/mo with 30-day money-back guarantee.",
                        "check_history": False,
                    },
                )
                assert r_stream.status_code == 200
                assert "event: started" in r_stream.text
                assert "event: report_complete" in r_stream.text

                # 5) Delete report
                r_del = await client.delete(f"/api/v1/reports/{report_id}")
                assert r_del.status_code == 200
                assert (await client.get(f"/api/v1/reports/{report_id}")).status_code == 404
