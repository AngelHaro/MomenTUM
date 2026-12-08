# COMMANDS.md

Every command runs from the repository root with the project environment active (`. .venv/bin/activate`), so `python` is the project's interpreter.

| Purpose | Command |
|---|---|
| Create the environment | `python3 -m venv .venv && . .venv/bin/activate` |
| Install (backend, tests, training, docs) | `python -m pip install -e ".[dev,train,docs]"` |
| Configure local mode | `cp .env.local.example .env` |
| Check the machine for local mode | `python scripts/check_local.py` |
| Run the backend and website | `python -m uvicorn momentum.main:app --port 8000` |
| Browser demo without a backend model | open `http://127.0.0.1:8000/?demo=1` |
| Tests (providers mocked) | `python -m pytest` |
| Real CPU training, end to end | `python -m pytest -m integration` |
| Lint | `python -m ruff check .` |
| Format (CI checks with `--check`) | `python -m ruff format .` |
| Docs (strict, as CI) | `python tools/build_docs.py --no-open` |
| Docs with live preview | `python tools/build_docs.py --live` |
| Rebuild the website from its sections | `python scripts/build_site.py` |
| Evaluate a delivered model on the held-out test set | `python scripts/evaluate_model.py --zip <model>.zip` |
| Record the local run the report quotes (needs `train`) | `python report/scripts/record_local_run.py` |
| Report numbers, tables and figures (needs `report`) | `python report/scripts/make_artifacts.py` |
| Report PDF (in `report/build/`) | `cd report && latexmk main.tex` |
| Technical primer of the report, in Spanish (in `report/primer/build/`) | `cd report/primer && latexmk primer.tex` |
| Plain-language walkthrough of the code, in Spanish (in `report/walkthrough/build/`) | `cd report/walkthrough && latexmk walkthrough.tex` |

Definition of done: tests, lint, format check and the docs build pass; the integration test passes after changes to training, the worker or local mode.
