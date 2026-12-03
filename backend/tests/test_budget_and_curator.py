"""Unit tests for BudgetPlanner, BudgetLedger hard-cap enforcement, and seed dataset parsing."""

from __future__ import annotations

import json

from app.pipeline.budget import BudgetLedger, BudgetPlanner
from app.pipeline.curator import parse_seed_dataset
from app.pipeline.orchestrator import _heuristic_task_spec


def test_budget_plan_respects_hard_cap_and_splits_explore_vs_final() -> None:
    task_spec = _heuristic_task_spec(
        "Fine-tune a fast JSON classifier for SaaS customer support billing and security tickets."
    )
    for budget in (5.0, 20.0, 75.0, 200.0):
        plan = BudgetPlanner.build_plan(budget_usd=budget, task_spec=task_spec)
        total_alloc = round(
            plan.data_curation_usd
            + plan.exploration_usd
            + plan.final_training_usd
            + plan.reserve_usd,
            2,
        )
        assert abs(total_alloc - budget) <= 0.05
        assert plan.final_training_usd > plan.exploration_usd
        assert plan.planned_exploration_trials >= 2
        assert plan.remaining_usd == budget


def test_budget_ledger_never_exceeds_user_budget() -> None:
    task_spec = _heuristic_task_spec("Build a medical symptom extractor SLM.")
    plan = BudgetPlanner.build_plan(budget_usd=10.0, task_spec=task_spec)
    ledger = BudgetLedger(plan)

    ledger.record(phase="data_curation", description="Keenable search", cost_usd=1.0)
    ledger.record(phase="exploration", description="Pilot 1", cost_usd=3.0, gpu_type="RTX6000ADA")
    # Attempt to overspend beyond $10 -> must clamp cleanly to remaining $6.00
    entry = ledger.record(phase="final_training", description="Final run", cost_usd=99.0, gpu_type="L40S")

    assert entry.cost_usd == 6.0
    assert ledger.spent == 10.0
    assert ledger.remaining == 0.0


def test_parse_seed_dataset_supports_jsonl_csv_and_chat_messages() -> None:
    jsonl = "\n".join(
        [
            json.dumps({"user": "Charged twice on invoice", "assistant": '{"category":"billing"}'}),
            json.dumps(
                {
                    "messages": [
                        {"role": "system", "content": "Custom sys"},
                        {"role": "user", "content": "SSO broken with 500"},
                        {"role": "assistant", "content": '{"category":"security"}'},
                    ]
                }
            ),
        ]
    )
    parsed = parse_seed_dataset(jsonl, default_system="Default sys")
    assert len(parsed) == 2
    assert parsed[0].source == "user_seed"
    assert parsed[1].system == "Custom sys"

    csv_raw = "input,output\nPassword reset failed,auth_bug\nNeed annual invoice,billing\n"
    parsed_csv = parse_seed_dataset(csv_raw, fmt="csv", default_system="Default sys")
    assert len(parsed_csv) == 2
    assert parsed_csv[0].assistant == "auth_bug"
