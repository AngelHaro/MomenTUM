"""Async client for Verda Cloud Platform API (GPU instances, SFS volumes, Serverless Containers)."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


class VerdaCloudError(Exception):
    """Raised when a Verda Cloud API call fails."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class VerdaGPUSpec:
    code: str
    display_name: str
    container_compute_name: str
    vram_gb: int
    hourly_usd: float
    spot_hourly_usd: float
    tflops_bf16: float
    instance_type: str


@dataclass(frozen=True, slots=True)
class SLMCandidate:
    model_id: str
    short_name: str
    params_b: float
    vram_qlora_gb: int
    vram_serve_gb: int
    base_tokens_per_sec: float
    strengths: str
    lora_target_modules: tuple[str, ...] = (
        "q_proj",
        "k_proj",
        "v_proj",
        "o_proj",
        "gate_proj",
        "up_proj",
        "down_proj",
    )


# Verified Verda Cloud NVIDIA GPU catalog (Finland data centers: FIN-01 / FIN-02)
VERDA_GPU_CATALOG: dict[str, VerdaGPUSpec] = {
    "RTX6000ADA": VerdaGPUSpec(
        code="RTX6000ADA",
        display_name="1x NVIDIA RTX 6000 Ada (48GB)",
        container_compute_name="General Compute",
        vram_gb=48,
        hourly_usd=1.61,
        spot_hourly_usd=0.89,
        tflops_bf16=364.0,
        instance_type="1RTX6000ADA.10V",
    ),
    "L40S": VerdaGPUSpec(
        code="L40S",
        display_name="1x NVIDIA L40S (48GB)",
        container_compute_name="L40S",
        vram_gb=48,
        hourly_usd=2.02,
        spot_hourly_usd=1.11,
        tflops_bf16=362.0,
        instance_type="1L40S.20V",
    ),
    "A100": VerdaGPUSpec(
        code="A100",
        display_name="1x NVIDIA A100 SXM (80GB)",
        container_compute_name="A100",
        vram_gb=80,
        hourly_usd=2.39,
        spot_hourly_usd=1.31,
        tflops_bf16=312.0,
        instance_type="1A100.22V",
    ),
    "RTXPRO6000": VerdaGPUSpec(
        code="RTXPRO6000",
        display_name="1x NVIDIA RTX PRO 6000 (96GB)",
        container_compute_name="RTX PRO 6000",
        vram_gb=96,
        hourly_usd=2.84,
        spot_hourly_usd=1.56,
        tflops_bf16=500.0,
        instance_type="1RTXPRO6000.20V",
    ),
    "H100": VerdaGPUSpec(
        code="H100",
        display_name="1x NVIDIA H100 SXM (80GB)",
        container_compute_name="H100",
        vram_gb=80,
        hourly_usd=5.24,
        spot_hourly_usd=2.88,
        tflops_bf16=989.0,
        instance_type="1H100.20V",
    ),
}

# Curated open-weight Small Language Model catalog ideal for Verda QLoRA & vLLM
SLM_CATALOG: list[SLMCandidate] = [
    SLMCandidate(
        model_id="Qwen/Qwen2.5-0.5B-Instruct",
        short_name="Qwen2.5-0.5B",
        params_b=0.5,
        vram_qlora_gb=8,
        vram_serve_gb=6,
        base_tokens_per_sec=210.0,
        strengths="Ultra-low latency routing, classification, and edge deployment",
    ),
    SLMCandidate(
        model_id="meta-llama/Llama-3.2-1B-Instruct",
        short_name="Llama-3.2-1B",
        params_b=1.2,
        vram_qlora_gb=10,
        vram_serve_gb=8,
        base_tokens_per_sec=165.0,
        strengths="Fast instruction following, entity extraction, summarization",
    ),
    SLMCandidate(
        model_id="Qwen/Qwen2.5-1.5B-Instruct",
        short_name="Qwen2.5-1.5B",
        params_b=1.5,
        vram_qlora_gb=12,
        vram_serve_gb=10,
        base_tokens_per_sec=145.0,
        strengths="Best accuracy-per-dollar for structured JSON, classification, and code",
    ),
    SLMCandidate(
        model_id="HuggingFaceTB/SmolLM2-1.7B-Instruct",
        short_name="SmolLM2-1.7B",
        params_b=1.7,
        vram_qlora_gb=12,
        vram_serve_gb=10,
        base_tokens_per_sec=140.0,
        strengths="Strong instruction tuning and concise domain Q&A",
    ),
    SLMCandidate(
        model_id="Qwen/Qwen2.5-3B-Instruct",
        short_name="Qwen2.5-3B",
        params_b=3.1,
        vram_qlora_gb=18,
        vram_serve_gb=14,
        base_tokens_per_sec=105.0,
        strengths="High reasoning fidelity, multi-field extraction, SQL & structured outputs",
    ),
    SLMCandidate(
        model_id="meta-llama/Llama-3.2-3B-Instruct",
        short_name="Llama-3.2-3B",
        params_b=3.2,
        vram_qlora_gb=18,
        vram_serve_gb=14,
        base_tokens_per_sec=102.0,
        strengths="Balanced multilingual dialogue, policy analysis, and nuance",
    ),
    SLMCandidate(
        model_id="Qwen/Qwen2.5-7B-Instruct",
        short_name="Qwen2.5-7B",
        params_b=7.6,
        vram_qlora_gb=28,
        vram_serve_gb=22,
        base_tokens_per_sec=68.0,
        strengths="Near-frontier domain reasoning, coding, and complex multi-step extraction",
    ),
    SLMCandidate(
        model_id="mistralai/Mistral-7B-Instruct-v0.3",
        short_name="Mistral-7B-v0.3",
        params_b=7.2,
        vram_qlora_gb=28,
        vram_serve_gb=22,
        base_tokens_per_sec=72.0,
        strengths="Strong legal, medical, and enterprise synthesis",
    ),
]

