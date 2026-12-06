"""Pydantic models of requests, sessions, plans, runs, telemetry and billing."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, computed_field, field_validator


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# -----------------------------------------------------------------------------
# Step 1: Hybrid Intake, Usage Profile, Sample I/O Confirmation & 3 Options
# -----------------------------------------------------------------------------


class UsageProfile(BaseModel):
    inference_budget_usd_per_month: float | None = Field(default=None, ge=0)
    requests_per_day: int = Field(default=5000, ge=10, le=50_000_000)
    request_shape: Literal["short_text", "structured_json", "long_document", "code_sql"] = (
        "structured_json"
    )
    avg_input_tokens: int = Field(default=350, ge=20, le=16000)
    avg_output_tokens: int = Field(default=150, ge=10, le=4096)
    latency_target_ms: int = Field(default=800, ge=50, le=30000)
    own_compute_notes: str = Field(default="None — host on Verda", max_length=300)


class CreateSessionRequest(BaseModel):
    prompt: str = Field(..., min_length=10, max_length=4000)
    budget_usd: float = Field(default=150.0, ge=3.0, le=1000.0)
    usage: UsageProfile = Field(default_factory=UsageProfile)
    seed_data: str | None = Field(default=None, max_length=1_000_000)
    seed_data_format: Literal["auto", "jsonl", "json", "csv"] = "auto"
    location_code: str = Field(default="FIN-01", max_length=24)

    @field_validator("prompt")
    @classmethod
    def strip_prompt(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 10:
            raise ValueError("Please describe your SLM use case in at least 10 characters.")
        return cleaned


class SessionChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=3000)
    confirm_io: bool = False


class EditedSampleIO(BaseModel):
    input_text: str = Field(..., min_length=1, max_length=8000)
    output_text: str = Field(..., min_length=1, max_length=8000)


class UpdateSampleIORequest(BaseModel):
    """Sample Input -> Output pairs edited by the user; replaces the session's pairs as written."""

    pairs: list[EditedSampleIO] = Field(..., min_length=1, max_length=8)


class SessionCheckoutRequest(BaseModel):
    option_id: Literal["lean", "balanced", "max_accuracy"]
    customer_email: str | None = Field(default=None, max_length=180)
    use_test_sandbox: Literal[True] = True
    delivery_mode: Literal["download", "hosted"] | None = None
    include_monthly_subscription: bool = False


class CreateSubscriptionRequest(BaseModel):
    option_id: Literal["lean", "balanced", "max_accuracy"] | None = None
    customer_email: str | None = Field(default=None, max_length=180)
    use_test_sandbox: Literal[True] = True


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
# Domain Spec, Seed Audit, Sample I/O & Priced Options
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
    target_accuracy: float = Field(default=0.88, ge=0.5, le=0.99)


class SeedAudit(BaseModel):
    total_rows: int = 0
    clean_rows: int = 0
    duplicate_rows: int = 0
    json_valid_pct: float = 100.0
    is_sufficient: bool = False
    sufficient_threshold: int = 50
    detected_format: str = "none"
    quality_summary: str = "No seed dataset provided."


class SampleIOPair(BaseModel):
    id: str
    input_text: str
    output_text: str
    rationale: str = ""


class Hyperparams(BaseModel):
    lora_r: int = 16
    lora_alpha: int = 32
    lora_dropout: float = 0.05
    learning_rate: float = 2e-4
    epochs: int = 3
    batch_size: int = 4
    grad_accum_steps: int = 4
    max_seq_len: int = 2048
    warmup_ratio: float = 0.06
    weight_decay: float = 0.01
    quantization: Literal["4bit-nf4", "bf16"] = "4bit-nf4"
    lr_scheduler: str = "cosine"
    eval_steps: int = 10


