#!/usr/bin/env python3
"""Record one real local-mode run on this machine for the report.

Run from the repository root (needs the ``train`` extra, about a minute on a laptop CPU):

    python report/scripts/record_local_run.py

It reuses the integration test's set-up: a tiny randomly initialised Llama model built on the
spot, a stand-in OpenAI-compatible server for the planner, the real backend on a free port and
the real worker daemon. It polls the run, records when each stage first appears, and writes
``report/data/local_run.json`` (committed; ``make_artifacts.py`` reads it). The model is a
stand-in: the record shows that the pipeline runs end to end, not how well a model learns.
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from momentum.main import create_app  # noqa: E402
from tests.test_local_mode import SEED, _local_settings  # noqa: E402
from tests.test_local_training_e2e import (  # noqa: E402
    _free_port,
    _serve,
    _stub_model_server,
    _tiny_model,
)

MAX_STEPS = 40
OUT = ROOT / "report" / "data" / "local_run.json"


def main() -> None:
    """Run the flow once and write the record."""
    import torch

    tmp = Path(tempfile.mkdtemp(prefix="momentum-report-"))
    model_dir = _tiny_model(tmp / "tiny-model")
    llm_port, port = _free_port(), _free_port()
    cfg = _local_settings(tmp, local_base_model=str(model_dir), local_max_steps=MAX_STEPS)
    cfg.openai_base_url = f"http://127.0.0.1:{llm_port}/v1"
    servers = [_serve(_stub_model_server(), llm_port), _serve(create_app(settings=cfg), port)]
    stages: dict[str, float] = {}
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60) as client:
            t0 = time.monotonic()
            sid = client.post(
                "/api/v1/sessions",
                json={"prompt": "Classify support tickets.", "seed_data": SEED},
            ).json()["session_id"]
            stages["planned"] = time.monotonic() - t0
            client.post(f"/api/v1/sessions/{sid}/confirm-io").raise_for_status()
            client.post(
                f"/api/v1/sessions/{sid}/checkout",
                json={"option_id": "lean", "delivery_mode": "download"},
            ).raise_for_status()
            client.get(f"/api/v1/sessions/{sid}/checkout/status").raise_for_status()
            stages["paid"] = time.monotonic() - t0
            run_id = client.post(f"/api/v1/sessions/{sid}/start").json()["run_id"]
            while True:
                run = client.get(f"/api/v1/runs/{run_id}").json()
                stages.setdefault(run["progress"]["stage"], time.monotonic() - t0)
                if run["status"] in {"completed", "failed"}:
                    break
                time.sleep(0.25)
            stages["closed"] = time.monotonic() - t0
            archive_bytes = len(client.get(f"/api/v1/runs/{run_id}/download").content)
    finally:
        for server in servers:
            server.should_exit = True

    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT
    ).stdout.strip()
    record = {
        "source": "report/scripts/record_local_run.py",
        "code_commit": commit,
        "machine": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "device": "cuda" if torch.cuda.is_available() else "cpu",
            "cpu": platform.processor() or platform.machine(),
        },
        "model": {
            "kind": "randomly initialised Llama (2 layers, hidden size 32)",
            "parameters": sum(p.numel() for p in _count(model_dir)),
            "vocab_size": json.loads((model_dir / "config.json").read_text())["vocab_size"],
            "max_steps_per_attempt": MAX_STEPS,
        },
        "status": run["status"],
        "error": run.get("error_message"),
        "dataset": {
            "total": run["dataset"]["total_samples"],
            "train": run["dataset"]["train_count"],
            "val": run["dataset"]["val_count"],
        },
        "stage_first_seen_s": {k: round(v, 2) for k, v in stages.items()},
        "attempts": [
            {
                "phase": a["phase"],
                "status": a["status"],
                "duration_s": a["duration_sec"],
                "final_train_loss": a["final_train_loss"],
                "final_eval_loss": a["final_eval_loss"],
                "final_eval_accuracy": a["final_eval_accuracy"],
                "curve": a["loss_curve"],
            }
            for a in run["attempts"]
        ],
        "target_accuracy": run["task_spec"]["target_accuracy"],
        "archive_bytes": archive_bytes,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {run['status']}, {len(run['attempts'])} attempt(s)")


def _count(model_dir: Path):
    from transformers import AutoModelForCausalLM

    return AutoModelForCausalLM.from_pretrained(model_dir).parameters()


if __name__ == "__main__":
    main()
