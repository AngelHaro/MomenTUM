"""MomenTUM training worker daemon.

The same file runs in two places:

* on a Verda GPU VM, where the bootstrap script copies it to ``/opt/verdaforge`` after
  installing CUDA, PyTorch, TRL and PEFT (see ``generate_persistent_worker_bootstrap_script``);
* on the operator's own machine in local mode, where the backend starts it as a subprocess.

It long-polls the backend for training attempts, downloads each attempt's dataset, runs the
generated training script with the configured Python interpreter and reports failures. The
training script itself streams telemetry and uploads the adapter ZIP.

It depends only on the standard library and ``httpx``. Configuration comes from the environment:

=================================  ========================================================
``VERDAFORGE_CALLBACK_URL``        backend origin that the worker calls (required)
``VERDAFORGE_WORKER_ID``           worker identifier issued by the backend (required)
``VERDAFORGE_WORKER_SECRET``       bearer secret for the poll endpoint (required)
``VERDAFORGE_MAX_IDLE_SECONDS``    exit after this long without work (default 1920)
``VERDAFORGE_TRAIN_PYTHON``        interpreter that runs training scripts
``VERDAFORGE_JOB_ROOT``            directory for per-attempt datasets, scripts and logs
``VERDAFORGE_SHUTDOWN_ON_EXIT``    ``1`` powers the VM off when the daemon exits
=================================  ========================================================
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import httpx

REQUIRED = ("VERDAFORGE_CALLBACK_URL", "VERDAFORGE_WORKER_ID", "VERDAFORGE_WORKER_SECRET")
BASE_URL = os.environ.get("VERDAFORGE_CALLBACK_URL", "").rstrip("/")
WORKER_ID = os.environ.get("VERDAFORGE_WORKER_ID", "")
WORKER_SECRET = os.environ.get("VERDAFORGE_WORKER_SECRET", "")
MAX_IDLE_SECONDS = float(os.environ.get("VERDAFORGE_MAX_IDLE_SECONDS", "1920"))
TRAIN_PYTHON = os.environ.get("VERDAFORGE_TRAIN_PYTHON", "/opt/verdaforge/venv/bin/python")
JOB_ROOT = Path(os.environ.get("VERDAFORGE_JOB_ROOT", "/tmp/verdaforge"))
SHUTDOWN_ON_EXIT = os.environ.get("VERDAFORGE_SHUTDOWN_ON_EXIT") == "1"
MAX_UNREACHABLE_SECONDS = 240

HEADERS = {"Authorization": f"Bearer {WORKER_SECRET}", "Content-Type": "application/json"}


def _telemetry(phase: str, status: str, message: str, eta: int) -> dict:
    return {
        "step": 0,
        "total_steps": 1,
        "epoch": 0.0,
        "total_epochs": 1.0,
        "train_loss": None,
        "elapsed_gpu_seconds": 1.0 if status == "failed" else 0.5,
        "accrued_verda_usd": 0.0,
        "eta_seconds": eta,
        "phase": phase,
        "status": status,
        "message": message,
    }


def execute_job(job: dict) -> None:
    """Download one attempt's dataset, run its training script and report a failed exit."""
    run_id = job["run_id"]
    attempt = job.get("attempt_number", 1)
    phase = job.get("phase", "final")
    w_tok = job["worker_token"]
    job_dir = JOB_ROOT / f"{run_id}_a{attempt}"
    job_dir.mkdir(parents=True, exist_ok=True)
    train_path = job_dir / "train.jsonl"
    val_path = job_dir / "val.jsonl"
    script_path = job_dir / "train_slm.py"
    log_path = job_dir / "run.log"

    run_headers = {"Authorization": f"Bearer {w_tok}", "Content-Type": "application/json"}
    telemetry_url = f"{BASE_URL}/api/v1/runs/{run_id}/worker/telemetry"
    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        client.post(
            telemetry_url,
            headers=run_headers,
            json=_telemetry(
                phase,
                "booting",
                f"Worker ready — downloading dataset for {run_id} (attempt {attempt})...",
                240,
            ),
        )
        for split, target in (("train", train_path), ("val", val_path)):
            r = client.get(
                f"{BASE_URL}/api/v1/runs/{run_id}/worker/dataset?split={split}", headers=run_headers
            )
            r.raise_for_status()
            target.write_bytes(r.content)

    script_path.write_text(job["train_script_code"], encoding="utf-8")
    env = os.environ.copy()
    env.update(
        {
            "VERDAFORGE_CALLBACK_URL": BASE_URL,
            "VERDAFORGE_WORKER_TOKEN": w_tok,
            "VERDAFORGE_TRAIN_FILE": str(train_path),
            "VERDAFORGE_VAL_FILE": str(val_path),
            "VERDAFORGE_OUTPUT_DIR": job["sfs_output_dir"],
            "VERDAFORGE_WORK_DIR": str(job_dir / "work"),
            "VERDAFORGE_GPU_HOURLY_USD": str(job["gpu_hourly_usd"]),
        }
    )
    with log_path.open("w", encoding="utf-8") as lf:
        proc = subprocess.run(
            [TRAIN_PYTHON, str(script_path)],
            env=env,
            stdout=lf,
            stderr=subprocess.STDOUT,
            check=False,
        )
    if proc.returncode == 0:
        return
    try:
        tail = " | ".join(
            line.strip()
            for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-8:]
            if line.strip()
        )[-800:]
    except Exception:
        tail = f"exit code {proc.returncode}"
    try:
        with httpx.Client(timeout=20.0) as client:
            client.post(
                telemetry_url,
                headers=run_headers,
                json=_telemetry(phase, "failed", f"Training worker failed: {tail}", 0),
            )
    except Exception:
        pass


def main() -> None:
    """Poll for work until the backend says shutdown, the idle TTL expires or it is unreachable."""
    missing = [name for name in REQUIRED if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"Missing environment variables: {', '.join(missing)}")
    idle_since = time.monotonic()
    unreachable_since = None
    while True:
        now = time.monotonic()
        if now - idle_since > MAX_IDLE_SECONDS:
            print("Worker idle TTL reached; shutting down.", flush=True)
            break
        data: dict = {}
        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    f"{BASE_URL}/api/v1/workers/{WORKER_ID}/poll",
                    headers=HEADERS,
                    json={
                        "status": "idle",
                        "env_ready": True,
                        "sfs_mounted": os.environ.get("VERDAFORGE_SFS_MOUNTED") == "1",
                        "idle_seconds": int(now - idle_since),
                        "message": "Worker standing by with PyTorch loaded.",
                    },
                )
            if resp.status_code != 200:
                if unreachable_since is None:
                    unreachable_since = now
                elif now - unreachable_since > MAX_UNREACHABLE_SECONDS:
                    break
                time.sleep(5.0)
                continue
            unreachable_since = None
            data = resp.json()
            cmd = data.get("command", "idle")
            if cmd == "shutdown":
                break
            if cmd == "run_attempt" and isinstance(data.get("job"), dict):
                execute_job(data["job"])
                idle_since = time.monotonic()
                continue
        except Exception as exc:
            print("Worker poll error:", exc, flush=True)
            if unreachable_since is None:
                unreachable_since = now
            elif now - unreachable_since > MAX_UNREACHABLE_SECONDS:
                break
        time.sleep(float(data.get("sleep_seconds", 2.5)) if data else 3.0)

    if SHUTDOWN_ON_EXIT:
        subprocess.run(["shutdown", "-h", "now"], check=False)


if __name__ == "__main__":
    main()
