"""Integration: a real training run in local mode, on CPU, end to end.

The backend runs on a free port; the worker daemon runs as a real subprocess and trains a tiny
randomly initialised Llama model, built here so that no download is needed. Only the inference
provider is mocked. Run with::

    pip install -e '.[dev,train]'
    python -m pytest -m integration
"""

from __future__ import annotations

import io
import json
import socket
import threading
import time
import zipfile
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.integration
pytest.importorskip("torch")
pytest.importorskip("peft")
pytest.importorskip("trl")

import uvicorn  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402

from momentum.main import create_app  # noqa: E402

from .test_local_mode import SEED, _local_settings, openai_reply  # noqa: E402


def _tiny_model(path: Path) -> Path:
    from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers
    from transformers import LlamaConfig, LlamaForCausalLM, PreTrainedTokenizerFast

    corpus = [line for row in SEED.splitlines() for line in json.loads(row).values()]
    tok = Tokenizer(models.BPE())
    tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tok.decoder = decoders.ByteLevel()
    tok.train_from_iterator(
        corpus,
        trainers.BpeTrainer(
            vocab_size=400,
            special_tokens=["<pad>", "<s>", "<|im_end|>"],
            initial_alphabet=pre_tokenizers.ByteLevel.alphabet(),
        ),
    )
    fast = PreTrainedTokenizerFast(
        tokenizer_object=tok, pad_token="<pad>", bos_token="<s>", eos_token="<|im_end|>"
    )
    fast.chat_template = (
        "{% for m in messages %}{{ m['role'] }}: {{ m['content'] }}<|im_end|>\n{% endfor %}"
        "{% if add_generation_prompt %}assistant: {% endif %}"
    )
    config = LlamaConfig(
        vocab_size=len(fast),
        hidden_size=32,
        intermediate_size=64,
        num_hidden_layers=2,
        num_attention_heads=2,
        num_key_value_heads=2,
        max_position_embeddings=512,
        pad_token_id=fast.pad_token_id,
        eos_token_id=fast.eos_token_id,
    )
    LlamaForCausalLM(config).save_pretrained(path)
    fast.save_pretrained(path)
    return path


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _serve(app, port: int) -> uvicorn.Server:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        try:
            httpx.get(f"http://127.0.0.1:{port}/health", timeout=1)
            return server
        except httpx.TransportError:
            time.sleep(0.1)
    raise RuntimeError(f"server on port {port} did not start")


def _stub_model_server() -> FastAPI:
    """A stand-in for Ollama: an OpenAI-compatible chat endpoint with fixed, valid answers."""
    stub = FastAPI()
    stub.get("/health")(lambda: {"status": "ok"})

    @stub.post("/v1/chat/completions")
    async def chat(request: Request) -> dict:
        return openai_reply(await request.json(), supervisor_action="continue")

    return stub


def test_local_mode_trains_and_delivers_a_loadable_adapter(tmp_path: Path) -> None:
    model_dir = _tiny_model(tmp_path / "tiny-model")
    llm_port, port = _free_port(), _free_port()
    cfg = _local_settings(tmp_path, local_base_model=str(model_dir), local_max_steps=6)
    cfg.openai_base_url = f"http://127.0.0.1:{llm_port}/v1"
    servers = [_serve(_stub_model_server(), llm_port), _serve(create_app(settings=cfg), port)]
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=60) as client:
            sid = (
                client.post(
                    "/api/v1/sessions",
                    json={"prompt": "Classify support tickets.", "seed_data": SEED},
                )
                .raise_for_status()
                .json()["session_id"]
            )
            client.post(f"/api/v1/sessions/{sid}/confirm-io").raise_for_status()
            client.post(
                f"/api/v1/sessions/{sid}/checkout",
                json={"option_id": "lean", "delivery_mode": "download"},
            ).raise_for_status()
            client.get(f"/api/v1/sessions/{sid}/checkout/status").raise_for_status()
            run_id = (
                client.post(f"/api/v1/sessions/{sid}/start").raise_for_status().json()["run_id"]
            )

            deadline = time.monotonic() + 600
            while time.monotonic() < deadline:
                run = client.get(f"/api/v1/runs/{run_id}").json()
                if run["status"] in {"completed", "failed"}:
                    break
                time.sleep(1)
            assert run["status"] == "completed", run.get("error_message")
            archive = client.get(f"/api/v1/runs/{run_id}/download").raise_for_status().content
    finally:
        for server in servers:
            server.should_exit = True

    from peft import PeftModel
    from transformers import AutoModelForCausalLM

    extract = tmp_path / "delivered"
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        zf.extractall(extract)
    adapter = next(extract.glob("*/adapter"))
    revision = json.loads((adapter / "base_revision.json").read_text(encoding="utf-8"))["revision"]
    assert len(revision) == 40
    model = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(model_dir), adapter)
    assert any("lora" in name for name, _ in model.named_parameters())