class AccountSplitAllocation(BaseModel):
    verda_account: str = "settlements@verda.com"
    verda_amount_usd: float = 0.0
    verda_pct: int = 0
    boat_account: str = "settlements@boat.dev"
    boat_amount_usd: float = 0.0
    boat_pct: int = 0
    us_account: str = "VerdaForge (Merchant)"
    us_amount_usd: float = 0.0
    us_pct: int = 100
    creem_fee_usd: float = 0.0
    creem_split_fee_usd: float = 0.0
    creem_split_id: str | None = None


class PricingBreakdown(BaseModel):
    verda_training_usd: float
    keenable_data_usd: float
    kimi_agent_usd: float
    boat_hosting_usd: float = 0.25
    base_cogs_usd: float
    platform_margin_pct: float = 35.0
    platform_margin_usd: float
    creem_fee_usd: float
    creem_split_fee_usd: float = 0.0
    fixed_customer_price_usd: float
    estimated_monthly_inference_usd: float
    monthly_subscription_price_usd: float = 0.0
    monthly_inference_notes: str = ""
    upfront_split: AccountSplitAllocation | None = None
    monthly_split: AccountSplitAllocation | None = None


class PlanOption(BaseModel):
    @computed_field
    @property
    def request_price_usd(self) -> float:
        from momentum.clients.hosting_catalog import TIERS

        return float(TIERS[self.option_id][2])

    target_dataset_examples: int = Field(default=96, ge=60, le=120)
    max_device_batch_size: Literal[4, 8] = 8
    option_id: Literal["lean", "balanced", "max_accuracy"]
    label: str
    recommended: bool = False
    model_id: str
    model_params_b: float
    training_gpu: str
    training_gpu_instance_type: str
    use_spot_for_pilot: bool = True
    serving_gpu: str
    pilot_runs: int = 1
    estimated_duration_minutes: int
    data_strategy: str
    expected_accuracy_range: str
    tradeoffs: str
    pricing: PricingBreakdown
    hyperparams: Hyperparams


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    timestamp: str = Field(default_factory=utc_now_iso)


class PlanningSession(BaseModel):
    session_id: str
    status: Literal[
        "interviewing",
        "awaiting_io_confirmation",
        "options_ready",
        "checkout_pending",
        "paid",
        "training",
        "completed",
    ] = "awaiting_io_confirmation"
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    request: CreateSessionRequest
    task_spec: TaskSpec
    seed_audit: SeedAudit
    clarifying_questions: list[str] = Field(default_factory=list)
    sample_io_pairs: list[SampleIOPair] = Field(default_factory=list)
    io_confirmed: bool = False
    messages: list[ChatTurn] = Field(default_factory=list)
    options: list[PlanOption] = Field(default_factory=list)
    selected_option_id: Literal["lean", "balanced", "max_accuracy"] | None = None
    checkout_id: str | None = None
    checkout_url: str | None = None
    checkout_product_id: str | None = None
    checkout_status: Literal["none", "pending", "completed", "expired"] = "none"
    creem_mode: str | None = None
    creem_split_id: str | None = None
    subscription_checkout_id: str | None = None
    subscription_checkout_url: str | None = None
    subscription_product_id: str | None = None
    subscription_id: str | None = None
    subscription_status: Literal["none", "pending", "active", "canceled", "expired"] = "none"
    delivery_mode: Literal["download", "hosted"] | None = None
    hosting_customer_id: str | None = None
    subscription_creem_mode: str | None = None
    subscription_request_limit: int | None = None
    subscription_monthly_usd: float = 0.0
    subscription_split_id: str | None = None
    run_id: str | None = None


# -----------------------------------------------------------------------------
# Step 2: Strict Real-Data Curation & Provenance
# -----------------------------------------------------------------------------


class CuratedSource(BaseModel):
    title: str
    url: str
    snippet: str = ""
    chars_fetched: int = 0
    provider: Literal["keenable", "huggingface"] = "keenable"


class HFDatasetRef(BaseModel):
    license: str | None = None
    dataset_id: str
    downloads: int = 0
    likes: int = 0
    tags: list[str] = Field(default_factory=list)
    url: str


