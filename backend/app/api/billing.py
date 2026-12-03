"""CREEM webhook receiver, internal Verda/CREEM P&L billing ledger, and sandbox/credit utilities."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.deps import get_creem, get_orchestrator, get_store
from app.clients.creem import CreemClient, CreemError
from app.pipeline.orchestrator import VerdaForgeOrchestrator
from app.storage import RunStore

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
    """Internal P&L and Verda billing reconciliation across all paid customer jobs."""
    entries = await store.list_ledger(limit=100)
    total_collected = round(sum(e.collected_customer_usd for e in entries), 2)
    total_creem_fees = round(sum(e.creem_fee_usd for e in entries), 2)
    total_verda_accrued = round(sum(e.accrued_verda_usd for e in entries), 2)
    total_verda_quoted = round(sum(e.quoted_verda_usd for e in entries), 2)
    total_kimi = round(sum(e.kimi_token_usd for e in entries), 2)
    total_early_stop_savings = round(sum(e.early_stop_savings_usd for e in entries), 2)
    total_net_profit = round(sum(e.net_profit_usd for e in entries), 2)
    return {
        "summary": {
            "jobs_count": len(entries),
            "collected_creem_usd": total_collected,
            "creem_fees_usd": total_creem_fees,
            "verda_quoted_usd": total_verda_quoted,
            "verda_accrued_bill_usd": total_verda_accrued,
            "kimi_tokens_usd": total_kimi,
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
    """Receive LIVE CREEM checkout.completed webhooks and mark the planning session as paid."""
    raw_body = await request.body()
    if not creem.verify_webhook_signature(raw_body, creem_signature):
        raise HTTPException(status_code=401, detail="Invalid CREEM webhook signature.")

    try:
        event = json.loads(raw_body.decode("utf-8"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON webhook body.") from exc

    event_type = str(event.get("eventType") or event.get("type") or "").lower()
    obj = event.get("object") or event.get("data") or {}
    checkout_id = str(obj.get("id") or obj.get("checkout_id") or "")
    metadata = obj.get("metadata") or {}
    session_id = str(metadata.get("session_id") or "")

    session = None
    if session_id:
        session = await store.get_session(session_id)
    if session is None and checkout_id:
        session = await store.get_session_by_checkout(checkout_id)

    if session is not None and event_type in {"checkout.completed", "payment.succeeded", "order.paid"}:
        await orchestrator.mark_session_paid(session)
        return {"received": True, "session_id": session.session_id, "status": "paid"}

    return {"received": True, "event_type": event_type}


@router.get("/products")
async def list_products(creem: CreemClient = Depends(get_creem)) -> dict[str, Any]:
    try:
        return await creem.list_products()
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.post("/sandbox")
async def create_sandbox(creem: CreemClient = Depends(get_creem)) -> dict[str, Any]:
    try:
        return await creem.create_keyless_sandbox()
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
