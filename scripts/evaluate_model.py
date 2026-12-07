#!/usr/bin/env python3
"""Evaluate delivered MomenTUM models against their base model and a larger model.

Run from the repository root with the ``train`` extra installed, Ollama running and the
environment of local mode (``.env``):

    python scripts/evaluate_model.py --zip customer-support-email-classification-weights.zip

For every test row it asks each model for the JSON answer, with the system prompt that the
delivered model was trained with, greedy decoding and the same output budget. Models:

* each ``--zip``: the delivered LoRA adapter on its base model (base and revision from the ZIP);
* ``base``: the same base model without the adapter (what fine-tuning changed);
* ``--llm`` (default ``OPENAI_STRONG_MODEL``, e.g. ``qwen2.5:7b-instruct``): a larger general
  model through the OpenAI-compatible endpoint of ``.env``, zero-shot. ``--llm none`` skips it.

Metrics per model: valid JSON, exact match of the parsed object, accuracy of each key, a 95 %
Wilson interval for exact match, and mean latency per answer on this machine. The record goes
to ``report/data/evaluation.json`` with every prediction, so the report can quote it.
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import re
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

MAX_NEW_TOKENS = 48


def wilson(k: int, n: int, z: float = 1.959964) -> list[float]:
    """95 % Wilson score interval for k successes in n trials."""
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    centre = p + z * z / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [(centre - half) / (1 + z * z / n), (centre + half) / (1 + z * z / n)]


def parse_answer(text: str) -> dict | None:
    """The first JSON object in a model's answer, or None."""
    match = re.search(r"\{.*?\}", text, re.DOTALL)
    if not match:
        return None
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def score(name: str, predictions: list[dict]) -> dict:
    """Aggregate metrics for one model."""
    n = len(predictions)
    keys = sorted({k for p in predictions for k in p["expected"]})
    exact = sum(p["parsed"] == p["expected"] for p in predictions)
    result = {
        "model": name,
        "n": n,
        "valid_json": sum(p["parsed"] is not None for p in predictions) / n,
        "exact": exact / n,
        "exact_ci95": wilson(exact, n),
        "mean_latency_s": sum(p["seconds"] for p in predictions) / n,
    }
    for key in keys:
        result[f"{key}_accuracy"] = (
            sum((p["parsed"] or {}).get(key) == p["expected"][key] for p in predictions) / n
        )
    return result


def load_rows(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    return [{"input": r["input"], "expected": json.loads(r["output"])} for r in rows]


class LocalModel:
    """A base model from the Hub, optionally with a delivered LoRA adapter."""

    def __init__(self, base_id: str, revision: str | None, adapter: Path | None) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(
            adapter or base_id, revision=None if adapter else revision
        )
        model = AutoModelForCausalLM.from_pretrained(
            base_id, revision=revision, dtype=torch.float32
        )
        if adapter is not None:
            from peft import PeftModel

            model = PeftModel.from_pretrained(model, adapter)
        self.model = model.eval()

    def answer(self, system: str, text: str) -> str:
        prompt = self.tokenizer.apply_chat_template(
            [{"role": "system", "content": system}, {"role": "user", "content": text}],
            tokenize=False,
            add_generation_prompt=True,
        )
        inputs = self.tokenizer(prompt, return_tensors="pt", return_token_type_ids=False)
        with self.torch.no_grad():
            out = self.model.generate(
                **inputs,
                max_new_tokens=MAX_NEW_TOKENS,
                do_sample=False,
                pad_token_id=self.tokenizer.pad_token_id or self.tokenizer.eos_token_id,
            )
        return self.tokenizer.decode(
            out[0][inputs["input_ids"].shape[1] :], skip_special_tokens=True
        )


class RemoteModel:
    """A model behind an OpenAI-compatible chat endpoint (Ollama in local mode)."""

    def __init__(self, base_url: str, api_key: str, model: str) -> None:
        import httpx

        self.client = httpx.Client(timeout=300)
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.model = model

    def answer(self, system: str, text: str) -> str:
        body = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": MAX_NEW_TOKENS,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
        }
        resp = self.client.post(self.url, json=body, headers=self.headers)
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"] or ""


