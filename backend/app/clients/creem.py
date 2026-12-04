"""Async client for CREEM Merchant of Record: Products, Checkouts, Keyless Test Sandboxes, Credits, and Webhooks."""

from __future__ import annotations

import hashlib
import hmac
import uuid
from typing import Any

import httpx

from app.clients.hosting_catalog import METERS
from app.config import Settings


class CreemError(Exception):
    """Raised when a CREEM API call fails."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class CreemClient:
    """Live CREEM client supporting dynamic fixed-price checkouts, keyless test sandboxes, and webhooks."""

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=10.0),
            headers={"User-Agent": f"{settings.app_name}/0.2"},
        )
        self._ephemeral_sandbox_key: str | None = None

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    @property
    def active_api_key(self) -> str:
        return self._settings.creem_api_key or (self._ephemeral_sandbox_key or "")

    @property
    def enabled(self) -> bool:
        return self._settings.creem_enabled and bool(self.active_api_key)

    def _base_url(self, *, use_test_sandbox: bool = False) -> str:
        if use_test_sandbox or (self._ephemeral_sandbox_key and not self._settings.creem_api_key):
            return "https://test-api.creem.io"
        return self._settings.creem_base_url

    def _headers(self, api_key: str | None = None) -> dict[str, str]:
        key = api_key or self.active_api_key
        if not key:
            raise CreemError("CREEM_API_KEY is not configured.", status_code=401)
        return {
            "x-api-key": key,
            "Content-Type": "application/json",
            "User-Agent": f"{self._settings.app_name}/0.2",
        }

    async def ensure_live_api_key(self, *, force_test_sandbox: bool = False) -> tuple[str, str]:
        """Return (api_key, mode). Supports live production key or live CREEM test sandbox."""
        if not force_test_sandbox and self._settings.creem_api_key:
            mode = "test_keyed" if self._settings.creem_test_mode else "live_production"
            return self._settings.creem_api_key, mode
        if self._settings.creem_sandbox_api_key:
            return self._settings.creem_sandbox_api_key, "test_sandbox"
        if self._ephemeral_sandbox_key:
            return self._ephemeral_sandbox_key, "test_sandbox"
        sandbox = await self.create_keyless_sandbox()
        key = str(sandbox.get("api_key") or sandbox.get("apiKey") or "").strip()
        if not key:
            raise CreemError("CREEM keyless sandbox did not return an api_key.", status_code=502)
        self._ephemeral_sandbox_key = key
        return key, "test_sandbox"

    async def create_keyless_sandbox(self) -> dict[str, Any]:
        """Provision a live CREEM test sandbox without needing an existing test API key."""
        resp = await self._http.post(
            "https://test-api.creem.io/v1/sandboxes",
            headers={
                "Content-Type": "application/json",
                "User-Agent": f"{self._settings.app_name}/0.2",
            },
            json={},
        )
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM sandbox creation failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    async def create_product(
        self,
        *,
        name: str,
        price: int,
        currency: str = "USD",
        billing_type: str = "onetime",
        billing_period: str | None = None,
        description: str | None = None,
        tax_mode: str = "exclusive",
        tax_category: str = "saas",
        api_key: str | None = None,
        use_test_sandbox: bool = False,
    ) -> dict[str, Any]:
        url = f"{self._base_url(use_test_sandbox=use_test_sandbox)}/v1/products"
        payload: dict[str, Any] = {
            "name": name[:120],
            "price": max(100, int(price)),
            "currency": currency,
            "billing_type": billing_type,
            "tax_mode": tax_mode,
            "tax_category": tax_category,
        }
        if billing_type == "recurring":
            payload["billing_period"] = billing_period or "every-month"
        if description:
            payload["description"] = description[:450]
        resp = await self._http.post(url, headers=self._headers(api_key), json=payload)
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM create_product failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    @staticmethod
    def _recipient_entry(reference: str, pct: int) -> dict[str, Any]:
        ref = reference.strip()
        rtype = "store" if ref.startswith(("sto_", "store_")) else "email"
        return {
            "recipient_type": rtype,
            "recipient_reference": ref,
            "amount": max(1, min(95, int(pct))),
        }

    async def create_revenue_split(
        self,
        *,
        product_id: str,
        verda_recipient: str,
        verda_pct: int,
        boat_recipient: str,
        boat_pct: int,
        description: str = "VerdaForge multi-party split (Verda + Boat + VerdaForge)",
        api_key: str | None = None,
        use_test_sandbox: bool = False,
    ) -> dict[str, Any]:
        """POST /v1/splits — attach a CREEM revenue split distributing payments to Verda, Boat, and Merchant (Us)."""
        url = f"{self._base_url(use_test_sandbox=use_test_sandbox)}/v1/splits"
        recipients: list[dict[str, Any]] = []
        if verda_recipient and verda_pct >= 1:
            recipients.append(self._recipient_entry(verda_recipient, verda_pct))
        if boat_recipient and boat_pct >= 1 and boat_recipient.strip().lower() != verda_recipient.strip().lower():
            recipients.append(self._recipient_entry(boat_recipient, boat_pct))
        payload: dict[str, Any] = {
            "description": description[:180],
            "type": "product",
            "type_reference": product_id,
            "recipients": recipients,
        }
        resp = await self._http.post(url, headers=self._headers(api_key), json=payload)
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM create_revenue_split failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    async def list_revenue_splits(
        self,
        *,
        api_key: str | None = None,
        use_test_sandbox: bool = False,
    ) -> dict[str, Any]:
        url = f"{self._base_url(use_test_sandbox=use_test_sandbox)}/v1/splits"
        resp = await self._http.get(url, headers=self._headers(api_key))
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM list_revenue_splits failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    async def list_products(self) -> dict[str, Any]:
        url = f"{self._base_url()}/v1/products/search"
        resp = await self._http.get(url, headers=self._headers())
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM list_products failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    async def catalog_product(self, definition: dict, *, api_key: str, sandbox: bool) -> str:
        base = self._base_url(use_test_sandbox=sandbox)
        meters = {}
        for meter in METERS if definition.get("usage_prices") else []:
            result = await self._http.post(base + "/v1/meters", headers=self._headers(api_key), json=meter)
            if not result.is_success:
                raise CreemError("Creem request metering is unavailable.", status_code=502)
            meters[meter["external_id"]] = result.json()["id"]
        response = await self._http.post(
            base + "/v1/products",
            headers=self._headers(api_key), json=definition,
        )
        if not response.is_success:
            raise CreemError("Creem could not configure this product: " + response.text[:300],
                             status_code=response.status_code)
        product_id = response.json()["id"]
        if meters:
            result = await self._http.get(base + "/v1/products/" + product_id, headers=self._headers(api_key))
            result.raise_for_status()
            actual = result.json()
            prices = {p["meter_id"]: p for p in actual.get("usage_prices", [])}
            if actual.get("price") != definition["price"] or actual.get("trial_period_days") != 30:
                raise CreemError("Creem returned an unexpected hosting price.", status_code=502)
            for price in definition["usage_prices"]:
                item = prices.get(meters[price["meter_external_id"]], {})
                if (str(item.get("settlement_mode")) != "postpaid" or item.get("trial_usage_mode") != "accrue"
                        or float(item.get("unit_price", -1)) != price["unit_price"]
                        or (item.get("free_allowance") or 0) != price.get("free_allowance", 0)):
                    raise CreemError("The store did not confirm the requested metered rate.", status_code=502)
        return product_id

    async def catalog_split(self, product_id: str, *, api_key: str, sandbox: bool,
                            verda_pct: int, boat_pct: int) -> str | None:
        if not self._settings.creem_enable_splits:
            return None
        page = 1
        while True:
            result = await self._http.get(self._base_url(use_test_sandbox=sandbox) + "/v1/splits",
                                          headers=self._headers(api_key), params={"page_number": page, "page_size": 100})
            if not result.is_success:
                raise CreemError("Unable to check the product revenue split.", status_code=502)
            data = result.json()
            for split in data.get("items", []):
                if split.get("type_reference") == product_id:
                    return split["id"]
            if page >= data.get("pagination", {}).get("total_pages", 1):
                break
            page += 1
        return await self._try_attach_split(product_id=product_id, verda_pct=verda_pct, boat_pct=boat_pct,
                                            description="VerdaForge hosting and training revenue split",
                                            api_key=api_key, is_test=sandbox)

    async def ingest_usage(self, event: dict, mode: str) -> None:
        sandbox = mode == "test_sandbox"
        key, actual_mode = await self.ensure_live_api_key(force_test_sandbox=sandbox)
        if actual_mode != mode:
            raise CreemError("Creem usage event belongs to a different store mode.")
        response = await self._http.post(
            self._base_url(use_test_sandbox=sandbox) + "/v1/events/ingest",
            headers=self._headers(key), json={"events": [event]},
        )
        if not response.is_success or response.json().get("accepted") != 1:
            raise CreemError(f"Creem usage ingestion failed ({response.status_code}).")
        if response.json().get("warnings"):
            raise CreemError("Creem accepted a usage event with a billing warning; review required.")

    async def create_checkout(
        self,
        *,
        product_id: str | None = None,
        customer_email: str | None = None,
        success_url: str | None = None,
        metadata: dict[str, Any] | None = None,
        request_id: str | None = None,
        api_key: str | None = None,
        use_test_sandbox: bool = False,
    ) -> dict[str, Any]:
        pid = product_id or self._settings.creem_product_id
        if not pid:
            raise CreemError("product_id is required (or set CREEM_PRODUCT_ID).", status_code=400)
        url = f"{self._base_url(use_test_sandbox=use_test_sandbox)}/v1/checkouts"
        payload: dict[str, Any] = {"product_id": pid}
        if request_id:
            payload["request_id"] = request_id
        if customer_email:
            payload["customer"] = {"email": customer_email}
        if success_url:
            payload["success_url"] = success_url
        if metadata:
            payload["metadata"] = metadata
        resp = await self._http.post(url, headers=self._headers(api_key), json=payload)
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM create_checkout failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    async def get_checkout(
        self,
        checkout_id: str,
        *,
        api_key: str | None = None,
        use_test_sandbox: bool = False,
    ) -> dict[str, Any]:
        url = f"{self._base_url(use_test_sandbox=use_test_sandbox)}/v1/checkouts"
        resp = await self._http.get(
            url,
            params={"checkout_id": checkout_id},
            headers=self._headers(api_key),
        )
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM get_checkout failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    async def get_subscription(
        self,
        subscription_id: str,
        *,
        api_key: str | None = None,
        use_test_sandbox: bool = False,
    ) -> dict[str, Any]:
        url = f"{self._base_url(use_test_sandbox=use_test_sandbox)}/v1/subscriptions"
        resp = await self._http.get(
            url,
            params={"subscription_id": subscription_id},
            headers=self._headers(api_key),
        )
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM get_subscription failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    async def _try_attach_split(
        self,
        *,
        product_id: str,
        verda_pct: int,
        boat_pct: int,
        description: str,
        api_key: str,
        is_test: bool,
    ) -> str | None:
        if not self._settings.creem_enable_splits:
            return None
        try:
            split = await self.create_revenue_split(
                product_id=product_id,
                verda_recipient=self._settings.creem_verda_recipient,
                verda_pct=verda_pct,
                boat_recipient=self._settings.creem_boat_recipient,
                boat_pct=boat_pct,
                description=description,
                api_key=api_key,
                use_test_sandbox=is_test,
            )
            return str(split.get("id") or "") or None
        except Exception:
            return None

    async def create_option_checkout(
        self,
        *,
        title: str,
        description: str,
        amount_usd: float,
        success_url: str,
        customer_email: str | None = None,
        metadata: dict[str, Any] | None = None,
        use_test_sandbox: bool = False,
        verda_split_pct: int = 50,
        boat_split_pct: int = 8,
    ) -> dict[str, Any]:
        """End-to-end live CREEM flow: ensure key -> create fixed-price product -> attach Boat/Verda/Us split -> create checkout."""
        api_key, mode = await self.ensure_live_api_key(force_test_sandbox=use_test_sandbox)
        is_test = mode == "test_sandbox"
        price_cents = max(100, round(amount_usd * 100))
        product = await self.create_product(
            name=title,
            price=price_cents,
            currency="USD",
            billing_type="onetime",
            description=description,
            api_key=api_key,
            use_test_sandbox=is_test,
        )
        product_id = str(product.get("id") or "")
        if not product_id:
            raise CreemError("CREEM create_product returned no product id.", status_code=502)

        split_id = await self._try_attach_split(
            product_id=product_id,
            verda_pct=verda_split_pct,
            boat_pct=boat_split_pct,
            description=f"Training split (Verda {verda_split_pct}% / Boat {boat_split_pct}% / Merchant): {title[:90]}",
            api_key=api_key,
            is_test=is_test,
        )

        checkout = await self.create_checkout(
            product_id=product_id,
            customer_email=customer_email,
            success_url=success_url,
            metadata=metadata,
            request_id=f"vf_{uuid.uuid4().hex[:12]}",
            api_key=api_key,
            use_test_sandbox=is_test,
        )
        return {
            "checkout_id": str(checkout.get("id") or ""),
            "checkout_url": str(checkout.get("checkout_url") or ""),
            "status": str(checkout.get("status") or "pending"),
            "product_id": product_id,
            "split_id": split_id,
            "amount_usd": round(price_cents / 100.0, 2),
            "creem_mode": mode,
        }

    async def create_monthly_subscription_checkout(
        self,
        *,
        title: str,
        description: str,
        monthly_amount_usd: float,
        success_url: str,
        customer_email: str | None = None,
        metadata: dict[str, Any] | None = None,
        use_test_sandbox: bool = False,
        verda_split_pct: int = 55,
        boat_split_pct: int = 12,
    ) -> dict[str, Any]:
        """Create a recurring monthly CREEM subscription product + Boat/Verda/Us revenue split + checkout."""
        api_key, mode = await self.ensure_live_api_key(force_test_sandbox=use_test_sandbox)
        is_test = mode == "test_sandbox"
        price_cents = max(100, round(monthly_amount_usd * 100))
        product = await self.create_product(
            name=title,
            price=price_cents,
            currency="USD",
            billing_type="recurring",
            billing_period="every-month",
            description=description,
            api_key=api_key,
            use_test_sandbox=is_test,
        )
        product_id = str(product.get("id") or "")
        if not product_id:
            raise CreemError("CREEM recurring create_product returned no product id.", status_code=502)

        split_id = await self._try_attach_split(
            product_id=product_id,
            verda_pct=verda_split_pct,
            boat_pct=boat_split_pct,
            description=f"Monthly hosting split (Verda {verda_split_pct}% / Boat {boat_split_pct}% / Merchant): {title[:80]}",
            api_key=api_key,
            is_test=is_test,
        )

        checkout = await self.create_checkout(
            product_id=product_id,
            customer_email=customer_email,
            success_url=success_url,
            metadata=metadata,
            request_id=f"vf_sub_{uuid.uuid4().hex[:12]}",
            api_key=api_key,
            use_test_sandbox=is_test,
        )
        return {
            "checkout_id": str(checkout.get("id") or ""),
            "checkout_url": str(checkout.get("checkout_url") or ""),
            "status": str(checkout.get("status") or "pending"),
            "product_id": product_id,
            "split_id": split_id,
            "monthly_amount_usd": round(price_cents / 100.0, 2),
            "billing_type": "recurring",
            "billing_period": "every-month",
            "creem_mode": mode,
        }

    def verify_webhook_signature(self, raw_body: bytes, signature: str | None) -> bool:
        secret = self._settings.creem_webhook_secret
        if not secret:
            return False
        if not signature:
            return False
        expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature.strip())

    async def create_credit_account(
        self,
        *,
        customer_id: str,
        name: str = "verdaforge_credits",
        unit_label: str = "gpu_credits",
    ) -> dict[str, Any]:
        url = f"{self._base_url()}/v1/customer-credits/accounts"
        payload = {"customer_id": customer_id, "name": name, "unit_label": unit_label}
        resp = await self._http.post(url, headers=self._headers(), json=payload)
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM create_credit_account failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    async def get_balance(self, account_id: str) -> dict[str, Any]:
        url = f"{self._base_url()}/v1/customer-credits/accounts/{account_id}/balance"
        resp = await self._http.get(url, headers=self._headers())
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM get_balance failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    async def credit_account(
        self,
        *,
        account_id: str,
        amount: int,
        reference: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        url = f"{self._base_url()}/v1/customer-credits/accounts/{account_id}/credit"
        payload = {
            "amount": str(amount),
            "reference": reference,
            "idempotency_key": idempotency_key or f"credit_{uuid.uuid4().hex}",
        }
        resp = await self._http.post(url, headers=self._headers(), json=payload)
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM credit failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()

    async def debit_account(
        self,
        *,
        account_id: str,
        amount: int,
        reference: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        url = f"{self._base_url()}/v1/customer-credits/accounts/{account_id}/debit"
        payload = {
            "amount": str(amount),
            "reference": reference,
            "idempotency_key": idempotency_key or f"debit_{uuid.uuid4().hex}",
        }
        resp = await self._http.post(url, headers=self._headers(), json=payload)
        if resp.status_code >= 400:
            raise CreemError(
                f"CREEM debit failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        return resp.json()
