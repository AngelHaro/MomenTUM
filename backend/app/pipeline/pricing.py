"""Guaranteed positive-margin pricing & multi-account CREEM split calculator (Boat, Verda, Us + Monthly Recurring)."""

from __future__ import annotations

from app.clients.verda_cloud import SLM_BY_ID, VERDA_GPU_CATALOG, VerdaGPUSpec
from app.config import Settings
from app.schemas import AccountSplitAllocation, PricingBreakdown, UsageProfile


def _build_three_way_split(
    *,
    gross_price_usd: float,
    verda_target_usd: float,
    boat_target_usd: float,
    settings: Settings,
) -> tuple[AccountSplitAllocation, float, float]:
    """Compute CREEM fees and exact percentage + dollar split across Verda, Boat, and Us (merchant)."""
    creem_fee = round(gross_price_usd * settings.creem_fee_pct + settings.creem_fee_fixed_usd, 2)
    split_fee = (
        round(gross_price_usd * settings.creem_split_fee_pct, 2)
        if settings.creem_enable_splits
        else 0.0
    )
    distributable = max(0.05, gross_price_usd - creem_fee - split_fee)

    # Integer percentages for CREEM POST /v1/splits (each recipient >= 1%, sum <= 95% so merchant keeps remainder)
    raw_verda_pct = round((max(0.01, verda_target_usd) / distributable) * 100)
    raw_boat_pct = round((max(0.01, boat_target_usd) / distributable) * 100)
    verda_pct = max(1, min(84, raw_verda_pct))
    boat_pct = max(1, min(94 - verda_pct, raw_boat_pct))
    us_pct = max(1, 100 - verda_pct - boat_pct)

    verda_usd = round(distributable * (verda_pct / 100.0), 2)
    boat_usd = round(distributable * (boat_pct / 100.0), 2)
    us_usd = round(max(0.01, distributable - verda_usd - boat_usd), 2)

    allocation = AccountSplitAllocation(
        verda_account=settings.creem_verda_recipient,
        verda_amount_usd=verda_usd,
        verda_pct=verda_pct,
        boat_account=settings.creem_boat_recipient,
        boat_amount_usd=boat_usd,
        boat_pct=boat_pct,
        us_account=settings.creem_us_account_label,
        us_amount_usd=us_usd,
        us_pct=us_pct,
        creem_fee_usd=creem_fee,
        creem_split_fee_usd=split_fee,
    )
    return allocation, creem_fee, split_fee


def estimate_monthly_inference_usd(
    *,
    usage: UsageProfile,
    model_id: str,
    serving_gpu: VerdaGPUSpec,
) -> tuple[float, str]:
    """Estimate monthly Verda Serverless Container inference cost for the user's stated traffic."""
    slm = SLM_BY_ID.get(model_id)
    tok_per_sec = slm.base_tokens_per_sec if slm else 120.0
    # Batching on vLLM increases effective throughput ~3.5x under concurrent load
    effective_tps = tok_per_sec * 3.5
    monthly_requests = usage.requests_per_day * 30
    total_output_tokens = monthly_requests * usage.avg_output_tokens
    active_compute_seconds = total_output_tokens / max(20.0, effective_tps)
    # Verda Serverless Containers bill in active windows with scale-to-zero
    billed_hours = max(1.5, (active_compute_seconds / 3600.0) * 1.35)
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
    """Compute upfront training price + monthly recurring subscription price with 3-way Boat/Verda/Us splits."""
    verda_cost = round(max(0.50, verda_training_usd), 2)
    data_cost = round(max(0.0, keenable_data_usd), 2)
    kimi_cost = round(max(0.08, kimi_agent_usd), 2)
    boat_cost = round(max(0.10, settings.boat_job_cost_usd), 2)
    base_cogs = round(verda_cost + data_cost + kimi_cost, 2)

    margin_pct = settings.platform_margin_pct
    platform_margin = round(base_cogs * margin_pct, 2)
    subtotal = round(base_cogs + boat_cost + platform_margin, 2)

    split_pct = settings.creem_split_fee_pct if settings.creem_enable_splits else 0.0
    effective_fee_pct = settings.creem_fee_pct + split_pct

    # Gross up CREEM fee (~3.9% + $0.40) + 2% split fee so net payout covers Verda + Boat + Keenable + 35% margin
    gross = (subtotal + settings.creem_fee_fixed_usd) / max(0.5, 1.0 - effective_fee_pct)
    fixed_customer_price = round(max(1.50, gross), 2)
    upfront_split, creem_fee, creem_split_fee = _build_three_way_split(
        gross_price_usd=fixed_customer_price,
        verda_target_usd=verda_cost + kimi_cost,
        boat_target_usd=boat_cost,
        settings=settings,
    )

    serving_gpu = VERDA_GPU_CATALOG.get(serving_gpu_code) or VERDA_GPU_CATALOG["L40S"]
    monthly_inf, inf_notes = estimate_monthly_inference_usd(
        usage=usage,
        model_id=model_id,
        serving_gpu=serving_gpu,
    )

    # Monthly recurring managed hosting subscription (Verda vLLM + Boat gateway + 35% margin + CREEM + split fee)
    boat_monthly = round(max(1.00, settings.boat_monthly_hosting_usd), 2)
    monthly_cogs = round(monthly_inf + boat_monthly, 2)
    monthly_margin = round(monthly_cogs * margin_pct, 2)
    monthly_subtotal = round(monthly_cogs + monthly_margin, 2)
    monthly_gross = (monthly_subtotal + settings.creem_fee_fixed_usd) / max(0.5, 1.0 - effective_fee_pct)
    monthly_subscription_price = round(max(5.00, monthly_gross), 2)
    monthly_split, _, _ = _build_three_way_split(
        gross_price_usd=monthly_subscription_price,
        verda_target_usd=monthly_inf,
        boat_target_usd=boat_monthly,
        settings=settings,
    )

    return PricingBreakdown(
        verda_training_usd=verda_cost,
        keenable_data_usd=data_cost,
        kimi_agent_usd=kimi_cost,
        boat_hosting_usd=boat_cost,
        base_cogs_usd=base_cogs,
        platform_margin_pct=round(margin_pct * 100.0, 1),
        platform_margin_usd=platform_margin,
        creem_fee_usd=creem_fee,
        creem_split_fee_usd=creem_split_fee,
        fixed_customer_price_usd=fixed_customer_price,
        estimated_monthly_inference_usd=monthly_inf,
        monthly_subscription_price_usd=monthly_subscription_price,
        monthly_inference_notes=inf_notes,
        upfront_split=upfront_split,
        monthly_split=monthly_split,
    )
