"""Live Verda Cloud Platform API client — verified FIN-01 GPU instances, SFS, and Serverless Containers."""

from __future__ import annotations

import asyncio
import logging
import tempfile
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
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
    serverless_hourly_usd: float
    serverless_spot_usd: float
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
    gated: bool = False
    lora_target_modules: tuple[str, ...] = (
        "q_proj",
        "k_proj",
        "v_proj",
        "o_proj",
        "gate_proj",
        "up_proj",
        "down_proj",
    )


# Verified live against GET https://api.verda.com/v1/instance-types & /v1/container-types
VERDA_GPU_CATALOG: dict[str, VerdaGPUSpec] = {
    "V100": VerdaGPUSpec(
        code="V100",
        display_name="1x NVIDIA Tesla V100 (16GB)",
        container_compute_name="L40S",
        vram_gb=16,
        hourly_usd=0.271,
        spot_hourly_usd=0.136,
        serverless_hourly_usd=2.29,
        serverless_spot_usd=1.14,
        tflops_bf16=125.0,
        instance_type="1V100.4V",
    ),
    "A100_40GB": VerdaGPUSpec(
        code="A100_40GB",
        display_name="1x NVIDIA A100 SXM (40GB)",
        container_compute_name="L40S",
        vram_gb=40,
        hourly_usd=1.768,
        spot_hourly_usd=0.884,
        serverless_hourly_usd=2.29,
        serverless_spot_usd=1.14,
        tflops_bf16=312.0,
        instance_type="1A100.40S.22V",
    ),
    "L40S": VerdaGPUSpec(
        code="L40S",
        display_name="1x NVIDIA L40S (48GB)",
        container_compute_name="L40S",
        vram_gb=48,
        hourly_usd=2.079,
        spot_hourly_usd=1.040,
        serverless_hourly_usd=2.29,
        serverless_spot_usd=1.14,
        tflops_bf16=362.0,
        instance_type="1L40S.20V",
    ),
    "A100_80GB": VerdaGPUSpec(
        code="A100_80GB",
        display_name="1x NVIDIA A100 SXM (80GB)",
        container_compute_name="RTX PRO 6000",
        vram_gb=80,
        hourly_usd=2.558,
        spot_hourly_usd=1.279,
        serverless_hourly_usd=3.38,
        serverless_spot_usd=1.69,
        tflops_bf16=312.0,
        instance_type="1A100.22V",
    ),
    "RTXPRO6000": VerdaGPUSpec(
        code="RTXPRO6000",
        display_name="1x NVIDIA RTX PRO 6000 (96GB)",
        container_compute_name="RTX PRO 6000",
        vram_gb=96,
        hourly_usd=3.071,
        spot_hourly_usd=1.536,
        serverless_hourly_usd=3.38,
        serverless_spot_usd=1.69,
        tflops_bf16=500.0,
        instance_type="1RTXPRO6000.30V",
    ),
    "H100": VerdaGPUSpec(
        code="H100",
        display_name="1x NVIDIA H100 SXM5 (80GB)",
        container_compute_name="H100",
        vram_gb=80,
        hourly_usd=5.563,
        spot_hourly_usd=2.782,
        serverless_hourly_usd=6.12,
        serverless_spot_usd=3.06,
        tflops_bf16=989.0,
        instance_type="1H100.80S.30V",
    ),
}

