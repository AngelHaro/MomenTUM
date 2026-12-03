#!/usr/bin/env python3
"""Deploy and expose the LiveVerify FastAPI backend on a Boat Cloud Sandbox VM."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.clients.boat import BoatClient
from app.config import get_settings


async def deploy(repo_url: str, name: str, port: int, ttl_seconds: int) -> None:
    settings = get_settings()
    boat = BoatClient(settings)
    try:
        print(f"Creating Boat sandbox '{name}' (ttl={ttl_seconds}s)...", file=sys.stderr)
        sandbox = await boat.create_sandbox(name=name, ttl_seconds=ttl_seconds, no_env=True)
        sandbox_id = sandbox["id"]
        print(f"Created sandbox: {sandbox_id}", file=sys.stderr)

        setup_cmd = (
            f"git clone --depth 1 {repo_url} ~/MomenTUM && "
            "cd ~/MomenTUM && "
            "python3 -m venv .venv && "
            ".venv/bin/pip install --upgrade pip && "
            ".venv/bin/pip install -e ."
        )
        print("Installing LiveVerify backend inside Boat sandbox...", file=sys.stderr)
        res = await boat.run_command(sandbox_id, setup_cmd, timeout_seconds=300)
        if res.get("exitCode", 0) != 0:
            print(f"Setup failed:\n{res.get('stderr') or res.get('stdout')}", file=sys.stderr)
            sys.exit(1)

        # Pass runtime env vars directly to the detached server process (Boat does not store command env in logs)
        runtime_env = {
            "PYTHONPATH": "/home/user/MomenTUM/backend",
            "KEENABLE_API_KEY": settings.keenable_api_key,
            "ANTHROPIC_API_KEY": settings.anthropic_api_key,
            "VERDA_INFERENCE_API_KEY": settings.verda_inference_api_key,
            "VERDA_FAST_MODEL": settings.verda_fast_model,
            "VERDA_STRONG_MODEL": settings.verda_strong_model,
            "VERDA_REASONING_EFFORT": settings.verda_reasoning_effort,
            "CREEM_ENABLED": str(settings.creem_enabled).lower(),
            "CREEM_TEST_MODE": str(settings.creem_test_mode).lower(),
            "CREEM_API_KEY": settings.creem_api_key,
        }
        start_cmd = (
            f"cd ~/MomenTUM && PYTHONPATH=backend .venv/bin/uvicorn app.main:app "
            f"--host 0.0.0.0 --port {port}"
        )
        print(f"Starting uvicorn on port {port}...", file=sys.stderr)
        await boat.run_command(sandbox_id, start_cmd, env=runtime_env, detached=True)

        # Wait briefly for uvicorn to bind and pass /health
        health_cmd = (
            f"for i in $(seq 1 20); do "
            f"curl -sf http://127.0.0.1:{port}/health && exit 0; "
            f"sleep 0.5; done; exit 1"
        )
        health_res = await boat.run_command(sandbox_id, health_cmd, timeout_seconds=30)
        if health_res.get("exitCode", 1) != 0:
            print("Warning: server did not pass /health within 10s.", file=sys.stderr)

        host_info = await boat.expose_port(sandbox_id, port=port, public=True)
        public_url = host_info.get("url") or host_info.get("host", {}).get("url") or ""
        print(
            json.dumps(
                {
                    "sandbox_id": sandbox_id,
                    "public_url": public_url,
                    "ui_url": public_url,
                    "docs_url": f"{public_url.rstrip('/')}/docs" if public_url else "",
                    "health_url": f"{public_url.rstrip('/')}/health" if public_url else "",
                    "raw_host": host_info,
                },
                indent=2,
            )
        )
    finally:
        await boat.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy LiveVerify backend to a Boat sandbox.")
    parser.add_argument("--repo", default="https://github.com/JuliGH6/MomenTUM.git")
    parser.add_argument("--name", default="liveverify-backend")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--ttl", type=int, default=7200)
    args = parser.parse_args()
    asyncio.run(deploy(args.repo, args.name, args.port, args.ttl))


if __name__ == "__main__":
    main()
