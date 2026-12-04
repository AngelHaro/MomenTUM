"""Application settings for VerdaForge (Neon-attempt) — Live Verda + Kimi + CREEM + Keenable."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Server & Public Callback URL (set to Boat public HTTPS URL when deployed)
    app_name: str = "VerdaForge"
    app_env: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000
    public_base_url: str = "http://localhost:8000"
    frontend_base_url: str = ""
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])
    database_path: str = "data/verdaforge.db"
    runs_dir: str = "data/runs"

    # Keenable Web Search & Fetch (live keyed via KEENABLE_API_KEY or live keyless /public)
    keenable_base_url: str = "https://api.keenable.ai"
    keenable_api_key: str = ""
    keenable_app_title: str = "VerdaForge"
    keenable_enable_time_machine: bool = False
    keenable_default_search_mode: Literal["realtime", "pro"] = "realtime"
    keenable_timeout_seconds: float = 25.0
    enable_wayback_fallback: bool = False

    # Agent LLM routing — Kimi K3.1 Pro on Verda Subscription by default
    llm_provider: Literal["auto", "verda", "anthropic", "heuristic"] = "verda"

    # Verda Serverless Inference (Kimi K3.1 Pro — powers planning, curation & training supervision)
    verda_inference_base_url: str = "https://inference.verda.com/v1"
    verda_inference_api_key: str = ""
    verda_fast_model: str = "kimi-k3-1-pro"
    verda_strong_model: str = "kimi-k3-1-pro"
    verda_reasoning_effort: Literal["none", "low", "high", "max"] = "low"

    # Anthropic Claude (optional fallback if Verda Inference is unset)
    anthropic_api_key: str = ""
    anthropic_fast_model: str = "claude-haiku-4-5-20251001"
    anthropic_strong_model: str = "claude-sonnet-4-5-20250929"

    # Verda Cloud Platform API (Live GPU Instances, SFS Volumes, Serverless Containers)
    verda_cloud_base_url: str = "https://api.verda.com/v1"
    verda_client_id: str = ""
    verda_client_secret: str = ""
    verda_location_code: str = "FIN-01"
    verda_sfs_volume_id: str = ""
    verda_sfs_mount_path: str = "/mnt/one"
    verda_ssh_key_id: str = ""
    verda_cuda_image: str = "24.04.cuda12.9.docker"
    verda_console_url: str = "https://console.verda.com"
    verda_vllm_image: str = "docker.io/vllm/vllm-openai:v0.29.0"
    verda_poll_interval_seconds: float = 5.0
    mac_release_policy: str = ""
    verda_upload_timeout_seconds: float = 240
    verda_heartbeat_timeout_seconds: float = 900
    verda_max_training_minutes: int = 90
    verda_keep_warm_seconds: int = 1800
    verda_capacity_retry_delays: str = "5,10,15,20,30,45,60,60"

    # Hugging Face Hub (optional token for gated SLMs like Llama-3.2)
    hf_token: str = ""

    # Boat Cloud Sandboxes (public backend hosting)
    boat_api_base_url: str = "https://boat.dev/api/v1"
    boat_api_key: str = ""
    boat_job_cost_usd: float = 0.25
    boat_monthly_hosting_usd: float = 4.00

    # CREEM Merchant of Record (Live Checkout, Multi-Account Splits & Monthly Subscriptions)
    creem_enabled: bool = True
    creem_test_mode: bool = False
    creem_sandbox_api_key: str = ""
    creem_api_key: str = ""
    creem_webhook_secret: str = ""
    creem_product_id: str = ""
    creem_credits_per_verify: int = 1
    creem_verda_recipient: str = "settlements@verda.com"
    creem_boat_recipient: str = "settlements@boat.dev"
    creem_us_account_label: str = "VerdaForge (Merchant)"
    creem_enable_splits: bool = True

    # Pricing & Unit Economics (fixed upfront marked-up price + monthly recurring; never negative)
    platform_margin_pct: float = 0.35
    creem_fee_pct: float = 0.039
    creem_fee_fixed_usd: float = 0.40
    creem_split_fee_pct: float = 0.02

    # Strict Real-Data Policy Thresholds
    user_seed_sufficient_count: int = 50
    min_viable_dataset_count: int = 24
    max_keenable_queries: int = 6
    max_keenable_pages: int = 16

    # Budget Limits
    default_budget_usd: float = 25.0
    max_budget_usd: float = 1000.0
    min_budget_usd: float = 3.0

    @property
    def active_llm_provider(self) -> Literal["verda", "anthropic", "heuristic"]:
        if self.llm_provider == "verda":
            return "verda" if self.verda_inference_api_key else (
                "anthropic" if self.anthropic_api_key else "heuristic"
            )
        if self.llm_provider == "anthropic":
            return "anthropic" if self.anthropic_api_key else (
                "verda" if self.verda_inference_api_key else "heuristic"
            )
        if self.llm_provider == "heuristic":
            return "heuristic"
        # auto prefers Verda Kimi K3.1 Pro first per spec
        if self.verda_inference_api_key:
            return "verda"
        if self.anthropic_api_key:
            return "anthropic"
        return "heuristic"

    @property
    def active_llm_models(self) -> tuple[str, str]:
        provider = self.active_llm_provider
        if provider == "verda":
            return self.verda_fast_model, self.verda_strong_model
        if provider == "anthropic":
            return self.anthropic_fast_model, self.anthropic_strong_model
        return "heuristic-v1", "heuristic-v1"

    @property
    def keenable_mode(self) -> Literal["keyed", "keyless"]:
        return "keyed" if self.keenable_api_key else "keyless"

    @property
    def verda_cloud_configured(self) -> bool:
        return bool(self.verda_client_id and self.verda_client_secret)

    @property
    def creem_base_url(self) -> str:
        return "https://test-api.creem.io" if self.creem_test_mode else "https://api.creem.io"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
