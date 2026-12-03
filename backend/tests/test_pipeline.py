"""End-to-end pipeline tests covering fake discount detection, silent ToS changes, and SSE streaming."""

from __future__ import annotations

from typing import Any, Literal

import httpx
import respx

from app.clients.creem import CreemClient
from app.clients.keenable import KeenableClient
from app.clients.llm import LLMClient, extract_json_object
from app.config import Settings
from app.pipeline.report import render_markdown_report
from app.pipeline.verifier import LiveVerifyPipeline
from app.schemas import (
    HistoryProvider,
    OverallStatus,
    Verdict,
    VerifyPageRequest,
    VerifySingleClaimRequest,
)
from app.storage import ReportStore


class FakeLLMClient(LLMClient):
    """Deterministic mock LLM simulating Anthropic/Verda structured outputs."""

    def resolve_provider(self, override=None) -> Literal["anthropic", "verda", "heuristic"]:
        return "anthropic"

    def resolve_model(self, *, tier="fast", override=None):
        return "anthropic", "claude-haiku-4-5-mock"

    async def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        tier: Literal["fast", "strong"] = "fast",
        max_tokens: int = 2048,
        temperature: float = 0.0,
        provider_override=None,
    ) -> dict[str, Any]:
        if "claim extraction engine" in system_prompt:
            return {
                "claims": [
                    {
                        "id": "c1",
                        "category": "price_sale",
                        "quote": "BLACK FRIDAY 50% OFF — Was $199, now $99!",
                        "normalized_claim": "AcmeStore Pro Headphones are discounted 50% from $199 to $99.",
                        "importance": "high",
                        "needs_history_check": True,
                        "needs_cross_web_check": True,
                        "search_queries": ["AcmeStore Pro Headphones regular price history"],
                    },
                    {
                        "id": "c2",
                        "category": "terms_policy",
                        "quote": "7-day return window with 20% restocking fee.",
                        "normalized_claim": "AcmeStore offers a 7-day return window with a 20% restocking fee.",
                        "importance": "high",
                        "needs_history_check": True,
                        "needs_cross_web_check": False,
                        "search_queries": ["AcmeStore return policy"],
                    },
                ]
            }

        if "forensic fact-checking adjudicator" in system_prompt:
            if "Claim ID: c1" in user_prompt:
                return {
                    "verdict": "misleading",
                    "confidence": 0.94,
                    "summary": "Historical snapshots show the headphones were already sold for $99 three months ago, making the '50% OFF from $199' claim a fake anchor discount.",
                    "historical_finding": "2026-08-15 snapshot listed the exact same headphones at $99 regular price.",
                    "external_finding": "Independent price trackers confirm an average street price of $99.",
                    "price_or_policy_delta": "2026-08-15: $99 regular -> Today: 'Was $199, now $99 (50% OFF)'",
                    "evidence_stances": [
                        {"index": 0, "stance": "contradicts"},
                        {"index": 1, "stance": "contradicts"},
                    ],
                }
            return {
                "verdict": "changed_silently",
                "confidence": 0.91,
                "summary": "AcmeStore quietly shortened its return window from 30 days free returns to 7 days with a 20% restocking fee.",
                "historical_finding": "2026-08-15 snapshot promised '30-day free returns, no restocking fee'.",
                "external_finding": None,
                "price_or_policy_delta": "2026-08-15: 30-day free returns -> Today: 7-day return + 20% fee",
                "evidence_stances": [{"index": 0, "stance": "contradicts"}],
            }

        # Executive summary
        return {
            "executive_summary": (
                "AcmeStore displays a misleading '50% OFF' sale at its usual $99 price and silently "
                "downgraded its return policy from 30-day free returns to 7 days with a 20% fee."
            ),
            "timeline_notes": {
                "2026-08-15T10:00:00Z": [
                    "Headphones listed at $99 regular price (no $199 anchor).",
                    "Return policy was 30-day free returns (now 7 days + 20% fee).",
                ]
            },
        }


