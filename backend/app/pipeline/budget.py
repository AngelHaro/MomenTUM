"""Budget-aware Exploration vs. Exploitation planner and real-time cost ledger."""

from __future__ import annotations

from typing import Literal

from app.clients.verda_cloud import (
    SLM_BY_ID,
    SLM_CATALOG,
    VERDA_GPU_CATALOG,
    SLMCandidate,
    VerdaGPUSpec,
)
from app.schemas import BudgetEntry, BudgetPlan, PlannedTrialSpec, TaskSpec


def _select_candidate_models(
    *,
    budget_usd: float,
    task_type: str,
    size_preference: Literal["auto", "tiny", "small", "medium"],
) -> list[SLMCandidate]:
    """Select an ordered shortlist of candidate SLMs appropriate for budget and task complexity."""
    if size_preference == "tiny":
        ids = [
            "Qwen/Qwen2.5-0.5B-Instruct",
            "meta-llama/Llama-3.2-1B-Instruct",
            "Qwen/Qwen2.5-1.5B-Instruct",
        ]
    elif size_preference == "small":
        ids = [
            "Qwen/Qwen2.5-1.5B-Instruct",
            "Qwen/Qwen2.5-3B-Instruct",
            "meta-llama/Llama-3.2-3B-Instruct",
        ]
    elif size_preference == "medium":
        ids = [
            "Qwen/Qwen2.5-3B-Instruct",
            "Qwen/Qwen2.5-7B-Instruct",
            "mistralai/Mistral-7B-Instruct-v0.3",
        ]
    else:
        # Auto mode adapts SLM capacity to both budget and task complexity
        complex_task = task_type in {"code", "extraction", "qa", "domain_chat"}
        if budget_usd < 8.0:
            ids = [
                "Qwen/Qwen2.5-0.5B-Instruct",
                "Qwen/Qwen2.5-1.5B-Instruct",
            ]
        elif budget_usd < 25.0:
            ids = (
                [
                    "Qwen/Qwen2.5-1.5B-Instruct",
                    "Qwen/Qwen2.5-3B-Instruct",
                ]
                if complex_task
                else [
                    "Qwen/Qwen2.5-0.5B-Instruct",
                    "Qwen/Qwen2.5-1.5B-Instruct",
                    "Qwen/Qwen2.5-3B-Instruct",
                ]
            )
        elif budget_usd < 75.0:
            ids = [
                "Qwen/Qwen2.5-1.5B-Instruct",
                "Qwen/Qwen2.5-3B-Instruct",
                "Qwen/Qwen2.5-7B-Instruct",
            ]
        else:
            ids = [
                "Qwen/Qwen2.5-3B-Instruct",
                "meta-llama/Llama-3.2-3B-Instruct",
                "Qwen/Qwen2.5-7B-Instruct",
            ]

    resolved = [SLM_BY_ID[mid] for mid in ids if mid in SLM_BY_ID]
    return resolved or SLM_CATALOG[:2]


def _pick_gpus(budget_usd: float, max_params_b: float) -> tuple[VerdaGPUSpec, VerdaGPUSpec]:
    """Choose (exploration_gpu, final_gpu) from real Verda Cloud GPU tiers."""
    if budget_usd < 12.0:
        explore_gpu = VERDA_GPU_CATALOG["RTX6000ADA"]
        final_gpu = VERDA_GPU_CATALOG["RTX6000ADA"]
    elif budget_usd < 45.0:
        explore_gpu = VERDA_GPU_CATALOG["RTX6000ADA"]
        final_gpu = (
            VERDA_GPU_CATALOG["A100"] if max_params_b >= 7.0 else VERDA_GPU_CATALOG["L40S"]
        )
    elif budget_usd < 120.0:
        explore_gpu = VERDA_GPU_CATALOG["L40S"]
        final_gpu = VERDA_GPU_CATALOG["A100"]
    else:
        explore_gpu = VERDA_GPU_CATALOG["A100"]
        final_gpu = VERDA_GPU_CATALOG["H100"]
    return explore_gpu, final_gpu


