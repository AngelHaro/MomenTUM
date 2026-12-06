# MomenTUM — for every big problem, a small model

**Built at:** [NS27 Arctic Express](https://iterate.inc/arctic-express-hackathon) (Helsinki → Lapland, 3–6 Dec 2026) · finalist: passed the Helsinki Ground Hack (40 of 200 participants went on) and kept building on the train to Lapland.

A small business describes one task in plain words, such as "sort our support emails into billing, bugs and refunds". MomenTUM fine-tunes a small open model for exactly that task and hands back the weights. On that one task the small model performs like a large one, costs a fraction as much to run, and can live on the business's own machines, so its data stays its own.

[Run it locally](#run-it-locally) · [How it works](#how-it-works) · [Documentation](#documentation) · [Built at NS27](#built-at-ns27)

## The flow

1. **Brief.** The customer describes the task, the expected volume and, optionally, pastes labelled examples.
2. **Examples.** A planning agent turns the brief into a task specification and three example input → output pairs. The customer edits them until they are right; they define the format of every training row.
3. **Plan.** The agent proposes three plans (Small, Medium, Big: a model from the catalogue, a dataset size, hyperparameters) at a fixed price of $5, $20 and $50, and recommends one.
4. **Checkout.** The customer pays for the plan ([Creem](https://creem.io) test checkout at the event).
5. **Curate.** The backend builds the dataset: the customer's own rows first, then rows from public Hugging Face datasets and pairs extracted from web pages found with [Keenable](https://keenable.ai), each kept only with a source excerpt that supports it and only in the confirmed format.
6. **Train.** A GPU worker fine-tunes a LoRA adapter, streaming telemetry. A supervising agent can stop early or retrain once with new hyperparameters.
7. **Deliver.** The customer downloads a ZIP with the adapter, the training script, the dataset and a model card.

## Run it locally

No sponsor accounts, no money, no cloud GPU. You need Python 3.11+ on Windows, macOS, Linux or WSL, and a language model for the planning agent: [Ollama](https://ollama.com) (free, on your machine) or an Anthropic API key.

Linux, macOS or WSL:

```sh
git clone https://github.com/AngelHaro/MomenTUM && cd MomenTUM
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[train]"            # backend + local training worker (torch, transformers, peft, trl)
cp .env.local.example .env
ollama pull qwen2.5:7b-instruct      # or set LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY in .env
python scripts/check_local.py        # says what is still missing, ends with "ready"
uvicorn momentum.main:app --port 8000
```

Windows (PowerShell):

```powershell
git clone https://github.com/AngelHaro/MomenTUM; cd MomenTUM
py -3.11 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install torch --index-url https://download.pytorch.org/whl/cpu   # CPU build; skip with an NVIDIA GPU
pip install -e ".[train]"
copy .env.local.example .env
ollama pull qwen2.5:7b-instruct
python scripts\check_local.py
uvicorn momentum.main:app --port 8000
```

Open <http://127.0.0.1:8000>. Checkout shows **Confirm local checkout (no payment)**, and training runs on your GPU, Apple MPS or CPU with a small stand-in model (`HuggingFaceTB/SmolLM2-135M-Instruct`, 40 steps by default). [Local mode manual](docs/manuals/local-mode.md).

**Only want to look around?** `pip install -e .` and open <http://127.0.0.1:8000/?demo=1>: the browser simulates every step, no model needed.

## How it works

```mermaid
flowchart LR
  site["Website<br/>frontend/site"] -->|REST + SSE| api["FastAPI backend<br/>src/momentum"]
  api --> planner["Planner agent<br/>LLM: Kimi on Verda · Ollama · Claude"]
  api --> pay["Checkout<br/>Creem · local"]
  api --> curator["Curator<br/>seed rows · Hugging Face · Keenable"]
  api -->|job queue| worker["Worker daemon<br/>Verda GPU VM · this machine"]
  worker -->|telemetry, adapter ZIP| api
  api --> store[("SQLite + run folders")]
```

Every external service sits behind a client in `src/momentum/clients/` and is selected by configuration. The pipeline **fails closed**: if a provider returns incomplete output, the step stops with an error rather than inventing a substitute. The [architecture page](docs/knowledge/architecture.md) and one specification per stage in [`docs/knowledge/spec/`](docs/knowledge/spec/) explain each part.

| Step | At the event (cloud) | Without credits (local) | Setting |
|---|---|---|---|
| Planning, curation, supervision | Kimi K3.1 Pro on Verda Inference | Ollama or any OpenAI-compatible server; or Anthropic | `LLM_PROVIDER` |
| Checkout | Creem test store, signed webhooks | simulated, confirmed by the backend | `CHECKOUT_PROVIDER` |
| Training | warm A100 40 GB VM on Verda, 4-bit QLoRA | worker subprocess on this machine | `COMPUTE_PROVIDER` |
| Web data | Keenable, keyed | Keenable keyless public endpoints | `KEENABLE_API_KEY` |
| Hosting | Boat sandbox + Cloudflare Pages | `uvicorn` on localhost | — |

The worker daemon is the same Python file in both modes, so the job queue, telemetry, early stopping and artifact upload are tested once for both.

## Documentation

The full site (manuals, architecture, specifications and the API reference generated from the code) builds with:

```sh
pip install -e ".[docs]"
python tools/build_docs.py           # opens it in the browser; --live rebuilds on every save
```

- [Local mode](docs/manuals/local-mode.md) · [Development](docs/manuals/development.md) · [Cloud deployment at the event](docs/manuals/cloud-deployment.md)
- [Architecture](docs/knowledge/architecture.md) · [Specifications](docs/knowledge/spec/) · [The hackathon and the branches](docs/knowledge/hackathon.md)
- [Paper-style report](report/) (LaTeX): methods with equations, implementation, what is validated and what is not. Build: `pip install -e ".[dev,train,report]"`, then `python report/scripts/make_artifacts.py` and `cd report && latexmk main.tex`.

## Development

| Purpose | Command |
|---|---|
| Install everything | `pip install -e ".[dev,train,docs]"` |
| Tests (all providers mocked) | `pytest` |
| Real CPU training, end to end | `pytest -m integration` |
| Lint and format | `ruff check . && ruff format --check .` |
| Documentation (strict, as CI) | `python tools/build_docs.py --no-open` |
| Rebuild the website after editing a section | `python scripts/build_site.py` |

CI runs them on every pull request, on Linux and on Windows. Agents and humans find every command in [`COMMANDS.md`](COMMANDS.md).

## Built at NS27

Everything in this repository was built during the event, from its first commit on 3 December 2026; the work after the event (this README, local mode, the test fixes, the docs and the report) is in the commits from 6 December on. The project entered the main track (Keenable × CREEM) and used Verda and Boat as well.

- **Result:** finalists. The team passed the Ground Hack in Helsinki, where 40 of the 200 participants went on to the train, and made its first sale on the way to Lapland. It did not place in the top three.
- **History:** [how the branches fit together](docs/knowledge/hackathon.md#how-the-branches-fit-together) and what `main` contains.

### Stack and sponsor tools

| Tool | Where it is used |
|---|---|
| [Keenable](https://keenable.ai) | web search and page fetch for grounded training data: `clients/keenable.py`, `pipeline/curator.py` |
| [Creem](https://creem.io) | test checkout, revenue splits, signed webhooks, Marketplace grants: `clients/creem.py`, `api/billing.py`, `marketplace.py` |
| [Verda](https://verda.com) | Kimi K3.1 Pro inference and A100 training VMs: `clients/llm.py`, `clients/verda_cloud.py` |
| [Boat](https://boat.dev) | public backend sandbox at the event: `clients/boat.py`, `scripts/deploy_boat.py` |
| [Hugging Face](https://huggingface.co) | base models and public datasets: `clients/huggingface.py` |
| FastAPI, Pydantic, aiosqlite · PyTorch, Transformers, PEFT, TRL | backend · training |

### Team

Julian Worn ([JuliGH6](https://github.com/JuliGH6)) · Daniel Antala · Francisca Vaz · Ángel Haro Solís ([AngelHaro](https://github.com/AngelHaro)) — TUM.

This repository is Ángel's fork of the team repository [JuliGH6/MomenTUM](https://github.com/JuliGH6/MomenTUM).
