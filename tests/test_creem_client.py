"""Unit tests for CREEM billing client (sandbox checkout and Customer Credits)."""

from __future__ import annotations

import httpx
import pytest
import respx
from pydantic import ValidationError

from momentum.clients.creem import CreemClient, CreemError
from momentum.config import Settings
from momentum.schemas import SessionCheckoutRequest


@respx.mock
async def test_sandbox_credits_flow() -> None:
    respx.post("https://test-api.creem.io/v1/customer-credits/accounts/cca_1/debit").mock(
        return_value=httpx.Response(201, json={"id": "cct_1", "amount": "1"})
    )
    respx.get("https://test-api.creem.io/v1/customer-credits/accounts/cca_1/balance").mock(
        return_value=httpx.Response(200, json={"balance": "9"})
    )

    settings = Settings(creem_enabled=True, creem_sandbox_api_key="sandbox-fixture")
    async with httpx.AsyncClient() as http:
        creem = CreemClient(settings, http_client=http)
        assert await creem.ensure_live_api_key() == ("sandbox-fixture", "test_sandbox")
        assert await creem.ensure_live_api_key(force_test_sandbox=True) == (
            "sandbox-fixture",
            "test_sandbox",
        )
        with pytest.raises(ValidationError):
            SessionCheckoutRequest(option_id="lean", use_test_sandbox=False)

        debit = await creem.debit_account(
            account_id="cca_1",
            amount=1,
            reference="lv_report_1",
            idempotency_key="idem_1",
        )
        assert debit["id"] == "cct_1"

        bal = await creem.get_balance("cca_1")
        assert bal["balance"] == "9"


async def test_production_environment_key_cannot_enable_checkout(monkeypatch):
    monkeypatch.setenv("CREEM_API_KEY", "production-fixture")
    async with httpx.AsyncClient() as http:
        client = CreemClient(Settings(_env_file=None, creem_sandbox_api_key=""), http_client=http)
        with pytest.raises(CreemError, match="sandbox API key"):
            await client.ensure_live_api_key()
