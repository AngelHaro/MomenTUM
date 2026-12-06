"""Unit tests for positive-margin CREEM pricing, seed sufficiency (>=50 skips Keenable), and real-data provenance."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from momentum.clients.huggingface import HuggingFaceClient
from momentum.clients.keenable import KeenableClient
from momentum.clients.llm import LLMClient, LLMError
from momentum.config import Settings
from momentum.pipeline.curator import DataCurator, audit_seed_data, parse_seed_dataset
from momentum.pipeline.planner_agent import (
    _build_three_options,
    _fallback_sample_io,
    _fallback_task_spec,
)
from momentum.pipeline.pricing import compute_fixed_pricing
from momentum.schemas import SeedAudit, UsageProfile

from .intake_fixture import complete_proposals


@pytest.mark.parametrize(("tier", "price"), [("lean", 5), ("balanced", 20), ("max_accuracy", 50)])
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
    assert p.platform_margin_usd == round(
        price - p.base_cogs_usd - p.boat_hosting_usd - p.creem_fee_usd - p.creem_split_fee_usd, 2
    )
    assert p.estimated_monthly_inference_usd > 0.0


def _options(proposals):
    usage = UsageProfile()
    return _build_three_options(
        task_spec=_fallback_task_spec("Classify support tickets", usage),
        seed_audit=SeedAudit(),
        budget_usd=25,
        usage=usage,
        settings=Settings(),
        kimi_proposals=proposals,
    )


@pytest.mark.parametrize("pick", ["lean", "balanced", "max_accuracy"])
def test_one_recommendation_with_fixed_prices(pick):
    options = _options(complete_proposals(recommended=pick))
    assert [(o.label, o.pricing.fixed_customer_price_usd) for o in options] == [
        ("Small", 5),
        ("Medium", 20),
        ("Big", 50),
    ]
    assert [o.option_id for o in options if o.recommended] == [pick]


@pytest.mark.parametrize("case", ["no_pick", "two_picks", "missing_tier", "incomplete"])
def test_invalid_proposals_fail_closed(case):
    """The planner rejects provider output it would otherwise have to guess at."""
    proposals = complete_proposals()
    if case == "no_pick":
        proposals[1]["recommended"] = False
    elif case == "two_picks":
        proposals[0]["recommended"] = True
    elif case == "missing_tier":
        proposals = proposals[:2]
    else:
        del proposals[2]["epochs"]
    with pytest.raises(LLMError):
        _options(proposals)


@pytest.mark.asyncio
async def test_sufficient_user_seed_data_skips_keenable_completely() -> None:
    rows = [
        json.dumps(
            {
                "user": f"Customer ticket #{i}: billing inquiry regarding workspace invoice {1000 + i}",
                "assistant": json.dumps(
                    {
                        "category": ["billing", "security"][i % 2],
                        "priority": "normal",
                        "action": "Route ticket",
                        "confidence": 0.94,
                    }
                ),
            }
        )
        for i in range(55)
    ]
    raw_seed = "\n".join(rows)
    samples, fmt = parse_seed_dataset(raw_seed)
    audit = audit_seed_data(samples, detected_format=fmt, sufficient_threshold=50, expect_json=True)
    assert audit.is_sufficient is True
    assert audit.clean_rows == 55

    cfg = Settings(llm_provider="heuristic", keenable_api_key="")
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
            json=[
                {"id": "demo/support-tickets", "downloads": 9000, "likes": 40, "tags": ["support"]}
            ],
        )
    )
    respx.get("https://datasets-server.huggingface.co/splits").mock(
        return_value=httpx.Response(200, json={"splits": [{"config": "default", "split": "train"}]})
    )
    respx.get("https://datasets-server.huggingface.co/rows").mock(
        return_value=httpx.Response(
            200,
            json={
                "rows": [
                    {
                        "row": {
                            "text": f"Real customer support question number {i} about account access",
                            "label": json.dumps(
                                {
                                    "category": "security",
                                    "priority": "normal",
                                    "action": "Route ticket",
                                    "confidence": 0.94,
                                }
                            ),
                        }
                    }
                    for i in range(15)
                ]
            },
        )
    )

    cfg = Settings(llm_provider="heuristic", keenable_api_key="")
    keenable = KeenableClient(cfg)
    hf = HuggingFaceClient()
    llm = LLMClient(cfg)
    try:
        curator = DataCurator(
            keenable=keenable, hf=hf, llm=llm, sufficient_threshold=50, min_viable_count=16
        )
        task_spec = _fallback_task_spec("Classify SaaS support tickets into JSON", UsageProfile())
        seed = json.dumps(
            {
                "user": "Duplicate charge on Pro invoice",
                "assistant": '{"category":"billing","priority":"normal","action":"Route ticket","confidence":0.94}',
            }
        )
        _, summary = await curator.curate_strict_real(
            task_spec=task_spec,
            confirmed_io=_fallback_sample_io(task_spec),
            seed_data=seed,
        )
        assert summary.provenance.skipped_keenable is False
        assert summary.provenance.user_seed_count == 1
        assert summary.provenance.hf_real_count >= 10
        assert (
            summary.provenance.keenable_real_count == 0
        )  # No model extracted grounded web labels.
        assert summary.provenance.external_real_pct > 50.0
    finally:
        await keenable.aclose()
        await hf.aclose()
        await llm.aclose()


def test_invalid_or_unbalanced_seed_does_not_skip_search():
    seed = "\n".join(
        json.dumps({"user": f"Example {i}", "assistant": '{"category":"single"}'})
        for i in range(50)
    )
    rows, fmt = parse_seed_dataset(seed)
    assert not audit_seed_data(rows, detected_format=fmt, expect_json=True).is_sufficient
    rows[0].assistant = "{invalid"
    audit = audit_seed_data(rows, detected_format=fmt, expect_json=True)
    assert audit.clean_rows == 49


@pytest.mark.asyncio
async def test_empty_sources_fail_before_gpu_allocation(tmp_path):
    from unittest.mock import AsyncMock

    cfg = Settings(llm_provider="heuristic", keenable_api_key="")
    curator = DataCurator(
        keenable=AsyncMock(), hf=AsyncMock(), llm=LLMClient(cfg), max_queries=0, max_pages=0
    )
    curator._hf.search_datasets.return_value = []
    curator._keenable.fetch.return_value = []
    spec = _fallback_task_spec("Extract JSON", UsageProfile())
    try:
        with pytest.raises(ValueError, match="Insufficient real source"):
            await curator.curate_strict_real(task_spec=spec, confirmed_io=_fallback_sample_io(spec))
    finally:
        await curator._llm.aclose()


@pytest.mark.asyncio
async def test_web_extraction_checks_evidence_and_fetches_beyond_first_batch():
    from unittest.mock import AsyncMock, Mock

    from momentum.clients.keenable import FetchedPage, SearchResult

    spec = _fallback_task_spec("Answer questions about shipping terms", UsageProfile())
    spec.output_format = "text"
    spec.search_queries = ["shipping"]
    urls = [f"https://shipping.example/{i}" for i in range(16)]
    snippets = [
        f"Shipping policy {i} covers parcel type {i} in distribution region {i}." for i in range(16)
    ]
    hits = [
        SearchResult("Shipping", url, snippet) for url, snippet in zip(urls, snippets, strict=False)
    ]
    web, hf, llm = AsyncMock(), AsyncMock(), Mock()
    web.search.return_value = hits
    web.fetch.side_effect = lambda subset, **kw: [
        FetchedPage(url=url, title="Shipping", content="", error_code="fetch_failed")
        if url == urls[-1]
        else FetchedPage(url=url, title="Shipping", content=snippets[urls.index(url)])
        for url in subset
    ]
    hf.search_datasets.return_value = []
    llm.resolve_provider.return_value = "verda"
    llm.complete_json = AsyncMock(
        return_value={
            "pairs": [
                {
                    "user": "How is type zero handled?",
                    "assistant": "Use the region zero policy.",
                    "source_url": urls[0],
                    "evidence": snippets[0],
                },
                {
                    "user": "Where did this come from?",
                    "assistant": "Invented.",
                    "source_url": urls[1],
                    "evidence": "an excerpt that does not occur",
                },
                {"user": "Which page says this?", "assistant": "Unknown.", "evidence": snippets[0]},
            ]
        }
    )
    curator = DataCurator(keenable=web, hf=hf, llm=llm, min_viable_count=1)
    rows, summary = await curator.curate_strict_real(
        task_spec=spec, confirmed_io=[], target_samples=4
    )
    assert web.search.await_count == 6 and web.fetch.await_count == 2
    assert llm.complete_json.await_count == 3
    assert summary.source_failures == [urls[-1]]
    assert len(summary.keenable_sources) == 16
    assert [(row.source_url, row.source_excerpt) for row in rows] == [(urls[0], snippets[0])]


@pytest.mark.asyncio
async def test_truncated_extraction_splits_and_recovers_grounded_pairs():
    from unittest.mock import AsyncMock, Mock

    from momentum.clients.llm import extract_json_object

    passages = [("Domain evidence number " + str(i), f"https://example.org/{i}") for i in range(4)]
    sizes = []

    async def respond(*, user_prompt, **kwargs):
        sources = [(text, url) for text, url in passages if url in user_prompt]
        sizes.append(len(sources))
        if len(sources) > 2:
            return extract_json_object('{"pairs":[{"user":"Question"},{"assistant":"unfinished')
        return {
            "pairs": [
                {"user": text, "assistant": "answer", "source_url": url, "evidence": text}
                for text, url in sources
            ]
        }

    llm = Mock()
    llm.complete_json = AsyncMock(side_effect=respond)
    curator = DataCurator(keenable=Mock(), hf=Mock(), llm=llm)
    spec = _fallback_task_spec("Explain domain evidence", UsageProfile())
    rows = await curator._extract_web_batch(
        task_spec=spec, confirmed_io=[], passages=passages, limit=4
    )
    assert sizes == [4, 2, 2]
    assert [(row.source_excerpt, row.source_url) for row in rows] == passages


def test_confirmed_email_input_and_json_output_shape():
    from momentum.pipeline.curator import _confirmed_format
    from momentum.schemas import DatasetSample, SampleIOPair

    task = _fallback_task_spec("Triage refund emails into JSON", UsageProfile())
    task.output_format = "json"
    expected = {"intent": "refund", "approved": True, "details": [{"reason": "damaged"}]}
    email = "Subject: Refund request\n\nMy order arrived damaged."
    accepts = _confirmed_format(
        task, [SampleIOPair(id="1", input_text=email, output_text=json.dumps(expected))]
    )
    sample = DatasetSample(
        id="1",
        system="Triage",
        user=email,
        assistant=json.dumps(expected),
        source="user_seed",
        split="train",
    )
    assert accepts(sample)
    assert not accepts(sample.model_copy(update={"user": "Just a question"}))
    assert not accepts(sample.model_copy(update={"user": "Subject: No body"}))
    for bad in [
        dict(expected, approved="true"),
        dict(expected, extra=1),
        {"intent": "refund"},
        dict(expected, details=[{"reason": 4}]),
    ]:
        assert not accepts(sample.model_copy(update={"assistant": json.dumps(bad)}))


@pytest.mark.asyncio
@pytest.mark.parametrize("additional_rows", [0, 10])
async def test_shortfall_keeps_verified_rows_and_expands_search(additional_rows):
    from unittest.mock import AsyncMock, Mock

    from momentum.clients.keenable import SearchResult
    from momentum.schemas import DatasetSample

    spec = _fallback_task_spec("Answer shipping questions", UsageProfile())
    spec.output_format = "text"
    spec.search_queries = ["shipping"]
    web, hf = AsyncMock(), AsyncMock()
    hit = SearchResult(
        "Shipping",
        "https://shipping.example/cases",
        "Detailed worked examples of returning a shipped parcel to a merchant.",
    )
    web.search.side_effect = lambda query, **kwargs: [hit] if "case studies" in query else []
    web.fetch.return_value = []
    hf.search_datasets.return_value = []
    curator = DataCurator(keenable=web, hf=hf, llm=Mock(), max_queries=1)
    curator._extract_web_batch = AsyncMock(
        return_value=[
            DatasetSample(
                id=str(i),
                system="Shipping",
                user=f"Additional return situation {i}",
                assistant="Return accepted",
                source="keenable_real",
                source_url=hit.url,
                split="train",
            )
            for i in range(additional_rows)
        ]
    )
    seed = "\n".join(
        json.dumps({"user": f"Existing shipping question {i}", "assistant": "Return approved"})
        for i in range(14)
    )
    rows, summary = await curator.curate_strict_real(
        task_spec=spec, confirmed_io=[], seed_data=seed
    )
    assert len(rows) == 14 + additional_rows
    assert summary.provenance.user_seed_count == 14
    assert summary.train_count >= 4 and summary.val_count >= 4
    assert ("smaller validation set" in summary.provenance.policy_note) == (additional_rows == 0)
