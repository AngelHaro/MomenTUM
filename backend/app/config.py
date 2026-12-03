"""Application settings for VerdaForge — Autonomous SLM Fine-Tuning Studio."""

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

    # Server
    app_name: str = "VerdaForge"
    app_env: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])
    database_path: str = "data/verdaforge.db"
    runs_dir: str = "data/runs"

    # Keenable Web Search & Fetch (works keyless via /public or keyed via KEENABLE_API_KEY)
    keenable_base_url: str = "https://api.keenable.ai"
    keenable_api_key: str = ""
    keenable_app_title: str = "VerdaForge"
    keenable_enable_time_machine: bool = False
    keenable_default_search_mode: Literal["realtime", "pro"] = "realtime"
    keenable_timeout_seconds: float = 25.0
    enable_wayback_fallback: bool = False

    # Agent LLM routing ("auto" prefers Anthropic if set, else Verda Inference, else heuristic)
    llm_provider: Literal["auto", "anthropic", "verda", "heuristic"] = "auto"

    # Anthropic Claude
    anthropic_api_key: str = ""
    anthropic_fast_model: str = "claude-haiku-4-5-20251001"
    anthropic_strong_model: str = "claude-sonnet-4-5-20250929"

    # Verda Serverless Inference (OpenAI-compatible)
    verda_inference_base_url: str = "https://inference.verda.com/v1"
    verda_inference_api_key: str = ""
    verda_fast_model: str = "kimi-k3-1-pro"
    verda_strong_model: str = "kimi-k3-1-pro"
    verda_reasoning_effort: Literal["none", "low", "high", "max"] = "low"

    # Verda Cloud Platform API (GPU Instances, SFS Volumes, Serverless Containers)
    verda_cloud_base_url: str = "https://api.verda.com/v1"
    verda_client_id: str = ""
    verda_client_secret: str = ""
    verda_location_code: str = "FIN-01"
    verda_sfs_volume_id: str = ""
    verda_ssh_key_id: str = ""
    verda_console_url: str = "https://console.verda.com"
    verda_execution_mode: Literal["auto", "live", "sandbox"] = "auto"
    verda_vllm_image: str = "docker.io/vllm/vllm-openai:v0.29.0"

    # Hugging Face Hub (optional token for gated models like Llama-3.2)
    hf_token: str = ""

    # Boat Cloud Sandboxes (optional hosting)
    boat_api_base_url: str = "https://boat.dev/api/v1"
    boat_api_key: str = ""

    # CREEM (optional monetization / credit top-up)
    creem_enabled: bool = False
    creem_test_mode: bool = True
    creem_api_key: str = ""
    creem_product_id: str = ""
    creem_credits_per_verify: int = 1

    # Pipeline tuning
    default_budget_usd: float = 20.0
    max_budget_usd: float = 500.0
    min_budget_usd: float = 2.0
    max_keenable_queries: int = 3
    max_keenable_pages: int = 5
    sandbox_step_delay_seconds: float = 0.25

    @property
    def active_llm_provider(self) -> Literal["anthropic", "verda", "heuristic"]:
        if self.llm_provider == "anthropic":
            return "anthropic" if self.anthropic_api_key else "heuristic"
        if self.llm_provider == "verda":
            return "verda" if self.verda_inference_api_key else "heuristic"
        if self.llm_provider == "heuristic":
            return "heuristic"
        if self.anthropic_api_key:
            return "anthropic"
        if self.verda_inference_api_key:
            return "verda"
        return "heuristic"

    @property
    def active_llm_models(self) -> tuple[str, str]:
        provider = self.active_llm_provider
        if provider == "anthropic":
            return self.anthropic_fast_model, self.anthropic_strong_model
        if provider == "verda":
            return self.verda_fast_model, self.verda_strong_model
        return "heuristic-v1", "heuristic-v1"

    @property
    def keenable_mode(self) -> Literal["keyed", "keyless"]:
        return "keyed" if self.keenable_api_key else "keyless"

    @property
    def verda_cloud_configured(self) -> bool:
        return bool(self.verda_client_id and self.verda_client_secret)

    @property
    def effective_execution_mode(self) -> Literal["live", "sandbox"]:
        if self.verda_execution_mode == "live":
            return "live" if self.verda_cloud_configured else "sandbox"
        if self.verda_execution_mode == "sandbox":
            return "sandbox"
        return "live" if self.verda_cloud_configured else "sandbox"

    @property
    def creem_base_url(self) -> str:
        return "https://test-api.creem.io" if self.creem_test_mode else "https://api.creem.io"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
