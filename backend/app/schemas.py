"""Pydantic schemas for LiveVerify API requests, evidence, verdicts, and reports."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, HttpUrl, field_validator


class ClaimCategory(str, Enum):
    PRICE_SALE = "price_sale"
    URGENCY_SCARCITY = "urgency_scarcity"
    TERMS_POLICY = "terms_policy"
    PRODUCT_FEATURE = "product_feature"
    PRODUCT_METRIC = "product_metric"
    POLITICAL = "political"
    NEWS_FACT = "news_fact"
    OTHER = "other"


class ClaimImportance(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Verdict(str, Enum):
    VERIFIED = "verified"
    MOSTLY_TRUE = "mostly_true"
    MIXED = "mixed"
    MISLEADING = "misleading"
    FALSE = "false"
    CHANGED_SILENTLY = "changed_silently"
    UNVERIFIED = "unverified"


class EvidenceStance(str, Enum):
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    CONTEXT = "context"


class OverallStatus(str, Enum):
    ALL_VERIFIED = "all_verified"
    ISSUES_FOUND = "issues_found"
    SILENT_CHANGES = "silent_changes"
    MIXED = "mixed"
    NO_CLAIMS = "no_claims"


class HistoryProvider(str, Enum):
    KEENABLE_TIME_MACHINE = "keenable_time_machine"
    WAYBACK_FALLBACK = "wayback_fallback"
    KEENABLE_QUERY_TIME = "keenable_query_time"
    NONE = "none"


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------


class VerifyPageRequest(BaseModel):
    """Request to extract and fact-check claims on a webpage."""

    url: str = Field(..., description="Target webpage URL (http:// or https://).")
    raw_content: str | None = Field(
        default=None,
        description="Optional pre-extracted page text/HTML (e.g. from a browser extension).",
    )
    page_title: str | None = Field(
        default=None,
        description="Optional page title when raw_content is supplied.",
    )
    focus_categories: list[ClaimCategory] | None = Field(
        default=None,
        description="Optional subset of claim categories to prioritize.",
    )
    max_claims: int = Field(default=8, ge=1, le=25)
    check_history: bool = Field(
        default=True,
        description="Check past snapshots of the target URL via Time Machine / archive.",
    )
    history_months: int = Field(
        default=12,
        ge=1,
        le=60,
        description="How many months back to inspect historical snapshots.",
    )
    max_snapshots: int = Field(
        default=4,
        ge=1,
        le=8,
        description="Maximum number of past website snapshots to fetch and compare.",
    )
    check_external_web: bool = Field(
        default=True,
        description="Cross-check claims against independent external pages via Keenable Search.",
    )
    search_mode: Literal["realtime", "pro"] = Field(
        default="realtime",
        description="Keenable search mode: 'realtime' (<250ms) or 'pro' (deeper ranking).",
    )
    render_js: Literal["auto", "always", "never"] = Field(
        default="auto",
        description="JS rendering mode for dynamic storefronts/SPAs ('auto' falls back to headless browser if fetch text is sparse).",
    )
    llm_provider: Literal["auto", "anthropic", "verda", "heuristic"] | None = Field(
        default=None,
        description="Optional per-request LLM provider override.",
    )
    creem_credit_account_id: str | None = Field(
        default=None,
        description="Optional CREEM Customer Credits account ID to meter usage.",
    )

    @field_validator("url")
    @classmethod
    def normalize_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("url must not be empty")
        if not cleaned.startswith(("http://", "https://")):
            cleaned = f"https://{cleaned}"
        # Validate structure via HttpUrl
        HttpUrl(cleaned)
        return cleaned


class VerifySingleClaimRequest(BaseModel):
    """Fast single-claim verification request (e.g. highlighted text or live quote)."""

    claim: str = Field(..., min_length=5, max_length=2000)
    source_url: str | None = Field(
        default=None,
        description="Optional URL where the claim appeared (enables historical comparison & domain exclusion).",
    )
    category: ClaimCategory | None = Field(default=None)
    check_history: bool = Field(default=True)
    history_months: int = Field(default=12, ge=1, le=60)
    search_mode: Literal["realtime", "pro"] = Field(default="realtime")
    llm_provider: Literal["auto", "anthropic", "verda", "heuristic"] | None = Field(default=None)

    @field_validator("source_url")
    @classmethod
    def normalize_source_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        cleaned = value.strip()
        if not cleaned.startswith(("http://", "https://")):
            cleaned = f"https://{cleaned}"
        HttpUrl(cleaned)
        return cleaned


# ---------------------------------------------------------------------------
# Intermediate & Report Models
# ---------------------------------------------------------------------------


class ExtractedClaim(BaseModel):
    id: str
    category: ClaimCategory
    claim_type_detail: str | None = Field(
        default=None,
        description="Specific claim subtype (e.g. 'anchor_discount', 'perpetual_urgency', 'refund_policy', 'tier_feature_limit', 'rating_social_proof', 'certification').",
    )
    quote: str = Field(..., description="Exact or near-exact quote from the page.")
    normalized_claim: str = Field(..., description="Standalone verifiable statement.")
    verifiable_numbers: list[str] = Field(
        default_factory=list,
        description="Concrete numbers, prices, percentages, durations, or dates contained in the claim.",
    )
    what_would_disprove_it: str | None = Field(
        default=None,
        description="Concrete falsification test describing what historical or external evidence would refute this claim.",
    )
    importance: ClaimImportance = ClaimImportance.MEDIUM
    needs_history_check: bool = True
    needs_cross_web_check: bool = True
    search_queries: list[str] = Field(default_factory=list)


class EvidenceItem(BaseModel):
    source_type: Literal["historical_snapshot", "external_web"]
    title: str
    url: str
    snippet: str
    published_at: str | None = None
    acquired_at: str | None = None
    stance: EvidenceStance = EvidenceStance.CONTEXT


class HistoricalSnapshotSummary(BaseModel):
    acquired_at: str
    url: str
    title: str | None = None
    provider: HistoryProvider
    total_chars: int = 0
    excerpt: str = ""
    notable_changes: list[str] = Field(default_factory=list)


class ClaimVerificationResult(BaseModel):
    claim: ExtractedClaim
    verdict: Verdict
    confidence: float = Field(..., ge=0.0, le=1.0)
    summary: str
    historical_finding: str | None = None
    external_finding: str | None = None
    price_or_policy_delta: str | None = Field(
        default=None,
        description="Specific before -> after delta when a price, discount, or policy changed.",
    )
    evidence: list[EvidenceItem] = Field(default_factory=list)
    latency_ms: int = 0


class PipelineMetrics(BaseModel):
    total_latency_ms: int = 0
    fetch_ms: int = 0
    extraction_ms: int = 0
    history_ms: int = 0
    verification_ms: int = 0
    keenable_search_calls: int = 0
    keenable_fetch_calls: int = 0
    keenable_time_machine_calls: int = 0
    llm_provider: str = "heuristic"
    llm_model: str = "heuristic-v1"
    history_provider: HistoryProvider = HistoryProvider.NONE
    creem_credits_charged: int = 0


class VerificationReport(BaseModel):
    report_id: str
    url: str
    domain: str
    page_title: str
    checked_at: datetime
    overall_status: OverallStatus
    status_headline: str = Field(
        ...,
        description="Direct plain-language verdict summary (e.g. 'All 4 claims verified' or '2 misleading/false claims detected').",
    )
    verified_count: int = 0
    flagged_count: int = 0
    silent_change_count: int = 0
    executive_summary: str
    verdict_counts: dict[str, int] = Field(default_factory=dict)
    category_counts: dict[str, int] = Field(default_factory=dict)
    historical_timeline: list[HistoricalSnapshotSummary] = Field(default_factory=list)
    claims: list[ClaimVerificationResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    metrics: PipelineMetrics = Field(default_factory=PipelineMetrics)


class ReportListItem(BaseModel):
    report_id: str
    url: str
    domain: str
    page_title: str
    checked_at: datetime
    overall_status: OverallStatus
    status_headline: str
    claim_count: int
    flagged_count: int
    executive_summary: str


class ProviderStatus(BaseModel):
    app_name: str
    keenable_mode: Literal["keyed", "keyless"]
    keenable_time_machine_configured: bool
    wayback_fallback_enabled: bool
    active_llm_provider: str
    fast_model: str
    strong_model: str
    creem_enabled: bool
    creem_test_mode: bool


# ---------------------------------------------------------------------------
# Billing / CREEM Models
# ---------------------------------------------------------------------------


class CreateCheckoutRequest(BaseModel):
    product_id: str | None = None
    customer_email: str | None = None
    success_url: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class CreateCreditAccountRequest(BaseModel):
    customer_id: str
    name: str = "liveverify_credits"
    unit_label: str = "verifications"
    initial_credits: int = Field(default=10, ge=0)
