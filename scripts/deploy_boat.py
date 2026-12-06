#!/usr/bin/env python3
"""Deploy and expose VerdaForge (Neon-attempt) on a Boat Cloud Sandbox VM with live HTTPS PUBLIC_BASE_URL."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from momentum.clients.boat import BoatClient
from momentum.config import get_settings


def _extract_public_url(host_info: dict) -> str:
    raw = (
        host_info.get("url")
        or (host_info.get("host") or {}).get("url")
        or host_info.get("hostname")
        or (host_info.get("host") or {}).get("hostname")
        or ""
    )
    if raw and not raw.startswith("http"):
        raw = f"https://{raw}"
    return raw.rstrip("/")


async def deploy(repo_url: str, branch: str, name: str, port: int, ttl_seconds: int) -> None:
    settings = get_settings()
    boat = BoatClient(settings)
    try:
        print(
            f"Creating Boat sandbox '{name}' (branch={branch}, ttl={ttl_seconds}s)...",
            file=sys.stderr,
        )
        sandbox = await boat.create_sandbox(name=name, ttl_seconds=ttl_seconds, no_env=True)
        sandbox_id = sandbox["id"]
        print(f"Created sandbox: {sandbox_id}", file=sys.stderr)

        # Expose public HTTPS URL upfront so PUBLIC_BASE_URL can be injected into uvicorn
        host_info = await boat.expose_port(sandbox_id, port=port, public=True)
        public_url = _extract_public_url(host_info)
        print(f"Reserved public Boat URL: {public_url}", file=sys.stderr)

        setup_cmd = (
            f"git clone --depth 1 --branch {branch} {repo_url} ~/MomenTUM && "
            "cd ~/MomenTUM && "
            "python3 -m venv .venv && "
            ".venv/bin/pip install --upgrade pip && "
            ".venv/bin/pip install -e ."
        )
        print(
            f"Cloning branch '{branch}' & installing VerdaForge inside Boat sandbox...",
            file=sys.stderr,
        )
        res = await boat.run_command(sandbox_id, setup_cmd, timeout_seconds=300)
        if res.get("exitCode", 0) != 0:
            print(f"Setup failed:\n{res.get('stderr') or res.get('stdout')}", file=sys.stderr)
            sys.exit(1)

        # Pass runtime secrets per command (Boat does not persist command env in history logs)
        runtime_env = {
            "PYTHONPATH": "/home/user/MomenTUM/src",
            "PUBLIC_BASE_URL": public_url,
            "FRONTEND_BASE_URL": settings.frontend_base_url,
            "LLM_PROVIDER": settings.llm_provider,
            "VERDA_CLIENT_ID": settings.verda_client_id,
            "VERDA_CLIENT_SECRET": settings.verda_client_secret,
            "VERDA_LOCATION_CODE": settings.verda_location_code,
            "VERDA_SFS_VOLUME_ID": settings.verda_sfs_volume_id,
            "VERDA_SFS_MOUNT_PATH": settings.verda_sfs_mount_path,
            "VERDA_CUDA_IMAGE": settings.verda_cuda_image,
            "VERDA_VLLM_IMAGE": settings.verda_vllm_image,
            "VERDA_KEEP_WARM_SECONDS": str(settings.verda_keep_warm_seconds),
            "VERDA_CAPACITY_RETRY_DELAYS": settings.verda_capacity_retry_delays,
            "VERDA_INFERENCE_API_KEY": settings.verda_inference_api_key,
            "VERDA_FAST_MODEL": settings.verda_fast_model,
            "VERDA_STRONG_MODEL": settings.verda_strong_model,
            "VERDA_REASONING_EFFORT": settings.verda_reasoning_effort,
            "ANTHROPIC_API_KEY": settings.anthropic_api_key,
            "KEENABLE_API_KEY": settings.keenable_api_key,
            "HF_TOKEN": settings.hf_token,
            "MARKETPLACE_PRODUCT_ID": settings.marketplace_product_id,
            "MARKETPLACE_KEY_SECRET": settings.marketplace_key_secret,
            "MARKETPLACE_LISTING_URL": settings.marketplace_listing_url,
            "CREEM_ENABLED": str(settings.creem_enabled).lower(),
            "CREEM_SANDBOX_API_KEY": settings.creem_sandbox_api_key,
            "CREEM_SANDBOX_WEBHOOK_SECRET": settings.creem_sandbox_webhook_secret,
            "CREEM_ENABLE_SPLITS": str(settings.creem_enable_splits).lower(),
            "CREEM_VERDA_RECIPIENT": settings.creem_verda_recipient,
            "CREEM_BOAT_RECIPIENT": settings.creem_boat_recipient,
            "CREEM_US_ACCOUNT_LABEL": settings.creem_us_account_label,
        }
        start_cmd = (
            f"cd ~/MomenTUM && PYTHONPATH=src .venv/bin/uvicorn momentum.main:app "
            f"--host 0.0.0.0 --port {port}"
        )
        print(f"Starting VerdaForge uvicorn on port {port}...", file=sys.stderr)
        await boat.run_command(sandbox_id, start_cmd, env=runtime_env, detached=True)

        health_cmd = (
            f"for i in $(seq 1 30); do "
            f"curl -sf http://127.0.0.1:{port}/health && exit 0; "
            f"sleep 0.5; done; exit 1"
        )
        health_res = await boat.run_command(sandbox_id, health_cmd, timeout_seconds=30)
        if health_res.get("exitCode", 1) != 0:
            print("Warning: server did not pass /health within 15s.", file=sys.stderr)

        print(
            json.dumps(
                {
                    "sandbox_id": sandbox_id,
                    "branch": branch,
                    "public_url": public_url,
                    "ui_url": public_url,
                    "docs_url": f"{public_url}/docs" if public_url else "",
                    "status_url": f"{public_url}/api/v1/status" if public_url else "",
                    "creem_webhook_url": f"{public_url}/api/v1/billing/webhook"
                    if public_url
                    else "",
                },
                indent=2,
            )
        )
    finally:
        await boat.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy VerdaForge to a Boat sandbox.")
    parser.add_argument("--repo", default="https://github.com/JuliGH6/MomenTUM.git")
    parser.add_argument("--branch", default="new-site-frontend-test-payment-and-API")
    parser.add_argument("--name", default="verdaforge")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--ttl", type=int, default=7200)
    args = parser.parse_args()
    asyncio.run(deploy(args.repo, args.branch, args.name, args.port, args.ttl))


if __name__ == "__main__":
    main()