class DatasetSample(BaseModel):
    source_excerpt: str | None = None
    license: str | None = None
    id: str
    system: str
    user: str
    assistant: str
    source: Literal[
        "user_seed",
        "keenable_real",
        "hf_real",
        "synthetic_fallback",
    ]
    source_url: str | None = None
    split: Literal["train", "val"] = "train"


class DataProvenance(BaseModel):
    user_seed_count: int = 0
    keenable_real_count: int = 0
    hf_real_count: int = 0
    synthetic_count: int = 0
    user_real_pct: float = 0.0
    external_real_pct: float = 0.0
    synthetic_pct: float = 0.0
    skipped_keenable: bool = False
    policy_note: str = ""


class DatasetSummary(BaseModel):
    rejected_rows: dict[str, int] = Field(default_factory=dict)
    source_failures: list[str] = Field(default_factory=list)
    total_samples: int
    train_count: int
    val_count: int
    provenance: DataProvenance
    keenable_sources: list[CuratedSource] = Field(default_factory=list)
    hf_datasets: list[HFDatasetRef] = Field(default_factory=list)
    preview_samples: list[DatasetSample] = Field(default_factory=list)


# -----------------------------------------------------------------------------
# Step 3: Live Verda GPU Telemetry, Early Stopping & Retraining
# -----------------------------------------------------------------------------


class ProgressUpdate(BaseModel):
    run_id: str = ""
    revision: int = 0
    state: str = "queued"
    stage_number: int = 1
    stage_count: int = 6
    heartbeat: str = Field(default_factory=utc_now_iso)
    error: str | None = None
    stage: Literal[
        "data_curation",
        "gpu_provisioning",
        "training",
        "evaluating",
        "packaging",
        "completed",
        "failed",
    ]
    status_text: str
    progress_pct: float = Field(ge=0.0, le=100.0)
    eta_seconds: int = Field(ge=0)
    elapsed_seconds: int = Field(default=0, ge=0)


class LiveTelemetryPayload(BaseModel):
    base_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")
    step: int = Field(ge=0)
    total_steps: int = Field(ge=1)
    epoch: float = Field(ge=0.0)
    total_epochs: float = Field(ge=0.1)
    train_loss: float | None = None
    eval_loss: float | None = None
    eval_accuracy: float | None = None
    format_compliance: float | None = None
    elapsed_gpu_seconds: float = Field(ge=0.0)
    accrued_verda_usd: float = Field(ge=0.0)
    eta_seconds: int = Field(ge=0)
    gpu_utilization_pct: float | None = None
    device_batch_size: int | None = Field(default=None, ge=1)
    peak_gpu_memory_pct: float | None = Field(default=None, ge=0, le=100)
    phase: Literal["pilot", "final", "retrain"] = "final"
    status: Literal["booting", "training", "evaluating", "completed", "stopped_early", "failed"] = (
        "training"
    )
    message: str = ""


class EarlyStopDirective(BaseModel):
    action: Literal["continue", "stop_early_success", "stop_early_retrain", "stop_budget_cap"]
    reasoning: str
    new_hyperparams: Hyperparams | None = None


class LossPoint(BaseModel):
    step: int
    epoch: float
    train_loss: float
    eval_loss: float
    eval_accuracy: float
    timestamp: str = Field(default_factory=utc_now_iso)


class KimiDecisionLog(BaseModel):
    timestamp: str = Field(default_factory=utc_now_iso)
    stage: str
    action: str
    reasoning: str


class TrainingAttempt(BaseModel):
    device_batch_size: int | None = None
    peak_gpu_memory_pct: float | None = None
    attempt_number: int
    phase: Literal["pilot", "final", "retrain"]
    model_id: str
    gpu_code: str
    instance_type: str
    is_spot: bool
    verda_instance_id: str | None = None
    verda_script_id: str | None = None
    hyperparams: Hyperparams
    status: Literal["provisioning", "running", "completed", "stopped_early", "failed"] = (
        "provisioning"
    )
    stop_reason: str | None = None
    duration_sec: float = 0.0
    accrued_verda_usd: float = 0.0
    final_train_loss: float | None = None
    final_eval_loss: float | None = None
    final_eval_accuracy: float | None = None
    loss_curve: list[LossPoint] = Field(default_factory=list)