def run(name: str, model, system: str, rows: list[dict]) -> tuple[dict, list[dict]]:
    predictions = []
    for i, row in enumerate(rows, start=1):
        started = time.perf_counter()
        text = model.answer(system, row["input"])
        seconds = time.perf_counter() - started
        predictions.append(
            {
                "input": row["input"],
                "expected": row["expected"],
                "answer": text,
                "parsed": parse_answer(text),
                "seconds": round(seconds, 3),
            }
        )
        print(f"\r{name}: {i}/{len(rows)}", end="", flush=True)
    result = score(name, predictions)
    print(
        f"\r{name}: exact {result['exact']:.0%}, valid JSON {result['valid_json']:.0%}, "
        f"{result['mean_latency_s']:.2f} s per answer"
    )
    return result, predictions


def main() -> None:
    from momentum.config import Settings

    settings = Settings()
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--zip",
        action="append",
        required=True,
        type=Path,
        help="delivered model ZIP; repeat to compare several",
    )
    parser.add_argument(
        "--test", type=Path, default=ROOT / "examples" / "support-tickets-test.jsonl"
    )
    parser.add_argument(
        "--llm",
        default=settings.openai_strong_model,
        help="OpenAI-compatible model to compare with, or 'none'",
    )
    parser.add_argument("--out", type=Path, default=ROOT / "report" / "data" / "evaluation.json")
    args = parser.parse_args()

    import torch

    rows = load_rows(args.test)
    results, predictions, deliveries = [], {}, []
    system = base_id = revision = None
    with tempfile.TemporaryDirectory() as tmp:
        for index, archive in enumerate(args.zip):
            folder = Path(tmp) / f"zip{index}"
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(folder)
            adapter = next(folder.glob("*/adapter"))
            config = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
            train = [
                json.loads(x)
                for x in next(folder.glob("*/dataset/train.jsonl"))
                .read_text(encoding="utf-8")
                .splitlines()
                if x
            ]
            overlap = {r["input"] for r in rows} & {m["messages"][1]["content"] for m in train}
            if overlap:
                raise SystemExit(f"{len(overlap)} test rows are in the training set of {archive}")
            run_system = train[0]["messages"][0]["content"]
            if base_id is not None and config["base_model_name_or_path"] != base_id:
                raise SystemExit("All ZIPs must share the base model.")
            # Each adapter answers with the system prompt it was trained with; the base model and
            # the larger model get the prompt of the last ZIP.
            system, base_id, revision = (
                run_system,
                config["base_model_name_or_path"],
                config.get("revision"),
            )
            name = f"adapter:{archive.name}"
            result, preds = run(name, LocalModel(base_id, revision, adapter), system, rows)
            results.append(result | {"lora_r": config.get("r"), "train_rows": len(train)})
            predictions[name] = preds
            deliveries.append(
                {
                    "zip": archive.name,
                    "base_model": base_id,
                    "revision": revision,
                    "lora_r": config.get("r"),
                    "system_prompt": run_system,
                }
            )
    result, preds = run(f"base:{base_id}", LocalModel(base_id, revision, None), system, rows)
    results.append(result)
    predictions[f"base:{base_id}"] = preds
    if args.llm.lower() != "none":
        name = f"llm:{args.llm}"
        result, preds = run(
            name,
            RemoteModel(settings.openai_base_url, settings.openai_api_key, args.llm),
            system,
            rows,
        )
        results.append(result)
        predictions[name] = preds

    record = {
        "source": "scripts/evaluate_model.py",
        "test_set": str(args.test.relative_to(ROOT))
        if args.test.is_relative_to(ROOT)
        else str(args.test),
        "n_test": len(rows),
        "system_prompt_for_base_and_llm": system,
        "max_new_tokens": MAX_NEW_TOKENS,
        "machine": {
            "os": platform.system(),
            "python": platform.python_version(),
            "torch": torch.__version__,
            "device": "cuda" if torch.cuda.is_available() else "cpu",
        },
        "deliveries": deliveries,
        "results": results,
        "predictions": predictions,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
