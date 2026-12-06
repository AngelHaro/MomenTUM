# Development

## Layout

```text
src/momentum/           the only Python package (FastAPI backend)
  main.py               application factory: clients, orchestrator, routes, static site
  config.py             every setting, read from the environment and .env
  schemas.py            request, session, run and pricing models (Pydantic)
  storage.py            SQLite persistence of sessions, runs, ledger and hosting periods
  marketplace.py        prepaid Marketplace accounts, reservations and queued jobs
  api/                  HTTP routes: sessions, runs and worker callbacks, billing, deployments, agents, health
  clients/              one client per external service (LLM, Verda, Creem, Keenable, Hugging Face, Boat)
  pipeline/             planner agent, curator, pricing, orchestrator, training script, worker daemon
tests/                  pytest suites; every provider mocked, plus one real CPU training test
frontend/               the website (vanilla HTML, CSS, ES modules); site.html is generated
scripts/                site build, Boat deployment, local-mode check, benchmarks, browser suite
tools/build_docs.py     strict Sphinx build
docs/                   manuals, knowledge and the Sphinx configuration
report/                 the paper-style LaTeX report
mac/                    experimental macOS export of a trained model (not qualified)
deploy/pages/           generated copy of the site for Cloudflare Pages (event deployment)
```

## Environment

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,train,docs]"
```

`train` is only needed for the integration test and local training; `docs` only for the documentation.

## Checks

| Purpose | Command |
|---|---|
| Unit and API tests | `pytest` |
| Real CPU training, end to end | `pytest -m integration` |
| Lint | `ruff check .` |
| Format | `ruff format .` (CI runs `ruff format --check .`) |
| Documentation | `python tools/build_docs.py --no-open` (warnings are errors) |

CI (`.github/workflows/ci.yml`) runs four jobs on every pull request: lint and tests, the CPU training run, the same tests and training on Windows, and the documentation build.

### How the tests avoid the network

Every external service is reached through `httpx`, and the suites mock it with [respx](https://lundberg.github.io/respx/). `tests/intake_fixture.py` returns the full planner contract (three complete proposals, one recommendation, examples in the seed rows' format) and a supervisor decision chosen per test. The important end-to-end suites are:

- `test_forge_api.py`: the cloud flow with mocked Verda and Creem, from the brief to the hosted deployment, in six scenarios (success, failed evaluation and retrain, provider failure, budget, missing provider, stalled upload).
- `test_neon_v2_capabilities.py`: one warm GPU worker reused across a retrain and a second run; Creem splits and the monthly subscription.
- `test_local_mode.py`: local checkout and the local worker; a hosted server refusing a locally paid session; the Verda bootstrap embedding the shared daemon.
- `test_local_training_e2e.py` (`-m integration`): the backend on a free port, a stand-in for Ollama, the real daemon subprocess and a real LoRA run on a tiny model built in the test; the delivered adapter must load with PEFT.

## The website

The site at `/` is assembled from `frontend/site/sections/*.html` by `scripts/build_site.py`; edit the sections, CSS and JavaScript in `frontend/site/`, then rebuild. `?demo=1` swaps the backend for the fake one in `frontend/site/demo.js`. The earlier interfaces remain at `/wizard` and `/studio`. See `frontend/site/README.md`.

## Conventions

- The pipeline fails closed. When a provider's output is incomplete or a required service is missing, raise (`LLMError`, `CreemError`, `VerdaCloudError`, `ValueError`) instead of substituting a default; the API turns these into 4xx or 502 responses.
- A new external service gets a client in `clients/` that takes `Settings` and an optional `httpx.AsyncClient`, so tests can inject a mock.
- Configuration lives in `config.py` and `.env.example`; never in code.
- Docstrings follow the NumPy convention ([docstring guide](docstring-guide.md)).