class BudgetPlanner:
    """Computes an optimal Exploration vs. Exploitation budget plan on Verda GPUs."""

    @staticmethod
    def build_plan(
        *,
        budget_usd: float,
        task_spec: TaskSpec,
        size_preference: Literal["auto", "tiny", "small", "medium"] = "auto",
        has_seed_data: bool = False,
    ) -> BudgetPlan:
        total = round(max(2.0, min(budget_usd, 500.0)), 2)

        # Data curation cost scales gently (Keenable + teacher LLM synthesis)
        data_ratio = 0.06 if has_seed_data else 0.10
        data_usd = round(min(max(0.25, total * data_ratio), 12.0), 2)

        # Safety reserve so we NEVER breach the user's dollar cap
        reserve_usd = round(max(0.20, total * 0.07), 2)
        gpu_pool = round(max(1.2, total - data_usd - reserve_usd), 2)

        # Exploration vs. Exploitation split:
        # Tight budgets -> favor Exploitation (30% explore / 70% final)
        # Standard budgets -> balanced (36% explore / 64% final)
        # Large budgets -> deeper exploration across 3 trials (40% explore / 60% final)
        if total < 10.0:
            explore_share = 0.32
            num_trials = 2
        elif total < 45.0:
            explore_share = 0.36
            num_trials = 2
        else:
            explore_share = 0.40
            num_trials = 3

        exploration_usd = round(gpu_pool * explore_share, 2)
        final_training_usd = round(gpu_pool - exploration_usd, 2)

        candidates = _select_candidate_models(
            budget_usd=total,
            task_type=task_spec.task_type,
            size_preference=size_preference,
        )[:num_trials]
        max_params = max(c.params_b for c in candidates)
        explore_gpu, final_gpu = _pick_gpus(total, max_params)

        per_trial_budget = round(exploration_usd / max(1, len(candidates)), 2)
        planned_trials: list[PlannedTrialSpec] = []
        hypotheses = [
            "Fast baseline QLoRA pilot (r=16, lr=2e-4) to measure domain learnability and schema adherence.",
            "Higher-capacity SLM or deeper LoRA rank (r=32, lr=1.5e-4) to reduce complex edge-case errors.",
            "Alternative architecture sweep with cosine warmup to validate generalization ceiling.",
        ]

        for idx, candidate in enumerate(candidates, start=1):
            # Exploration uses Verda Spot GPUs (~45% savings!) for maximum trial count per dollar
            rate = explore_gpu.spot_hourly_usd
            est_cost = round(min(per_trial_budget, max(0.35, per_trial_budget * 0.92)), 2)
            est_sec = int(max(180, round((est_cost / rate) * 3600)))
            planned_trials.append(
                PlannedTrialSpec(
                    trial_number=idx,
                    model_id=candidate.model_id,
                    model_params_b=candidate.params_b,
                    gpu_type=explore_gpu.code,
                    gpu_hourly_usd=rate,
                    is_spot=True,
                    estimated_cost_usd=est_cost,
                    estimated_duration_sec=est_sec,
                    hypothesis=hypotheses[min(idx - 1, len(hypotheses) - 1)],
                )
            )

        exploration_pct = round((exploration_usd / total) * 100, 1)
        exploitation_pct = round((final_training_usd / total) * 100, 1)

        rationale = (
            f"Allocated ${exploration_usd:.2f} ({exploration_pct:.0f}%) to {len(planned_trials)} fast "
            f"Verda Spot {explore_gpu.code} exploration pilots (${explore_gpu.spot_hourly_usd:.2f}/hr) "
            f"to benchmark {', '.join(c.short_name for c in candidates)} and diagnose validation errors, "
            f"reserving ${final_training_usd:.2f} ({exploitation_pct:.0f}%) for the dedicated On-Demand "
            f"Verda {final_gpu.code} final training run (${final_gpu.hourly_usd:.2f}/hr), "
            f"${data_usd:.2f} for Keenable data curation, and ${reserve_usd:.2f} as a hard-cap safety reserve."
        )

        return BudgetPlan(
            total_budget_usd=total,
            data_curation_usd=data_usd,
            exploration_usd=exploration_usd,
            final_training_usd=final_training_usd,
            reserve_usd=reserve_usd,
            exploration_pct=exploration_pct,
            exploitation_pct=exploitation_pct,
            planned_exploration_trials=len(planned_trials),
            recommended_gpu=explore_gpu.code,
            final_gpu=final_gpu.code,
            rationale=rationale,
            planned_trials=planned_trials,
            spent_usd=0.0,
            remaining_usd=total,
            ledger=[],
        )


class BudgetLedger:
    """Enforces the user's hard dollar cap across every stage of the autonomous loop."""

    def __init__(self, plan: BudgetPlan) -> None:
        self.plan = plan

    @property
    def spent(self) -> float:
        return round(self.plan.spent_usd, 4)

    @property
    def remaining(self) -> float:
        return round(max(0.0, self.plan.total_budget_usd - self.plan.spent_usd), 4)

    def can_afford(self, cost_usd: float) -> bool:
        return (self.plan.spent_usd + max(0.0, cost_usd)) <= self.plan.total_budget_usd + 1e-6

    def cap_cost(self, desired_cost_usd: float, *, leave_reserve: float = 0.0) -> float:
        """Clamp a planned step cost so total spend never exceeds the user's budget."""
        available = max(0.0, self.remaining - leave_reserve)
        return round(min(max(0.0, desired_cost_usd), available), 2)

    def record(
        self,
        *,
        phase: Literal["data_curation", "exploration", "final_training", "evaluation", "deployment"],
        description: str,
        cost_usd: float,
        gpu_type: str | None = None,
        duration_sec: float | None = None,
    ) -> BudgetEntry:
        clamped = round(min(max(0.0, cost_usd), self.remaining), 2)
        entry = BudgetEntry(
            phase=phase,
            description=description,
            cost_usd=clamped,
            gpu_type=gpu_type,
            duration_sec=duration_sec,
        )
        self.plan.ledger.append(entry)
        self.plan.spent_usd = round(self.plan.spent_usd + clamped, 2)
        self.plan.remaining_usd = round(
            max(0.0, self.plan.total_budget_usd - self.plan.spent_usd), 2
        )
        return entry
