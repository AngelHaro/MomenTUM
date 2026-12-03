"""CREEM monetization endpoints: keyless sandbox provisioning, credit wallets, and checkout."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import get_creem as get_creem_client
from app.clients.creem import CreemClient, CreemError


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


router = APIRouter(prefix="/api/v1/billing", tags=["billing"])


@router.get("/products")
async def list_products(creem: CreemClient = Depends(get_creem_client)) -> dict[str, Any]:
    """List products available in the configured CREEM store."""
    try:
        return await creem.list_products()
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.post("/sandbox")
async def create_sandbox(creem: CreemClient = Depends(get_creem_client)) -> dict[str, Any]:
    """Provision a keyless CREEM test sandbox store for instant hackathon/dev testing."""
    try:
        return await creem.create_keyless_sandbox()
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.post("/credits/accounts")
async def create_credit_account(
    body: CreateCreditAccountRequest,
    creem: CreemClient = Depends(get_creem_client),
) -> dict[str, Any]:
    """Create a CREEM Customer Credits wallet and optionally seed initial credits."""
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
    creem: CreemClient = Depends(get_creem_client),
) -> dict[str, Any]:
    try:
        return await creem.get_balance(account_id)
    except CreemError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


@router.post("/checkout")
async def create_checkout(
    body: CreateCheckoutRequest,
    creem: CreemClient = Depends(get_creem_client),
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
