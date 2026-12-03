"""Pydantic v2 request, pipeline, report, and deployment schemas for VerdaForge."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# -----------------------------------------------------------------------------
# Request Models
# -----------------------------------------------------------------------------


class CreateRunRequest(BaseModel):
    prompt: str = Field(
        ...,
        min_length=10,
        max_length=4000,
        description="Natural-language description of the SLM use case to fine-tune.",
    )
    budget_usd: float = Field(
        default=20.0,
        ge=2.0,
        le=500.0,
        description="Hard USD budget cap covering data curation, exploration, and final fine-tuning.",
    )
    seed_data: str | None = Field(
        default=None,
        max_length=500_000,
        description="Optional user-provided training examples (JSONL, JSON array, or CSV).",
    )
    seed_data_format: Literal["auto", "jsonl", "json", "csv"] = "auto"
    size_preference: Literal["auto", "tiny", "small", "medium"] = Field(
        default="auto",
        description="Optional SLM parameter class preference: tiny (<=1.5B), small (1.5B-3B), medium (7B).",
    )
    execution_mode: Literal["auto", "live", "sandbox"] = Field(
        default="auto",
        description="Verda execution mode: auto uses live Verda Cloud when credentials exist, else sandbox.",
    )
    location_code: str = Field(default="FIN-01", max_length=24)
    llm_provider: Literal["auto", "anthropic", "verda", "heuristic"] | None = None

    @field_validator("prompt")
    @classmethod
    def strip_prompt(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 10:
            raise ValueError("Please provide at least 10 characters describing your SLM use case.")
        return cleaned


class PlanPreviewRequest(BaseModel):
    prompt: str = Field(..., min_length=10, max_length=4000)
    budget_usd: float = Field(default=20.0, ge=2.0, le=500.0)
    size_preference: Literal["auto", "tiny", "small", "medium"] = "auto"
    has_seed_data: bool = False
    seed_sample_count: int = Field(default=0, ge=0)


class DeployRequest(BaseModel):
    deployment_name: str | None = Field(default=None, max_length=64)
    min_replicas: int = Field(default=0, ge=0, le=4)
    max_replicas: int = Field(default=2, ge=1, le=10)
    is_spot: bool = False
    gpu_override: str | None = None


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatCompletionRequest(BaseModel):
    model: str | None = None
    messages: list[ChatMessage] = Field(..., min_length=1)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(default=512, ge=1, le=4096)


# -----------------------------------------------------------------------------
# Domain & Planning Models
# -----------------------------------------------------------------------------


class TaskSpec(BaseModel):
    title: str
    slug: str
    task_type: Literal[
        "classification",
        "extraction",
        "qa",
        "code",
        "summarization",
        "instruction",
        "domain_chat",
    ]
    domain: str
    system_prompt: str
    output_format: Literal["json", "text", "label", "markdown", "code"] = "text"
    eval_metric: str = "accuracy"
    search_queries: list[str] = Field(default_factory=list)
    hf_queries: list[str] = Field(default_factory=list)
    success_criteria: str = ""
    target_labels: list[str] = Field(default_factory=list)


class BudgetEntry(BaseModel):
    timestamp: str = Field(default_factory=utc_now_iso)
    phase: Literal["data_curation", "exploration", "final_training", "evaluation", "deployment"]
    description: str
    cost_usd: float = Field(ge=0.0)
    gpu_type: str | None = None
    duration_sec: float | None = None


class PlannedTrialSpec(BaseModel):
    trial_number: int
    model_id: str
    model_params_b: float
    gpu_type: str
    gpu_hourly_usd: float
    is_spot: bool
    estimated_cost_usd: float
    estimated_duration_sec: int
    hypothesis: str


class BudgetPlan(BaseModel):
    total_budget_usd: float
    data_curation_usd: float
    exploration_usd: float
    final_training_usd: float
    reserve_usd: float
    exploration_pct: float
    exploitation_pct: float
    planned_exploration_trials: int
    recommended_gpu: str
    final_gpu: str
    rationale: str
    planned_trials: list[PlannedTrialSpec] = Field(default_factory=list)
    spent_usd: float = 0.0
    remaining_usd: float = 0.0
    ledger: list[BudgetEntry] = Field(default_factory=list)


# -----------------------------------------------------------------------------
# Dataset Curation & Enrichment Models
# -----------------------------------------------------------------------------


class CuratedSource(BaseModel):
    title: str
    url: str
    snippet: str = ""
    chars_fetched: int = 0
    provider: Literal["keenable", "huggingface"] = "keenable"


class HFDatasetRef(BaseModel):
    dataset_id: str
    downloads: int = 0
    likes: int = 0
    tags: list[str] = Field(default_factory=list)
    url: str


class DatasetSample(BaseModel):
    id: str
    system: str
    user: str
    assistant: str
    source: Literal[
        "user_seed",
        "keenable_curated",
        "keenable_enriched",
        "hf_reference",
        "hard_negative_patch",
    ]
    source_url: str | None = None
    split: Literal["train", "val"] = "train"


class DatasetSummary(BaseModel):
    total_samples: int
    train_count: int
    val_count: int
    user_seed_count: int = 0
    keenable_count: int = 0
    patch_count: int = 0
    enrichment_mode: Literal["curated_from_scratch", "seed_enriched"]
    keenable_sources: list[CuratedSource] = Field(default_factory=list)
    hf_datasets: list[HFDatasetRef] = Field(default_factory=list)
    enrichment_notes: str = ""
    preview_samples: list[DatasetSample] = Field(default_factory=list)


# -----------------------------------------------------------------------------
# Training, Evaluation & Autonomous Modification Models
# -----------------------------------------------------------------------------


class Hyperparams(BaseModel):
    lora_r: int = 16
    lora_alpha: int = 32
    lora_dropout: float = 0.05
    learning_rate: float = 2e-4
    epochs: int = 2
    batch_size: int = 4
    grad_accum_steps: int = 4
    max_seq_len: int = 2048
    warmup_ratio: float = 0.05
    weight_decay: float = 0.01
    quantization: Literal["4bit-nf4", "bf16"] = "4bit-nf4"
    lr_scheduler: str = "cosine"


class LossPoint(BaseModel):
    step: int
    epoch: float
    train_loss: float
    eval_loss: float
    eval_accuracy: float


class SamplePrediction(BaseModel):
    sample_id: str
    input_text: str
    expected_output: str
    base_model_output: str
    finetuned_output: str
    correct_base: bool
    correct_finetuned: bool


class TrialEvaluation(BaseModel):
    accuracy: float = Field(ge=0.0, le=1.0)
    f1_score: float = Field(ge=0.0, le=1.0)
    format_compliance: float = Field(ge=0.0, le=1.0)
    eval_loss: float = Field(ge=0.0)
    tokens_per_sec: float = Field(ge=0.0)
    baseline_accuracy: float = Field(ge=0.0, le=1.0)
    gain_over_baseline: float
    failure_modes: list[str] = Field(default_factory=list)
    sample_predictions: list[SamplePrediction] = Field(default_factory=list)


class AgentModification(BaseModel):
    decision: Literal[
        "adjust_hyperparams",
        "upgrade_model",
        "enrich_hard_examples",
        "promote_to_final",
    ]
    reasoning: str
    changes: dict[str, Any] = Field(default_factory=dict)
    new_hard_examples_added: int = 0


class TrainingTrial(BaseModel):
    trial_id: str
    phase: Literal["exploration", "final"]
    trial_number: int
    model_id: str
    model_params_b: float
    gpu_type: str
    gpu_hourly_usd: float
    is_spot: bool
    verda_job_id: str
    execution_mode: Literal["live", "sandbox"]
    hyperparams: Hyperparams
    dataset_size: int
    duration_sec: float
    cost_usd: float
    loss_curve: list[LossPoint] = Field(default_factory=list)
    evaluation: TrialEvaluation
    modification: AgentModification | None = None
    status: Literal["running", "completed", "failed"] = "completed"


# -----------------------------------------------------------------------------
# Verda Deployment & Full Run Record
# -----------------------------------------------------------------------------


class VerdaDeployment(BaseModel):
    deployment_id: str
    run_id: str
    deployment_name: str
    model_name: str
    base_model_id: str
    status: Literal["deploying", "healthy", "stopped", "error"] = "healthy"
    execution_mode: Literal["live", "sandbox"]
    gpu_type: str
    gpu_hourly_usd: float
    min_replicas: int = 0
    max_replicas: int = 2
    is_spot: bool = False
    endpoint_url: str
    chat_completions_url: str
    api_key: str
    verda_console_url: str
    verda_container_payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)


class FineTuneRun(BaseModel):
    run_id: str
    status: Literal["running", "completed", "failed"] = "completed"
    created_at: str = Field(default_factory=utc_now_iso)
    completed_at: str | None = None
    execution_mode: Literal["live", "sandbox"] = "sandbox"
    llm_provider: str = "heuristic"
    request: CreateRunRequest
    task_spec: TaskSpec
    budget: BudgetPlan
    dataset: DatasetSummary
    trials: list[TrainingTrial] = Field(default_factory=list)
    winning_trial_id: str | None = None
    final_trial: TrainingTrial | None = None
    artifact_ready: bool = False
    artifact_files: list[str] = Field(default_factory=list)
    artifact_size_bytes: int = 0
    deployment: VerdaDeployment | None = None
    executive_summary: str = ""


class RunListItem(BaseModel):
    run_id: str
    title: str
    domain: str
    status: str
    budget_usd: float
    spent_usd: float
    final_model_id: str | None = None
    final_accuracy: float | None = None
    deployed: bool = False
    created_at: str