def test_extract_json_object_handles_fenced_blocks() -> None:
    raw = 'Here is the result:\n```json\n{"verdict": "verified", "confidence": 0.9}\n```'
    assert extract_json_object(raw) == {"verdict": "verified", "confidence": 0.9}


@respx.mock
async def test_full_pipeline_detects_fake_sale_and_silent_tos_change(tmp_path) -> None:
    # Mock Keenable live fetch
    respx.post("https://api.keenable.ai/v1/fetch").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://acmestore.example/headphones",
                        "title": "AcmeStore Pro Headphones",
                        "content": (
                            "BLACK FRIDAY 50% OFF — Was $199, now $99!\n"
                            "Terms: 7-day return window with 20% restocking fee."
                        ),
                        "total_chars": 95,
                        "truncated": False,
                    }
                ]
            },
        )
    )
    # Mock Keenable Time Machine versions & fetch
    respx.post("https://api.keenable.ai/v1/time-machine/versions").mock(
        return_value=httpx.Response(
            200,
            json={
                "url": "https://acmestore.example/headphones",
                "versions": [{"acquired_at": "2026-08-15T10:00:00Z"}],
                "has_more": False,
                "next_cursor": None,
            },
        )
    )
    respx.post("https://api.keenable.ai/v1/time-machine/fetch").mock(
        return_value=httpx.Response(
            200,
            json={
                "as_of": "2026-08-15T10:00:00Z",
                "results": [
                    {
                        "url": "https://acmestore.example/headphones",
                        "status": "ok",
                        "acquired_at": "2026-08-15T10:00:00Z",
                        "title": "AcmeStore Pro Headphones",
                        "content": (
                            "AcmeStore Pro Headphones — Regular Price: $99.\n"
                            "30-day free returns, no restocking fee."
                        ),
                        "total_chars": 89,
                        "truncated": False,
                    }
                ],
            },
        )
    )
    # Mock Keenable external search
    respx.post("https://api.keenable.ai/v1/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "query": "AcmeStore Pro Headphones regular price history",
                "mode": "realtime",
                "results": [
                    {
                        "title": "PriceTracker: AcmeStore Pro Headphones",
                        "url": "https://pricetracker.example/acmestore-headphones",
                        "snippet": "Average price over the last 6 months is $99.",
                        "published_at": "2026-10-01T00:00:00Z",
                        "acquired_at": "2026-11-28T00:00:00Z",
                    }
                ],
            },
        )
    )

    settings = Settings(
        keenable_api_key="kn_live_test",
        database_path=str(tmp_path / "test.db"),
    )
    async with httpx.AsyncClient() as http:
        keenable = KeenableClient(settings, http_client=http)
        llm = FakeLLMClient(settings, http_client=http)
        creem = CreemClient(settings, http_client=http)
        store = ReportStore(settings.database_path)
        await store.init()

        pipeline = LiveVerifyPipeline(
            settings=settings,
            keenable=keenable,
            llm=llm,
            creem=creem,
            store=store,
        )

        events: list[str] = []
        final_payload = None
        async for ev, payload in pipeline.verify_page_stream(
            VerifyPageRequest(url="https://acmestore.example/headphones")
        ):
            events.append(ev)
            if ev == "report_complete":
                final_payload = payload

        assert events[0] == "started"
        assert "page_fetched" in events
        assert "claims_extracted" in events
        assert "history_loaded" in events
        assert events.count("claim_verified") == 2
        assert events[-1] == "report_complete"
        assert final_payload is not None

        saved = await store.get(final_payload["report_id"])
        assert saved is not None
        assert saved.metrics.history_provider == HistoryProvider.KEENABLE_TIME_MACHINE
        assert saved.overall_status == OverallStatus.ISSUES_FOUND
        assert saved.flagged_count == 2
        assert saved.silent_change_count == 1
        assert saved.claims[0].verdict == Verdict.MISLEADING
        assert saved.claims[1].verdict == Verdict.CHANGED_SILENTLY
        assert "fake anchor discount" in saved.claims[0].summary.lower()
        assert saved.historical_timeline[0].notable_changes

        md = render_markdown_report(saved)
        assert "# LiveVerify Claim Audit: AcmeStore Pro Headphones" in md
        assert "MISLEADING" in md
        assert "CHANGED SILENTLY" in md