# Curated open-weight SLM catalog (un-gated Qwen2.5 & SmolLM2 preferred when HF_TOKEN is unset)
SLM_CATALOG: list[SLMCandidate] = [
    SLMCandidate(
        model_id="Qwen/Qwen2.5-0.5B-Instruct",
        short_name="Qwen2.5-0.5B",
        params_b=0.5,
        vram_qlora_gb=8,
        vram_serve_gb=6,
        base_tokens_per_sec=220.0,
        strengths="Ultra-low latency routing, classification, and high-volume JSON tagging",
    ),
    SLMCandidate(
        model_id="Qwen/Qwen2.5-1.5B-Instruct",
        short_name="Qwen2.5-1.5B",
        params_b=1.5,
        vram_qlora_gb=12,
        vram_serve_gb=10,
        base_tokens_per_sec=150.0,
        strengths="Best accuracy-per-dollar for structured JSON, classification, and extraction",
    ),
    SLMCandidate(
        model_id="HuggingFaceTB/SmolLM2-1.7B-Instruct",
        short_name="SmolLM2-1.7B",
        params_b=1.7,
        vram_qlora_gb=12,
        vram_serve_gb=10,
        base_tokens_per_sec=142.0,
        strengths="Compact instruction following and concise domain Q&A",
    ),
    SLMCandidate(
        model_id="Qwen/Qwen2.5-3B-Instruct",
        short_name="Qwen2.5-3B",
        params_b=3.1,
        vram_qlora_gb=18,
        vram_serve_gb=14,
        base_tokens_per_sec=108.0,
        strengths="High reasoning fidelity, multi-field extraction, SQL, and strict schema outputs",
    ),
    SLMCandidate(
        model_id="Qwen/Qwen2.5-7B-Instruct",
        short_name="Qwen2.5-7B",
        params_b=7.6,
        vram_qlora_gb=28,
        vram_serve_gb=22,
        base_tokens_per_sec=70.0,
        strengths="Near-frontier domain reasoning, coding, legal/clinical synthesis",
    ),
    SLMCandidate(
        model_id="meta-llama/Llama-3.2-1B-Instruct",
        short_name="Llama-3.2-1B",
        params_b=1.2,
        vram_qlora_gb=10,
        vram_serve_gb=8,
        base_tokens_per_sec=165.0,
        strengths="Fast multilingual instruction following (requires HF_TOKEN)",
        gated=True,
    ),
    SLMCandidate(
        model_id="meta-llama/Llama-3.2-3B-Instruct",
        short_name="Llama-3.2-3B",
        params_b=3.2,
        vram_qlora_gb=18,
        vram_serve_gb=14,
        base_tokens_per_sec=102.0,
        strengths="Balanced enterprise dialogue & policy analysis (requires HF_TOKEN)",
        gated=True,
    ),
]

SLM_BY_ID: dict[str, SLMCandidate] = {m.model_id: m for m in SLM_CATALOG}


