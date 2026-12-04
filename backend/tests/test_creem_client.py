"""Unit tests for CREEM billing client (production checkout and Customer Credits)."""

from __future__ import annotations

import httpx
import respx
import pytest
from pydantic import ValidationError
from app.schemas import SessionCheckoutRequest

from app.clients.creem import CreemClient, CreemError
from app.config import Settings


@respx.mock
async def test_production_credits_flow() -> None:
    respx.post("https://api.creem.io/v1/customer-credits/accounts/cca_1/debit").mock(
        return_value=httpx.Response(201, json={"id": "cct_1", "amount": "1"})
    )
    respx.get("https://api.creem.io/v1/customer-credits/accounts/cca_1/balance").mock(
        return_value=httpx.Response(200, json={"balance": "9"})
    )

    settings = Settings(creem_enabled=True, creem_api_key="production-fixture")
    async with httpx.AsyncClient() as http:
        creem = CreemClient(settings, http_client=http)
        assert await creem.ensure_live_api_key() == ("production-fixture", "live_production")
        with pytest.raises(CreemError):
            await creem.ensure_live_api_key(force_test_sandbox=True)
        with pytest.raises(ValidationError):
            SessionCheckoutRequest(option_id="lean", use_test_sandbox=True)

        debit = await creem.debit_account(
            account_id="cca_1",
            amount=1,
            reference="lv_report_1",
            idempotency_key="idem_1",
        )
        assert debit["id"] == "cct_1"

        bal = await creem.get_balance("cca_1")
        assert bal["balance"] == "9"


@pytest.mark.parametrize("key", ["", "creem_test_example"])
async def test_checkout_requires_production_key(key):
    async with httpx.AsyncClient() as http:
        client = CreemClient(Settings(creem_api_key=key), http_client=http)
        with pytest.raises(CreemError, match="production Creem API key"):
            await client.ensure_live_api_key()
