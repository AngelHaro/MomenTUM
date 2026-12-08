# Local mode: run MomenTUM without sponsor accounts

At the hackathon every step ran on a sponsor's service: Kimi on Verda planned the model, Creem took the payment, a Verda A100 trained it and Boat hosted the backend. Those credits are gone. Local mode runs the same product on one machine: the same website, API, pipeline and worker code, with three services swapped.

| Step | Cloud (the event) | Local | Setting |
|---|---|---|---|
| Planning, curation, supervision | Kimi K3.1 Pro on Verda Inference | any OpenAI-compatible server (Ollama) or Anthropic | `LLM_PROVIDER=openai` or `anthropic` |
| Checkout | Creem test store | simulated; the backend confirms it | `CHECKOUT_PROVIDER=local` |
| Training | Verda A100 VM, 4-bit QLoRA | worker subprocess on this machine | `COMPUTE_PROVIDER=local` |

The three settings are independent. You can, for example, train locally but keep a real Creem test checkout.

## Requirements

- Python 3.11 or later on Windows, macOS, Linux or WSL. CI runs the tests and a real local training run on Linux and on Windows.
- About 3 GB of disk for PyTorch and the libraries, plus the models.
- A language model that returns strict JSON:
  - **Ollama** (free, runs offline after the download). `qwen2.5:7b-instruct` needs about 5 GB of disk and 8 GB of RAM; on a CPU each planning call can take a minute.
  - **Anthropic** (paid per token). It follows the planner's JSON contract more reliably than a 7B local model.
- Network access for Keenable (keyless) and Hugging Face (the base model and public datasets). After the first run the base model is cached.

## Set up

Linux, macOS or WSL:

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[train]"
cp .env.local.example .env
ollama pull qwen2.5:7b-instruct
python scripts/check_local.py
```

Windows (PowerShell, with Python from python.org and the Ollama app for Windows):

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1      # if scripts are blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install torch --index-url https://download.pytorch.org/whl/cpu   # CPU build; with an NVIDIA GPU use the default
pip install -e ".[train]"
copy .env.local.example .env
ollama pull qwen2.5:7b-instruct
python scripts\check_local.py
```

With an NVIDIA GPU, also `pip install bitsandbytes`: on CUDA the worker trains with 4-bit QLoRA.

`check_local.py` changes nothing. It reads the same settings as the backend and checks the modes, the language-model endpoint (and, for Ollama, that the model is pulled), the training libraries and the hardware the worker will use. It ends with `ready` or with the list of things to fix.

To use Anthropic instead of Ollama, set in `.env`:

```sh
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=sk-ant-...
```

## Run

```sh
uvicorn momentum.main:app --port 8000
```

Open <http://127.0.0.1:8000> and follow the flow. For a first run that does not depend on web search, upload `examples/support-tickets.jsonl` as *Your data* with the brief in `examples/README.md`. What changes compared with the event:

- **Checkout.** The pay step shows *Confirm local checkout (no payment)*. The backend records a checkout with `creem_mode = "local"`, marks it paid when you confirm, and writes the same ledger entry as a real payment. A server configured for Creem refuses sessions paid this way.
- **Training.** After curation the backend starts `python -m momentum.pipeline.worker_daemon` as a subprocess. It is the same daemon a Verda VM runs: it polls `/api/v1/workers/{id}/poll`, receives the attempt, downloads the dataset and runs the generated training script. Its log is in `data/local-worker/<worker id>.log`, and each attempt's dataset, script and `run.log` are in `data/local-worker/<run>_a<attempt>/`.
- **The model.** The plans still name the catalogue model (for example Qwen2.5-1.5B), but local mode trains `LOCAL_BASE_MODEL` for at most `LOCAL_MAX_STEPS` steps. The training attempt and the model card in the ZIP name the model that was actually trained.

## Hardware

The training script picks what it finds:

