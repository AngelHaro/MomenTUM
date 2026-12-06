"""Creem webhook receiver, the internal billing ledger, and product and credit utilities."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from momentum.api.agents import GrantRequest
from momentum.api.deps import get_creem, get_orchestrator, get_store
from momentum.clients.creem import CreemClient, CreemError
from momentum.pipeline.orchestrator import VerdaForgeOrchestrator
from momentum.storage import RunStore

router = APIRouter(prefix="/api/v1/billing", tags=["billing"])


class CreateCreditAccountRequest(BaseModel):
    customer_id: str
    name: str = "VerdaForge GPU Budget Wallet"
    unit_label: str = "gpu_credits"
    initial_credits: int = Field(default=0, ge=0)


class CreateCheckoutRequest(BaseModel):
    product_id: str | None = None
    customer_email: str | None = None
    success_url: str | None = None
    metadata: dict[str, Any] | None = None


@router.get("/ledger")
async def get_billing_ledger(store: RunStore = Depends(get_store)) -> dict[str, Any]:
    """Internal P&L, 3-account revenue split (Verda, Boat, Us), and recurring MRR reconciliation."""
    entries = await store.list_ledger(limit=100)
    total_collected = round(sum(e.collected_customer_usd for e in entries), 2)
    total_creem_fees = round(sum(e.creem_fee_usd for e in entries), 2)
    total_split_fees = round(sum(e.creem_split_fee_usd for e in entries), 2)
    total_verda_accrued = round(sum(e.accrued_verda_usd for e in entries), 2)
    total_verda_quoted = round(sum(e.quoted_verda_usd for e in entries), 2)
    total_boat = round(sum(e.boat_usd for e in entries), 2)
    total_kimi = round(sum(e.kimi_token_usd for e in entries), 2)
    total_payout_verda = round(sum(e.payout_verda_usd for e in entries), 2)
    total_payout_boat = round(sum(e.payout_boat_usd for e in entries), 2)
    total_payout_us = round(sum(e.payout_us_usd for e in entries), 2)
    total_early_stop_savings = round(sum(e.early_stop_savings_usd for e in entries), 2)
    total_net_profit = round(sum(e.net_profit_usd for e in entries), 2)
    recurring_entries = [e for e in entries if e.billing_type == "recurring_monthly"]
    monthly_mrr_usd = round(sum(e.collected_customer_usd for e in recurring_entries), 2)
    return {
        "summary": {
            "jobs_count": len(entries),
            "onetime_jobs_count": len([e for e in entries if e.billing_type == "onetime"]),
            "active_subscriptions_count": len(recurring_entries),
            "monthly_mrr_usd": monthly_mrr_usd,
            "collected_creem_usd": total_collected,
            "creem_fees_usd": total_creem_fees,
            "creem_split_fees_usd": total_split_fees,
            "verda_quoted_usd": total_verda_quoted,
            "verda_accrued_bill_usd": total_verda_accrued,
            "boat_hosting_usd": total_boat,
            "kimi_tokens_usd": total_kimi,
            "payout_verda_account_usd": total_payout_verda,
            "payout_boat_account_usd": total_payout_boat,
            "payout_us_account_usd": total_payout_us,
            "early_stop_margin_bonus_usd": total_early_stop_savings,
            "net_profit_usd": total_net_profit,
        },
        "entries": [e.model_dump() for e in entries],
    }


@router.post("/webhook")
async def creem_webhook(
    request: Request,
    creem_signature: str | None = Header(default=None, alias="creem-signature"),
    creem: CreemClient = Depends(get_creem),
    store: RunStore = Depends(get_store),
    orchestrator: VerdaForgeOrchestrator = Depends(get_orchestrator),
) -> dict[str, Any]:
    """Receive LIVE CREEM one-time & monthly recurring subscription webhooks and settle splits."""
    raw_body = await request.body()
    if not creem.verify_webhook_signature(raw_body, creem_signature):
        raise HTTPException(status_code=401, detail="Invalid CREEM webhook signature.")

    try:
        event = json.loads(raw_body.decode("utf-8"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON webhook body.") from exc

    event_type = str(event.get("eventType") or event.get("type") or "").lower()
    obj = event.get("object") or event.get("data") or {}
    if event_type == "marketplace.grant.requested":
        try:
            ask = GrantRequest.model_validate(obj)
        except ValidationError:
            raise HTTPException(422, "Malformed Marketplace grant") from None
        return await request.app.state.marketplace.apply(ask, request.app.state.settings)
    checkout_id = str(obj.get("id") or obj.get("checkout_id") or "")
    metadata = obj.get("metadata") or {}
    session_id = str(metadata.get("session_id") or "")
    session = await store.get_session(session_id) if session_id else None
    if event_type in {"subscription.paid", "subscription.canceled", "subscription.expired"}:
        product = obj.get("product")
        product_id = product.get("id") if isinstance(product, dict) else product
        if session is None and obj.get("id"):
            session = await store.get_session_by_subscription(obj["id"])
        if session is None and product_id:
            session = await store.get_session_by_hosting_product(product_id)
        if (
            session
            and product_id == session.subscription_product_id
            and obj.get("id") == session.subscription_id
            and event_type != "subscription.paid"
        ):
            session.subscription_status = (
                "canceled" if event_type == "subscription.canceled" else "expired"
            )
            await store.save_session(session)
            return {"received": True, "status": session.subscription_status}
        if (
            session
            and event_type == "subscription.paid"
            and session.delivery_mode == "hosted"
            and not session.subscription_id
        ):
            # Checkout verification binds the customer and subscription before we accept renewals.
            await orchestrator.verify_checkout_and_mark_paid(session.session_id)
            session = await store.get_session(session.session_id)
            if session is None or session.subscription_id != obj.get("id"):
                raise HTTPException(
                    status_code=409, detail="Awaiting hosted checkout confirmation."
                )
        if (
            session
            and event_type == "subscription.paid"
            and await orchestrator.apply_paid_hosting_period(session, obj)
        ):
            return {
                "received": True,
                "session_id": session.session_id,
                "status": "subscription_active",
            }
    if session is None and checkout_id:
        session = await store.get_session_by_checkout(checkout_id)

    if session is not None:
        if session.creem_mode != "test_sandbox":
            return {"received": True, "status": "ignored"}
        if (
            event_type in {"checkout.completed", "payment.succeeded", "order.paid"}
            and session.checkout_id
            and checkout_id == session.checkout_id
        ):
            if session.delivery_mode == "hosted":
                await orchestrator.verify_checkout_and_mark_paid(session.session_id)
            else:
                await orchestrator.mark_session_paid(session)
            return {"received": True, "session_id": session.session_id, "status": "paid"}

    return {"received": True, "event_type": event_type}


@router.get("/products")
async def list_products(creem: CreemClient = Depends(get_creem)) -> dict[str, Any]:
    try:
        return await creem.list_products()
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.post("/credits/accounts")
async def create_credit_account(
    body: CreateCreditAccountRequest,
    creem: CreemClient = Depends(get_creem),
) -> dict[str, Any]:
    try:
        account = await creem.create_credit_account(
            customer_id=body.customer_id,
            name=body.name,
            unit_label=body.unit_label,
        )
        if body.initial_credits > 0 and account.get("id"):
            await creem.credit_account(
                account_id=account["id"],
                amount=body.initial_credits,
                reference="initial_signup_grant",
            )
        return account
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.get("/credits/{account_id}")
async def get_credit_balance(
    account_id: str,
    creem: CreemClient = Depends(get_creem),
) -> dict[str, Any]:
    try:
        return await creem.get_balance(account_id)
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.post("/checkout")
async def create_checkout(
    body: CreateCheckoutRequest,
    creem: CreemClient = Depends(get_creem),
) -> dict[str, Any]:
    try:
        return await creem.create_checkout(
            product_id=body.product_id,
            customer_email=body.customer_email,
            success_url=body.success_url,
            metadata=body.metadata,
        )
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
