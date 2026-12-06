"""Creem catalogue definitions for training and hosting products (prices in USD cents)."""

from decimal import Decimal

TIERS = {
    "lean": ("Small", 5, Decimal("0.001")),
    "balanced": ("Medium", 20, Decimal("0.002")),
    "max_accuracy": ("Big", 50, Decimal("0.004")),
}
PREVIOUS_TRAINING_PRICES = {"lean": 50, "balanced": 100, "max_accuracy": 200}
REQUEST_METER = "verdaforge-api-requests-v1"


def meter_definition(key: str, name: str, event: str, unit: str) -> dict:
    return {
        "external_id": key,
        "name": name,
        "event_name": event,
        "aggregation": "count",
        "unit_label": unit,
    }


def training_product(tier: str, quoted_price: float | None = None) -> dict:
    label, price, _ = TIERS[tier]
    version = "v2"
    if quoted_price is not None and quoted_price != price:
        if quoted_price != PREVIOUS_TRAINING_PRICES[tier]:
            raise ValueError("This quote has an unsupported training price.")
        price = PREVIOUS_TRAINING_PRICES[tier]
        version = "v1"
    return {
        "external_id": f"verdaforge-training-{tier}-{version}",
        "name": f"VerdaForge {label} training",
        "description": "One-time fine-tuning with downloadable model weights.",
        "billing_type": "onetime",
        "currency": "USD",
        "price": price * 100,
        "tax_category": "saas",
        "tax_mode": "exclusive",
    }


TRAINING_METER = "verdaforge-completed-training-v1"
METERS = [
    meter_definition(REQUEST_METER, "VerdaForge API requests", "api_call", "requests"),
    meter_definition(
        TRAINING_METER, "VerdaForge completed training", "vf_training_completed", "models"
    ),
]


def hosted_product(tier: str) -> dict:
    label, _, request_dollars = TIERS[tier]
    training_dollars = PREVIOUS_TRAINING_PRICES[tier]
    return {
        "external_id": f"verdaforge-hosted-{tier}-v1",
        "name": f"VerdaForge {label} — training and hosted API",
        "description": (
            f"Card setup today. First monthly invoice includes ${training_dollars} once for completed "
            f"training. Hosting is ${request_dollars} per successful request with a $1 monthly minimum."
        ),
        "currency": "USD",
        "billing_type": "recurring",
        "billing_period": "every-month",
        "price": 100,
        "trial_period_days": 30,
        "tax_category": "saas",
        "tax_mode": "exclusive",
        "usage_prices": [
            {
                "meter_external_id": REQUEST_METER,
                "unit_price": float(request_dollars * 100),
                "free_allowance": int(1 / request_dollars),
                "settlement_mode": "postpaid",
                "trial_usage_mode": "accrue",
            },
            {
                "meter_external_id": TRAINING_METER,
                "unit_price": training_dollars * 100,
                "cap": training_dollars * 100,
                "settlement_mode": "postpaid",
                "trial_usage_mode": "accrue",
            },
        ],
    }