| Hardware | What happens | Sensible `LOCAL_BASE_MODEL` |
|---|---|---|
| NVIDIA GPU with CUDA | 4-bit QLoRA, as on Verda (needs `bitsandbytes`) | up to `Qwen/Qwen2.5-1.5B-Instruct` on 8 GB of VRAM |
| Apple Silicon (MPS) | full-precision LoRA | `HuggingFaceTB/SmolLM2-360M-Instruct` |
| CPU only | full-precision LoRA | `HuggingFaceTB/SmolLM2-135M-Instruct` (default) |

With the default model and 40 steps a laptop CPU finishes an attempt in a few minutes. Such a model shows that the pipeline works end to end; it will not reach the accuracy of the plans' catalogue models. When an attempt misses the task's target accuracy the backend retrains once, as in the cloud, so expect two attempts.

## Use the delivered model

The ZIP contains `adapter/` (LoRA weights, tokenizer, `base_revision.json`), `train_slm.py`, `dataset/` and `MODEL_CARD.md`, which also explains how to run the model in Python, as a local GGUF model or behind vLLM.

```python
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

adapter = "classify-support-tickets/adapter"
tokenizer = AutoTokenizer.from_pretrained(adapter)
base = AutoModelForCausalLM.from_pretrained("HuggingFaceTB/SmolLM2-135M-Instruct")
model = PeftModel.from_pretrained(base, adapter)

prompt = tokenizer.apply_chat_template(
    [{"role": "user", "content": "My invoice is wrong"}], tokenize=False, add_generation_prompt=True
)
inputs = tokenizer(prompt, return_tensors="pt", return_token_type_ids=False)
print(
    tokenizer.decode(model.generate(**inputs, max_new_tokens=40)[0][inputs["input_ids"].shape[1] :])
)
```

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `verda` | `openai` (any OpenAI-compatible server), `anthropic` or `verda` |
| `OPENAI_BASE_URL` | `http://localhost:11434/v1` | the server's `/v1` root (Ollama's default) |
| `OPENAI_API_KEY` | `ollama` | sent as a bearer token; Ollama ignores it |
| `OPENAI_FAST_MODEL`, `OPENAI_STRONG_MODEL` | `qwen2.5:7b-instruct` | model for short calls and for planning |
| `OPENAI_TIMEOUT_SECONDS` | `300` | per call; local models on a CPU are slow |
| `CHECKOUT_PROVIDER` | `creem` | `local` simulates the checkout |
| `COMPUTE_PROVIDER` | `verda` | `local` runs the worker on this machine |
| `LOCAL_BASE_MODEL` | `HuggingFaceTB/SmolLM2-135M-Instruct` | Hub id or a local folder |
| `LOCAL_MAX_STEPS` | `40` | training steps per attempt (`0` = the plan's epochs) |
| `LOCAL_TRAIN_PYTHON` | the backend's interpreter | interpreter for the training script, if it lives in another environment |
| `LOCAL_JOB_ROOT` | `data/local-worker` | datasets, scripts and logs of the local worker |

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| "Provider failed to return the required result" when creating a session or confirming examples | The model's JSON missed a required field; the planner fails closed rather than guessing. Retry, use a larger model, or switch to Anthropic. The backend log names the missing part. |
| Curation stops with "Insufficient real source examples" | Too few rows matched the confirmed format. Paste at least 50 labelled examples in the brief (curation then uses only your data), or make the examples' format simpler. |
| The run fails right after "Starting the training worker" | Read `data/local-worker/<worker id>.log` and the attempt's `run.log`. Usually a missing training library (`pip install -e ".[train]"`) or no access to Hugging Face for the base model. |
| `OSError` downloading the base model | Set `HF_TOKEN` for gated models, or point `LOCAL_BASE_MODEL` at a folder that already holds the model. |
| Keenable answers 429 | The keyless tier is rate-limited per IP. Wait, or set `KEENABLE_API_KEY`. |
