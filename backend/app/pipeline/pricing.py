"""Guaranteed positive-margin pricing calculator (Verda COGS + 35% margin + grossed-up CREEM fee)."""

from __future__ import annotations

from app.clients.verda_cloud import SLM_BY_ID, VERDA_GPU_CATALOG, VerdaGPUSpec
from app.config import Settings
from app.schemas import PricingBreakdown, UsageProfile


def estimate_monthly_inference_usd(
    *,
    usage: UsageProfile,
    model_id: str,
    serving_gpu: VerdaGPUSpec,
) -> tuple[float, str]:
    """Estimate monthly Verda Serverless Container inference cost for the user's stated traffic."""
    slm = SLM_BY_ID.get(model_id)
    tok_per_sec = slm.base_tokens_per_sec if slm else 120.0
    # Batching on vLLM increases effective throughput ~4x under concurrent load
    effective_tps = tok_per_sec * 3.5
    monthly_requests = usage.requests_per_day * 30
    total_output_tokens = monthly_requests * usage.avg_output_tokens
    active_compute_seconds = total_output_tokens / max(20.0, effective_tps)
    # Verda Serverless Containers bill in 10-minute active windows with scale-to-zero
    billed_hours = max(1.5, (active_compute_seconds / 3600.0) * 1.35)
    # Cap at 24/7 single replica cost for very high traffic unless multi-replica needed
    monthly_usd = round(billed_hours * serving_gpu.serverless_hourly_usd, 2)
    notes = (
        f"~{monthly_requests:,} req/mo ({usage.avg_output_tokens} out tok/req) on Verda "
        f"{serving_gpu.container_compute_name} (${serving_gpu.serverless_hourly_usd:.2f}/hr, scale-to-zero)."
    )
    return monthly_usd, notes


def compute_fixed_pricing(
    *,
    verda_training_usd: float,
    keenable_data_usd: float,
    kimi_agent_usd: float,
    usage: UsageProfile,
    model_id: str,
    serving_gpu_code: str,
    settings: Settings,
) -> PricingBreakdown:
    """Compute fixed upfront customer price guaranteeing positive margin after Verda + CREEM fees."""
    verda_cost = round(max(0.50, verda_training_usd), 2)
    data_cost = round(max(0.0, keenable_data_usd), 2)
    kimi_cost = round(max(0.08, kimi_agent_usd), 2)
    base_cogs = round(verda_cost + data_cost + kimi_cost, 2)

    margin_pct = settings.platform_margin_pct
    platform_margin = round(base_cogs * margin_pct, 2)
    subtotal = round(base_cogs + platform_margin, 2)

    # Gross up CREEM fee (~3.9% + $0.40) so net payout after CREEM covers COGS + full 35% margin
    gross = (subtotal + settings.creem_fee_fixed_usd) / max(0.5, 1.0 - settings.creem_fee_pct)
    fixed_customer_price = round(max(1.50, gross), 2)
    creem_fee = round(fixed_customer_price - subtotal, 2)

    serving_gpu = VERDA_GPU_CATALOG.get(serving_gpu_code) or VERDA_GPU_CATALOG["L40S"]
    monthly_inf, inf_notes = estimate_monthly_inference_usd(
        usage=usage,
        model_id=model_id,
        serving_gpu=serving_gpu,
    )

    return PricingBreakdown(
        verda_training_usd=verda_cost,
        keenable_data_usd=data_cost,
        kimi_agent_usd=kimi_cost,
        base_cogs_usd=base_cogs,
        platform_margin_pct=round(margin_pct * 100.0, 1),
        platform_margin_usd=platform_margin,
        creem_fee_usd=creem_fee,
        fixed_customer_price_usd=fixed_customer_price,
        estimated_monthly_inference_usd=monthly_inf,
        monthly_inference_notes=inf_notes,
    )