# -----------------------------------------------------------------------------
# Step 4: Managed Verda Deployment, Full Run Record & Internal Billing Ledger
# -----------------------------------------------------------------------------


class VerdaDeployment(BaseModel):
    deployment_id: str
    run_id: str
    deployment_name: str
    model_name: str
    base_model_id: str
    sfs_weights_path: str
    status: Literal["deploying", "healthy", "stopped", "error"] = "deploying"
    gpu_type: str
    gpu_hourly_usd: float
    min_replicas: int = 0
    max_replicas: int = 2
    is_spot: bool = False
    verda_container_url: str
    customer_endpoint_url: str
    chat_completions_url: str
    api_key: str
    verda_console_url: str | None = None
    error: str | None = None
    usage_billing_enabled: bool = False
    billing_unit: str = "replica-minute"
    verified_rate_usd: float | None = None
    verda_container_payload: dict[str, Any] = Field(default_factory=dict)
    created_at: str = Field(default_factory=utc_now_iso)


class BillingLedgerEntry(BaseModel):
    ledger_id: str
    session_id: str
    run_id: str | None = None
    option_label: str
    billing_type: Literal["onetime", "recurring_monthly"] = "onetime"
    creem_checkout_id: str
    creem_mode: str
    creem_split_id: str | None = None
    collected_customer_usd: float
    creem_fee_usd: float
    creem_split_fee_usd: float = 0.0
    quoted_verda_usd: float
    accrued_verda_usd: float = 0.0
    boat_usd: float = 0.0
    kimi_token_usd: float = 0.0
    keenable_usd: float = 0.0
    payout_verda_usd: float = 0.0
    payout_boat_usd: float = 0.0
    payout_us_usd: float = 0.0
    early_stop_savings_usd: float = 0.0
    net_profit_usd: float = 0.0
    verda_settlement_status: Literal["accrued", "settled"] = "accrued"
    created_at: str = Field(default_factory=utc_now_iso)


class MacExport(BaseModel):
    state: Literal["unsupported", "available", "queued", "exporting", "ready", "failed"] = (
        "unsupported"
    )
    compatibility: str = "Apple Silicon"
    size_bytes: int | None = None
    sha256: str | None = None
    url: str | None = None
    failure_reason: str | None = "No signed and notarized release approved for this model revision."


class FineTuneRun(BaseModel):
    verda_budget_limit_usd: float | None = None
    base_revision: str | None = None
    mac_export: MacExport = Field(default_factory=MacExport)
    run_id: str
    session_id: str
    worker_token: str
    status: Literal["queued", "curating", "provisioning", "training", "completed", "failed"] = (
        "queued"
    )
    created_at: str = Field(default_factory=utc_now_iso)
    completed_at: str | None = None
    error_message: str | None = None
    task_spec: TaskSpec
    selected_option: PlanOption
    sfs_output_dir: str
    progress: ProgressUpdate
    dataset: DatasetSummary | None = None
    attempts: list[TrainingAttempt] = Field(default_factory=list)
    kimi_decisions: list[KimiDecisionLog] = Field(default_factory=list)
    total_accrued_verda_usd: float = 0.0
    total_kimi_usd: float = 0.0
    early_stop_savings_usd: float = 0.0
    final_accuracy: float | None = None
    reused_warm_gpu: bool = False
    sfs_synced: bool = False
    artifact_ready: bool = False
    artifact_files: list[str] = Field(default_factory=list)
    artifact_size_bytes: int = 0
    deployment: VerdaDeployment | None = None


class RunListItem(BaseModel):
    run_id: str
    session_id: str
    title: str
    model_id: str
    status: str
    fixed_price_usd: float
    accrued_verda_usd: float
    final_accuracy: float | None = None
    deployed: bool = False
    created_at: str