@respx.mock
async def test_single_claim_verification_works_fast(tmp_path) -> None:
    respx.post("https://api.keenable.ai/v1/search/public").mock(
        return_value=httpx.Response(
            200,
            json={
                "query": "Finland joined NATO in April 2023",
                "mode": "realtime",
                "results": [
                    {
                        "title": "NATO: Finland becomes 31st member",
                        "url": "https://www.nato.int/cps/en/natohq/news_213448.htm",
                        "snippet": "Finland became NATO's 31st member on 4 April 2023.",
                        "published_at": "2023-04-04T00:00:00Z",
                        "acquired_at": "2026-11-01T00:00:00Z",
                    }
                ],
            },
        )
    )

    settings = Settings(keenable_api_key="", database_path=str(tmp_path / "single.db"))
    async with httpx.AsyncClient() as http:
        pipeline = LiveVerifyPipeline(
            settings=settings,
            keenable=KeenableClient(settings, http_client=http),
            llm=LLMClient(settings, http_client=http),  # heuristic fallback
            creem=CreemClient(settings, http_client=http),
            store=ReportStore(settings.database_path),
        )
        res = await pipeline.verify_single_claim(
            VerifySingleClaimRequest(
                claim="Finland joined NATO in April 2023",
                check_history=False,
            )
        )
    assert len(res.evidence) == 1
    assert res.evidence[0].source_type == "external_web"
    assert "nato.int" in res.evidence[0].url


def test_claim_extractor_filters_puffery_deduplicates_and_detects_urgency() -> None:
    from app.pipeline.extractor import _clean_and_deduplicate_claims, heuristic_extract_claims
    from app.schemas import ClaimCategory, ExtractedClaim

    # Heuristic extractor catches urgency/scarcity + discounts + features, skips pure slogans
    text = (
        "Discover our revolutionary lifestyle brand for everyone!\n"
        "LIMITED TIME OFFER: Sale ends tonight — only 3 licenses left!\n"
        "Black Friday 20% OFF — was $100, now $80!\n"
        "Includes unlimited teams and SOC2 Type II compliance.\n"
    )
    extracted = heuristic_extract_claims(
        content=text,
        title="AcmeShop",
        domain="acmeshop.example",
        max_claims=6,
    )
    cats = {c.category for c in extracted}
    assert ClaimCategory.URGENCY_SCARCITY in cats
    assert ClaimCategory.PRICE_SALE in cats
    assert ClaimCategory.PRODUCT_FEATURE in cats
    assert not any("revolutionary lifestyle" in c.quote.lower() for c in extracted)

    # Deduplicator drops vague puffery and near-duplicate claims
    raw_claims = [
        ExtractedClaim(
            id="c1",
            category=ClaimCategory.OTHER,
            quote="Discover amazing style",
            normalized_claim="Discover amazing style",
        ),
        ExtractedClaim(
            id="c2",
            category=ClaimCategory.PRICE_SALE,
            quote="Black Friday 20% OFF — was $100, now $80",
            normalized_claim="AcmeShop item is 20% off from $100 to $80.",
            verifiable_numbers=["20%", "$100", "$80"],
        ),
        ExtractedClaim(
            id="c3",
            category=ClaimCategory.PRICE_SALE,
            quote="Black Friday 20% OFF — was $100, now $80!",
            normalized_claim="AcmeShop item is 20% off from $100 to $80!",
            verifiable_numbers=["20%", "$100", "$80"],
        ),
    ]
    cleaned = _clean_and_deduplicate_claims(raw_claims, max_claims=5)
    assert len(cleaned) == 1
    assert cleaned[0].id == "c1"
    assert cleaned[0].category == ClaimCategory.PRICE_SALE