SLM_BY_ID: dict[str, SLMCandidate] = {m.model_id: m for m in SLM_CATALOG}


def recommend_serving_gpu(params_b: float) -> VerdaGPUSpec:
    """Pick the most cost-effective Verda GPU for serving an SLM on vLLM."""
    if params_b <= 3.5:
        return VERDA_GPU_CATALOG["RTX6000ADA"]
    if params_b <= 8.0:
        return VERDA_GPU_CATALOG["L40S"]
    return VERDA_GPU_CATALOG["A100"]


def build_vllm_deployment_payload(
    *,
    deployment_name: str,
    model_path_or_id: str,
    served_model_name: str,
    gpu: VerdaGPUSpec,
    vllm_image: str = "docker.io/vllm/vllm-openai:v0.29.0",
    min_replicas: int = 0,
    max_replicas: int = 2,
    is_spot: bool = False,
    sfs_volume_id: str | None = None,
    sfs_mount_path: str = "/mnt/verdaforge-weights",
    hf_token_secret: str | None = None,
) -> dict[str, Any]:
    """Build an official Verda Serverless Containers /v1/container-deployments payload."""
    cmd = [
        "--model",
        model_path_or_id,
        "--served-model-name",
        served_model_name,
        "--gpu-memory-utilization",
        "0.9",
        "--max-model-len",
        "4096",
        "--enable-lora",
        "--model-loader-extra-config",
        '{"enable_multithread_load": true}',
    ]
    env_vars: list[dict[str, str]] = [
        {
            "type": "plain",
            "name": "HF_HOME",
            "value_or_reference_to_secret": "/data/hf-cache",
        },
        {
            "type": "plain",
            "name": "VLLM_LOGGING_LEVEL",
            "value_or_reference_to_secret": "INFO",
        },
    ]
    if hf_token_secret:
        env_vars.append(
            {
                "type": "secret",
                "name": "HF_TOKEN",
                "value_or_reference_to_secret": hf_token_secret,
            }
        )

    container_spec: dict[str, Any] = {
        "image": vllm_image,
        "exposed_port": 8000,
        "healthcheck": {
            "enabled": True,
            "port": 8000,
            "path": "/health",
        },
        "entrypoint_overrides": {
            "enabled": True,
            "cmd": cmd,
        },
        "env": env_vars,
    }
    if sfs_volume_id:
        container_spec["volume_mounts"] = [
            {
                "type": "sfs",
                "volume_id": sfs_volume_id,
                "mount_path": sfs_mount_path,
            }
        ]

    return {
        "name": deployment_name,
        "is_spot": is_spot,
        "compute": {
            "name": gpu.container_compute_name,
            "size": 1,
        },
        "scaling": {
            "min_replica_count": min_replicas,
            "max_replica_count": max_replicas,
            "queue_message_ttl_seconds": 300,
            "concurrent_requests_per_replica": 10,
            "scale_down_policy": {"delay_seconds": 300},
            "scale_up_policy": {"delay_seconds": 10},
            "queue_load": {"threshold": 1},
        },
        "containers": [container_spec],
    }