def recommend_serving_gpu(params_b: float) -> VerdaGPUSpec:
    """Pick the best live Verda Serverless Container GPU for serving an SLM on vLLM."""
    if params_b <= 8.0:
        return VERDA_GPU_CATALOG["L40S"]
    return VERDA_GPU_CATALOG["RTXPRO6000"]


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
    sfs_mount_path: str = "/mnt/one",
    lora_module_spec: str | None = None,
    lora_rank: int = 16,
    hf_token_secret: str | None = None,
    base_revision: str | None = None,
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
        "--model-loader-extra-config",
        '{"enable_multithread_load": true}',
    ]
    if base_revision:
        cmd.extend(["--revision", base_revision])
    if lora_module_spec:
        cmd.extend(["--enable-lora", "--max-lora-rank", str(lora_rank), "--lora-modules", lora_module_spec])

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
                "type": "shared",
                "volume_id": sfs_volume_id,
                "mount_path": sfs_mount_path,
            }
        ]

    return {
        "name": deployment_name,
        "is_spot": is_spot,
        "container_registry_settings": {
            "is_private": False,
        },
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
            "scaling_triggers": {
                "queue_load": {"threshold": 1},
            },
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
        self._cached_ssh_key_id: str | None = settings.verda_ssh_key_id or None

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
                "VERDA_CLIENT_ID and VERDA_CLIENT_SECRET are required for live Verda Cloud API calls.",
                status_code=428,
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
                f"Verda API {method} {path} failed ({resp.status_code}): {resp.text[:350]}",
                status_code=resp.status_code,
            )
        if not resp.text.strip():
            return {}
        try:
            return resp.json()
        except ValueError:
            return {"raw": resp.text}

    async def get_balance(self) -> dict[str, Any]:
        """GET /v1/balance — live project balance in USD."""
        data = await self._request("GET", "/balance")
        return data if isinstance(data, dict) else {"amount": 0.0, "currency": "usd"}

    async def get_instance_availability(
        self, *, location_code: str = "FIN-01", is_spot: bool = True
    ) -> list[str]:
        """GET /v1/instance-availability — live GPU types available in the region right now."""
        data = await self._request(
            "GET",
            "/instance-availability",
            params={"is_spot": str(is_spot).lower()},
        )
        if isinstance(data, list):
            for entry in data:
                if isinstance(entry, dict) and entry.get("location_code") == location_code:
                    return list(entry.get("availabilities") or [])
        return []

    async def list_instance_types(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "/instance-types", params={"currency": "usd"})
        return data if isinstance(data, list) else data.get("data", [])

    async def _select_training_image(self, instance_type: str) -> str:
        instance_types = await self.list_instance_types()
        entry = next((item for item in instance_types if item["instance_type"] == instance_type), None)
        if entry is None:
            raise VerdaCloudError(f"Verda does not list training instance type {instance_type}.")

        supported_images = entry["supported_os"]
        preferred_image = self._settings.verda_cuda_image
        if preferred_image in supported_images:
            return preferred_image

        for fallback in (
            "24.04.cuda12.9.docker",
            "24.04.cuda12.9-v100.docker",
            "24.04.cuda13.0.docker",
            "24.04.cuda13.4.docker",
            "ubuntu-24.04-cuda-12.6-docker",
            "26.04.cuda13.4.docker",
        ):
            if fallback in supported_images:
                logger.warning(
                    "Verda does not support image %s on %s. Using %s.",
                    preferred_image,
                    instance_type,
                    fallback,
                )
                return fallback

        raise VerdaCloudError(
            f"Verda image {preferred_image} is incompatible with {instance_type}. "
            "Set VERDA_CUDA_IMAGE to a supported Ubuntu CUDA image. "
            f"Verda lists: {', '.join(supported_images) or 'no images'}."
        )

    async def get_sfs_nfs_target(self, volume_id: str | None = None) -> str | None:
        """Look up the NFS mount target (e.g. nfs.fin-01.datacrunch.io:/one-...) for a Shared NVMe volume."""
        vid = (volume_id or self._settings.verda_sfs_volume_id or "").strip()
        if not vid:
            return None
        try:
            vols = await self._request("GET", "/volumes")
            items = vols if isinstance(vols, list) else vols.get("data", [])
            for vol in items:
                if isinstance(vol, dict) and str(vol.get("id") or "") == vid:
                    target = str(vol.get("target") or "").strip()
                    if target:
                        return target
        except Exception:
            return None
        return None

    async def list_instances(self) -> list[dict[str, Any]]:
        """GET /v1/instances — list active GPU VMs in the account."""
        data = await self._request("GET", "/instances")
        return data if isinstance(data, list) else data.get("data", [])

    async def list_container_types(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "/container-types")
        return data if isinstance(data, list) else data.get("data", [])

    @staticmethod
    def _extract_uuid(data: Any) -> str | None:
        import uuid as _uuid

        raw = ""
        if isinstance(data, str):
            raw = data
        elif isinstance(data, dict):
            raw = str(data.get("id") or data.get("raw") or "")
        cleaned = raw.strip().strip('"').strip("'").strip()
        if not cleaned:
            return None
        try:
            return str(_uuid.UUID(cleaned))
        except ValueError:
            return None

    async def ensure_ssh_key_id(self) -> str | None:
        """Return a verified UUID of an existing Verda SSH key, or auto-register one."""
        if self._cached_ssh_key_id:
            valid = self._extract_uuid(self._cached_ssh_key_id)
            if valid:
                return valid
            self._cached_ssh_key_id = None
        try:
            existing = await self._request("GET", "/ssh-keys")
            if isinstance(existing, list) and existing:
                kid = self._extract_uuid(existing[0])
                if kid:
                    self._cached_ssh_key_id = kid
                    return kid
        except VerdaCloudError:
            return None

        # Auto-generate an automation public key via ssh-keygen (zero user SSH friction)
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                key_path = Path(tmpdir) / "vf_auto"
                proc = await asyncio.create_subprocess_exec(
                    "ssh-keygen",
                    "-t",
                    "ed25519",
                    "-N",
                    "",
                    "-f",
                    str(key_path),
                    "-q",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                rc = await proc.wait()
                if rc != 0:
                    return None
                pub_key = (Path(f"{key_path}.pub")).read_text(encoding="utf-8").strip()
            created = await self._request(
                "POST",
                "/ssh-keys",
                json_body={"name": "verdaforge-auto", "key": pub_key},
            )
            kid = self._extract_uuid(created)
            if kid:
                self._cached_ssh_key_id = kid
                return kid
        except Exception as exc:
            logger.warning("Could not auto-register automation SSH key: %s", exc)
        return None

    async def delete_startup_script(self, script_id: str) -> None:
        await self._request("DELETE", f"/scripts/{script_id}")

    async def create_startup_script(self, *, name: str, script: str) -> str:
        """POST /v1/scripts — upload a training startup script to Verda."""
        data = await self._request("POST", "/scripts", json_body={"name": name, "script": script})
        uid = self._extract_uuid(data)
        if uid:
            return uid
        if isinstance(data, str):
            return data.strip().strip('"')
        return str(data.get("id") or data.get("raw", "")).strip().strip('"')

    @staticmethod
    def _is_capacity_error(exc: VerdaCloudError) -> bool:
        msg = str(exc).casefold()
        return exc.status_code in {429, 502, 503, 504} and (
            exc.status_code in {429, 502, 504}
            or "not enough resources" in msg
            or "capacity" in msg
            or "unavailable" in msg
            or "out of stock" in msg
        )

    def parse_retry_delays(self) -> tuple[int, ...]:
        parts = [p.strip() for p in (self._settings.verda_capacity_retry_delays or "").split(",") if p.strip()]
        parsed: list[int] = []
        for p in parts:
            try:
                val = int(p)
                if val > 0:
                    parsed.append(val)
            except ValueError:
                continue
        return tuple(parsed) or (5, 10, 15, 20, 30, 45, 60, 60)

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
        image: str | None = None,
        retry_delays: tuple[int, ...] = (5, 15, 30),
    ) -> dict[str, Any]:
        """POST /v1/instances — provision a live Verda GPU VM for QLoRA fine-tuning."""
        payload: dict[str, Any] = {
            "instance_type": gpu.instance_type,
            "image": image or await self._select_training_image(gpu.instance_type),
            "hostname": hostname[:63],
            "description": description[:200],
            "location_code": location_code or self._settings.verda_location_code,
            "is_spot": is_spot,
        }
        ssh_id = await self.ensure_ssh_key_id()
        if ssh_id:
            payload["ssh_key_ids"] = [ssh_id]
        if startup_script_id:
            payload["startup_script_id"] = startup_script_id
        vol_id = sfs_volume_id or self._settings.verda_sfs_volume_id
        if vol_id:
            payload["existing_volumes"] = [vol_id]

        schedule: tuple[int | None, ...] = (*retry_delays, None)
        for delay in schedule:
            try:
                data = await self._request("POST", "/instances", json_body=payload)
                break
            except VerdaCloudError as exc:
                if delay is None or not self._is_capacity_error(exc):
                    raise
                logger.info("Verda capacity unavailable for %s. Retrying in %ds.", gpu.instance_type, delay)
                await asyncio.sleep(delay)
        if isinstance(data, str):
            return {"id": data.strip().strip('"'), "payload": payload}
        if isinstance(data, dict) and not data.get("id") and data.get("raw"):
            return {"id": str(data["raw"]).strip().strip('"'), "payload": payload}
        return data

    async def provision_training_instance_with_fallback(
        self,
        *,
        hostname: str,
        description: str,
        preferred_gpu: VerdaGPUSpec,
        preferred_spot: bool = True,
        min_vram_gb: int = 8,
        allow_gpu_fallback: bool = True,
        startup_script_id: str | None = None,
        location_code: str | None = None,
        sfs_volume_id: str | None = None,
        retry_delays: tuple[int, ...] | None = None,
        on_status: Callable[[str], Awaitable[None]] | None = None,
    ) -> tuple[dict[str, Any], VerdaGPUSpec, bool]:
        """Provision a GPU VM with multi-round backoff retries and automatic Spot/On-Demand/GPU fallback."""
        loc = location_code or self._settings.verda_location_code
        delays = self.parse_retry_delays() if retry_delays is None else retry_delays

        avail_spot: set[str] = set()
        avail_od: set[str] = set()
        try:
            avail_spot = set(await self.get_instance_availability(location_code=loc, is_spot=True))
            avail_od = set(await self.get_instance_availability(location_code=loc, is_spot=False))
        except Exception as exc:
            logger.debug("Availability precheck note: %s", exc)

        # Build prioritized candidate list: preferred first, then VRAM-compatible GPUs sorted by price
        raw_candidates: list[tuple[VerdaGPUSpec, bool]] = [(preferred_gpu, preferred_spot)]
        if preferred_spot:
            raw_candidates.append((preferred_gpu, False))
        compatible = sorted(
            (g for g in VERDA_GPU_CATALOG.values() if allow_gpu_fallback and g.vram_gb >= min_vram_gb),
            key=lambda g: g.spot_hourly_usd,
        )
        for g in compatible:
            for sp in (True, False):
                if (g.code, sp) not in {(c[0].code, c[1]) for c in raw_candidates}:
                    raw_candidates.append((g, sp))

        # If Verda returned non-empty availability, try currently in-stock SKUs first each round
        if avail_spot or avail_od:
            in_stock = [
                (g, sp)
                for (g, sp) in raw_candidates
                if g.instance_type in (avail_spot if sp else avail_od)
            ]
            out_of_stock = [c for c in raw_candidates if c not in in_stock]
            candidates = in_stock + out_of_stock
        else:
            candidates = raw_candidates

        capacity_label = "Compatible Verda GPUs" if allow_gpu_fallback else preferred_gpu.instance_type
        last_exc: VerdaCloudError | None = None
        schedule: tuple[int | None, ...] = (*delays, None)
        for round_idx, delay in enumerate(schedule):
            for cand_gpu, cand_spot in candidates:
                try:
                    if (cand_gpu.code, cand_spot) != (preferred_gpu.code, preferred_spot) and on_status:
                        mode_lbl = "spot" if cand_spot else "on-demand"
                        await on_status(
                            f"{preferred_gpu.instance_type} busy in {loc} — trying {cand_gpu.instance_type} ({mode_lbl})..."
                        )
                    created = await self.create_training_instance(
                        hostname=hostname,
                        description=description,
                        gpu=cand_gpu,
                        startup_script_id=startup_script_id,
                        is_spot=cand_spot,
                        location_code=loc,
                        sfs_volume_id=sfs_volume_id,
                        retry_delays=(),
                    )
                    return created, cand_gpu, cand_spot
                except VerdaCloudError as exc:
                    last_exc = exc
                    # If instance_type isn't listed in supported_os (e.g. partial test mock), skip to next candidate
                    if self._is_capacity_error(exc) or "does not list training instance type" in str(exc):
                        continue
                    raise
            if delay is None:
                break
            msg = (
                f"{capacity_label} at capacity in {loc} — "
                f"retry {round_idx + 1}/{len(delays)} in {delay}s..."
            )
            logger.info(msg)
            if on_status:
                await on_status(msg)
            await asyncio.sleep(delay)

        if last_exc is not None:
            raise last_exc
        raise VerdaCloudError(f"No compatible Verda GPU available in {loc}.", status_code=503)

    async def get_instance(self, instance_id: str) -> dict[str, Any]:
        """GET /v1/instances/{instance_id} — poll live GPU VM provisioning & status."""
        data = await self._request("GET", f"/instances/{instance_id}")
        return data if isinstance(data, dict) else {"id": instance_id, "status": str(data)}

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

    async def get_container_logs(self, deployment_name: str) -> Any:
        """GET /v1/container-deployments/{deployment_name}/logs."""
        return await self._request("GET", f"/container-deployments/{deployment_name}/logs")

    async def delete_container_deployment(self, deployment_name: str) -> dict[str, Any]:
        """DELETE /v1/container-deployments/{deployment_name}."""
        return await self._request("DELETE", f"/container-deployments/{deployment_name}")

    async def verify_hosted_adapter(self, base_url: str, model_name: str) -> bool:
        """Wake a replica and verify both adapter registration and an actual completion."""
        headers = {"Authorization": f"Bearer {self._settings.verda_inference_api_key}"}
        try:
            response = await self._http.get(base_url.rstrip("/") + "/v1/models", headers=headers)
            if response.status_code in {404, 408, 429, 502, 503, 504}:
                return False
            response.raise_for_status()
            if not any(model.get("id") == model_name for model in response.json().get("data", [])):
                raise VerdaCloudError(f"The container did not list the trained adapter {model_name}.")
            chat = await self.forward_inference(container_chat_url=base_url.rstrip("/") + "/v1/chat/completions",
                payload={"model": model_name, "messages": [{"role": "user", "content": "Hello"}],
                         "max_tokens": 8, "temperature": 0})
            choices = chat.get("choices") or []
            if chat.get("model") != model_name or not choices or not choices[0].get("message", {}).get("content"):
                raise VerdaCloudError("The hosted adapter did not return a chat completion.")
            return True
        except httpx.TimeoutException:
            return False
        except httpx.HTTPError as exc:
            raise VerdaCloudError(f"Unable to verify hosted adapter: {exc}") from exc

    async def forward_inference(
        self,
        *,
        container_chat_url: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Forward an OpenAI chat completion request to a live Verda Serverless Container."""
        api_key = self._settings.verda_inference_api_key
        if not api_key:
            raise VerdaCloudError(
                "VERDA_INFERENCE_API_KEY is required to call live Verda Serverless Container endpoints.",
                status_code=401,
            )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        try:
            resp = await self._http.post(container_chat_url, json=payload, headers=headers)
            if resp.status_code >= 400:
                raise VerdaCloudError(
                    f"Verda Container inference failed ({resp.status_code}): {resp.text[:300]}",
                    status_code=resp.status_code,
                )
            return resp.json()
        except httpx.HTTPError as exc:
            raise VerdaCloudError(f"Network error calling Verda Container: {exc}") from exc
