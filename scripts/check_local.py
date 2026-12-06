#!/usr/bin/env python3
"""Check that this machine can run MomenTUM in local mode, and say what to fix.

Run from the repository root after ``cp .env.local.example .env``:

    python scripts/check_local.py

It reads the same settings as the backend and checks, without changing anything:
the selected modes, the language model endpoint (and, for Ollama, that the model is pulled),
the training libraries and the hardware the worker will use.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from momentum.config import Settings  # noqa: E402

OK, WARN, FAIL = "ok  ", "warn", "FAIL"
problems = 0


def report(level: str, message: str) -> None:
    global problems
    problems += level == FAIL
    print(f"[{level}] {message}")


def check_llm(cfg: Settings) -> None:
    provider = cfg.active_llm_provider
    if provider == "unavailable":
        report(FAIL, f"LLM_PROVIDER={cfg.llm_provider} has no credentials or endpoint configured.")
        return
    if provider != "openai":
        report(OK, f"Language model: {provider} ({', '.join(cfg.active_llm_models)}). Not probed.")
        return
    base = cfg.openai_base_url.rstrip("/")
    try:
        models = httpx.get(
            f"{base}/models", timeout=5, headers={"Authorization": f"Bearer {cfg.openai_api_key}"}
        ).json()
    except Exception as exc:
        report(
            FAIL,
            f"No OpenAI-compatible server at {base} ({exc.__class__.__name__}). "
            "Start Ollama (ollama serve) or fix OPENAI_BASE_URL.",
        )
        return
    names = {m.get("id") for m in models.get("data", [])}
    for model in {cfg.openai_fast_model, cfg.openai_strong_model}:
        if model in names:
            report(OK, f"Language model {model} is available at {base}.")
        else:
            report(FAIL, f"{model} is not served at {base}. With Ollama: ollama pull {model}")


def check_training(cfg: Settings) -> None:
    missing = [
        m
        for m in ("torch", "transformers", "peft", "trl", "datasets", "accelerate")
        if importlib.util.find_spec(m) is None
    ]
    if missing:
        report(
            FAIL,
            f"Training libraries missing: {', '.join(missing)}. Run: pip install -e '.[train]'",
        )
        return
    import torch

    if torch.cuda.is_available():
        device = f"CUDA GPU ({torch.cuda.get_device_name(0)}), 4-bit QLoRA"
    elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        device = "Apple MPS, full-precision LoRA"
    else:
        device = "CPU, full-precision LoRA (keep LOCAL_BASE_MODEL small)"
    report(
        OK,
        f"Training runs on {device}: {cfg.local_base_model}, at most {cfg.local_max_steps} steps.",
    )


def main() -> int:
    cfg = Settings()
    print(
        f"Modes: llm={cfg.active_llm_provider} checkout={cfg.checkout_provider} compute={cfg.compute_provider}\n"
    )
    check_llm(cfg)
    if cfg.local_checkout:
        report(OK, "Checkout is simulated; no payment provider is called.")
    elif not cfg.creem_sandbox_api_key:
        report(
            FAIL,
            "CHECKOUT_PROVIDER=creem needs CREEM_SANDBOX_API_KEY (or set CHECKOUT_PROVIDER=local).",
        )
    if cfg.local_compute:
        check_training(cfg)
    elif not cfg.verda_cloud_configured:
        report(
            FAIL,
            "COMPUTE_PROVIDER=verda needs VERDA_CLIENT_ID and VERDA_CLIENT_SECRET (or set COMPUTE_PROVIDER=local).",
        )
    report(
        OK if cfg.keenable_api_key else WARN,
        "Keenable: keyed."
        if cfg.keenable_api_key
        else "Keenable: keyless public endpoints (rate-limited).",
    )
    print("\nready" if not problems else f"\n{problems} problem(s) to fix")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