class VerdaCloudClient:
    """Async REST client for Verda Cloud Platform API v1 (https://api.verda.com/v1)."""

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._base_url = settings.verda_cloud_base_url.rstrip("/")
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        self._access_token: str | None = None
        self._token_expires_at: float = 0.0

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    @property
    def configured(self) -> bool:
        return self._settings.verda_cloud_configured

    async def get_access_token(self) -> str:
        """Obtain and cache an OAuth2 client_credentials bearer token from Verda."""
        if not self.configured:
            raise VerdaCloudError(
                "VERDA_CLIENT_ID and VERDA_CLIENT_SECRET are required for live Verda Cloud API calls."
            )
        now = time.monotonic()
        if self._access_token and now < self._token_expires_at - 30:
            return self._access_token

        url = f"{self._base_url}/oauth2/token"
        payload = {
            "grant_type": "client_credentials",
            "client_id": self._settings.verda_client_id,
            "client_secret": self._settings.verda_client_secret,
        }
        try:
            resp = await self._http.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            raise VerdaCloudError(f"Verda OAuth2 token request failed: {exc}") from exc

        token = data.get("access_token")
        if not token:
            raise VerdaCloudError("Verda OAuth2 response missing access_token.")
        expires_in = float(data.get("expires_in", 3600))
        self._access_token = str(token)
        self._token_expires_at = now + expires_in
        return self._access_token

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        token = await self.get_access_token()
        url = f"{self._base_url}{path}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        try:
            resp = await self._http.request(
                method,
                url,
                json=json_body,
                params=params,
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise VerdaCloudError(f"Verda API network error on {method} {path}: {exc}") from exc

        if resp.status_code >= 400:
            raise VerdaCloudError(
                f"Verda API {method} {path} failed ({resp.status_code}): {resp.text[:300]}",
                status_code=resp.status_code,
            )
        if not resp.text.strip():
            return {}
        try:
            return resp.json()
        except ValueError:
            return {"raw": resp.text}

    async def list_instance_types(self) -> list[dict[str, Any]]:
        """GET /v1/instance-types — live GPU availability & pricing."""
        data = await self._request("GET", "/instance-types")
        return data if isinstance(data, list) else data.get("data", [])

    async def create_startup_script(self, *, name: str, script: str) -> str:
        """POST /v1/scripts — upload a training startup script to Verda."""
        data = await self._request("POST", "/scripts", json_body={"name": name, "script": script})
        if isinstance(data, str):
            return data.strip('"')
        return str(data.get("id") or data.get("raw", "")).strip('"')

    async def create_training_instance(
        self,
        *,
        hostname: str,
        description: str,
        gpu: VerdaGPUSpec,
        startup_script_id: str | None = None,
        is_spot: bool = True,
        location_code: str | None = None,
        sfs_volume_id: str | None = None,
    ) -> dict[str, Any]:
        """POST /v1/instances — provision a Verda GPU VM for QLoRA fine-tuning."""
        payload: dict[str, Any] = {
            "instance_type": gpu.instance_type,
            "image": "ubuntu-24.04-cuda-12.8-open-docker",
            "hostname": hostname[:63],
            "description": description[:200],
            "location_code": location_code or self._settings.verda_location_code,
            "is_spot": is_spot,
        }
        if self._settings.verda_ssh_key_id:
            payload["ssh_key_ids"] = [self._settings.verda_ssh_key_id]
        if startup_script_id:
            payload["startup_script_id"] = startup_script_id
        vol_id = sfs_volume_id or self._settings.verda_sfs_volume_id
        if vol_id:
            payload["existing_volumes"] = [vol_id]

        data = await self._request("POST", "/instances", json_body=payload)
        if isinstance(data, str):
            return {"id": data.strip('"'), "payload": payload}
        return data

    async def delete_instance(self, instance_id: str) -> dict[str, Any]:
        """PUT /v1/instances — terminate a Verda GPU VM immediately after training."""
        return await self._request(
            "PUT",
            "/instances",
            json_body={"id": [instance_id], "action": "delete"},
        )

    async def deploy_serverless_container(self, payload: dict[str, Any]) -> dict[str, Any]:
        """POST /v1/container-deployments — deploy fine-tuned SLM on Verda Serverless Containers."""
        return await self._request("POST", "/container-deployments", json_body=payload)

    async def get_container_deployment(self, deployment_name: str) -> dict[str, Any]:
        """GET /v1/container-deployments/{deployment_name}."""
        return await self._request("GET", f"/container-deployments/{deployment_name}")

    async def delete_container_deployment(self, deployment_name: str) -> dict[str, Any]:
        """DELETE /v1/container-deployments/{deployment_name}."""
        return await self._request("DELETE", f"/container-deployments/{deployment_name}")
