"""Unit tests for positive-margin CREEM pricing, seed sufficiency (>=50 skips Keenable), and real-data provenance."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from app.clients.huggingface import HuggingFaceClient
from app.clients.keenable import KeenableClient
from app.clients.llm import LLMClient
from app.config import Settings
from app.pipeline.curator import DataCurator, audit_seed_data, parse_seed_dataset
from app.pipeline.planner_agent import (
    _build_three_options,
    _fallback_sample_io,
    _fallback_task_spec,
)
from app.pipeline.pricing import compute_fixed_pricing
from app.schemas import SeedAudit, UsageProfile


@pytest.mark.parametrize(("tier", "price"), [("lean", 50), ("balanced", 100), ("max_accuracy", 200)])
def test_training_price_and_projected_margin(tier: str, price: int) -> None:
    cfg = Settings(platform_margin_pct=0.35, creem_fee_pct=0.039, creem_fee_fixed_usd=0.40)
    usage = UsageProfile(requests_per_day=10000, avg_output_tokens=150)

    p = compute_fixed_pricing(
        option_id=tier,
        verda_training_usd=4.0,
        keenable_data_usd=0.65,
        kimi_agent_usd=0.25,
        usage=usage,
        model_id="Qwen/Qwen2.5-1.5B-Instruct",
        serving_gpu_code="L40S",
        settings=cfg,
    )
    assert p.base_cogs_usd == 4.9
    assert p.fixed_customer_price_usd == price
    assert p.platform_margin_usd == round(price - p.base_cogs_usd - p.boat_hosting_usd
                                          - p.creem_fee_usd - p.creem_split_fee_usd, 2)
    assert p.estimated_monthly_inference_usd > 0.0


@pytest.mark.parametrize("picks", [["lean"], ["balanced"], ["max_accuracy"], [], ["lean", "balanced"]])
def test_one_recommendation_with_fixed_prices(picks):
    usage = UsageProfile()
    proposals = [
        {"option_id": tier, "recommended": True, "fixed_customer_price_usd": 1, "estimated_gpu_hours": 7}
        for tier in picks
    ]
    options = _build_three_options(
        task_spec=_fallback_task_spec("Classify support tickets", usage),
        seed_audit=SeedAudit(), budget_usd=25, usage=usage, settings=Settings(),
        kimi_proposals=proposals,
    )
    assert [(o.label, o.pricing.fixed_customer_price_usd) for o in options] == [
        ("Small", 50), ("Middle", 100), ("Big", 200)
    ]
    selected = [o.option_id for o in options if o.recommended]
    assert len(selected) == 1
    if len(picks) == 1:
        assert selected == picks


@pytest.mark.asyncio
async def test_sufficient_user_seed_data_skips_keenable_completely() -> None:
    rows = [
        json.dumps(
            {
                "user": f"Customer ticket #{i}: billing inquiry regarding workspace invoice {1000 + i}",
                "assistant": json.dumps({"category": ["billing","security"][i % 2], "priority": "normal"}),
            }
        )
        for i in range(55)
    ]
    raw_seed = "\n".join(rows)
    samples, fmt = parse_seed_dataset(raw_seed)
    audit = audit_seed_data(samples, detected_format=fmt, sufficient_threshold=50, expect_json=True)
    assert audit.is_sufficient is True
    assert audit.clean_rows == 55

    cfg = Settings(llm_provider="heuristic")
    keenable = KeenableClient(cfg)
    hf = HuggingFaceClient()
    llm = LLMClient(cfg)
    try:
        curator = DataCurator(keenable=keenable, hf=hf, llm=llm, sufficient_threshold=50)
        task_spec = _fallback_task_spec("Classify SaaS billing tickets into JSON", UsageProfile())
        all_samples, summary = await curator.curate_strict_real(
            task_spec=task_spec,
            confirmed_io=_fallback_sample_io(task_spec),
            seed_data=raw_seed,
        )
        assert summary.provenance.skipped_keenable is True
        assert summary.provenance.user_real_pct == 100.0
        assert summary.provenance.synthetic_pct == 0.0
        assert len(all_samples) == 55
    finally:
        await keenable.aclose()
        await hf.aclose()
        await llm.aclose()


@pytest.mark.asyncio
@respx.mock
async def test_small_seed_enriches_with_real_keenable_and_hf_rows() -> None:
    respx.post("https://api.keenable.ai/v1/search/public").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Enterprise Support Runbook",
                        "url": "https://example.com/runbook",
                        "snippet": "Production SSO outages and leaked API tokens require immediate SecOps escalation and key revocation.",
                    }
                ]
            },
        )
    )
    respx.post("https://api.keenable.ai/v1/fetch/public").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://example.com/runbook",
                        "title": "Enterprise Support Runbook",
                        "content": (
                            "Duplicate Stripe invoices should be refunded within 24 hours with prorated credit. "
                            "Production webhook 504 timeouts after certificate rotation must escalate to Infrastructure SRE."
                        ),
                        "total_chars": 210,
                    }
                ]
            },
        )
    )
    respx.get("https://huggingface.co/api/datasets").mock(
        return_value=httpx.Response(
            200,
            json=[{"id": "demo/support-tickets", "downloads": 9000, "likes": 40, "tags": ["support"]}],
        )
    )
    respx.get("https://datasets-server.huggingface.co/splits").mock(
        return_value=httpx.Response(
            200, json={"splits": [{"config": "default", "split": "train"}]}
        )
    )
    respx.get("https://datasets-server.huggingface.co/rows").mock(
        return_value=httpx.Response(
            200,
            json={
                "rows": [
                    {"row": {"text": f"Real customer support question number {i} about account access", "label": "security"}}
                    for i in range(12)
                ]
            },
        )
    )

    cfg = Settings(llm_provider="heuristic")
    keenable = KeenableClient(cfg)
    hf = HuggingFaceClient()
    llm = LLMClient(cfg)
    try:
        curator = DataCurator(keenable=keenable, hf=hf, llm=llm, sufficient_threshold=50, min_viable_count=16)
        task_spec = _fallback_task_spec("Classify SaaS support tickets into JSON", UsageProfile())
        seed = json.dumps({"user": "Duplicate charge on Pro invoice", "assistant": '{"category":"billing"}'})
        _, summary = await curator.curate_strict_real(
            task_spec=task_spec,
            confirmed_io=_fallback_sample_io(task_spec),
            seed_data=seed,
        )
        assert summary.provenance.skipped_keenable is False
        assert summary.provenance.user_seed_count == 1
        assert summary.provenance.hf_real_count >= 10
        assert summary.provenance.keenable_real_count == 0  # No model extracted grounded web labels.
        assert summary.provenance.external_real_pct > 50.0
    finally:
        await keenable.aclose()
        await hf.aclose()
        await llm.aclose()


def test_invalid_or_unbalanced_seed_does_not_skip_search():
    seed = "\n".join(json.dumps({"user":f"Example {i}", "assistant":'{"category":"single"}'}) for i in range(50))
    rows, fmt = parse_seed_dataset(seed)
    assert not audit_seed_data(rows, detected_format=fmt, expect_json=True).is_sufficient
    rows[0].assistant = "{invalid"
    audit = audit_seed_data(rows, detected_format=fmt, expect_json=True)
    assert audit.clean_rows == 49


@pytest.mark.asyncio
async def test_empty_sources_fail_before_gpu_allocation(tmp_path):
    from unittest.mock import AsyncMock
    cfg = Settings(llm_provider="heuristic")
    curator = DataCurator(keenable=AsyncMock(), hf=AsyncMock(), llm=LLMClient(cfg), max_queries=0, max_pages=0)
    curator._hf.search_datasets.return_value = []
    curator._keenable.fetch.return_value = []
    spec = _fallback_task_spec("Extract JSON", UsageProfile())
    try:
        with pytest.raises(ValueError, match="Insufficient real source"):
            await curator.curate_strict_real(task_spec=spec, confirmed_io=_fallback_sample_io(spec))
    finally:
        await curator._llm.aclose()
