"""Model card shipped in every weights archive.

The card tells the customer what the archive holds and how to run the adapter, so that the
download is usable without the MomenTUM website.
"""

from __future__ import annotations

import json

from momentum.schemas import FineTuneRun


def build_model_card(
    run: FineTuneRun,
    *,
    base_model: str,
    revision: str | None,
    lora_rank: int | None,
    rows: dict[str, int],
) -> str:
    """Write the Markdown model card of a delivered adapter.

    Parameters
    ----------
    run : FineTuneRun
        The run whose adapter is packaged; its task specification supplies the task, the
        system prompt and the labels.
    base_model : str
        Hugging Face id (or local path) of the model the adapter was trained on.
    revision : str or None
        Commit of the base model, or a SHA-1 of its files for a local folder.
    lora_rank : int or None
        Rank of the adapter matrices, from ``adapter_config.json``.
    rows : dict of str to int
        Number of training and validation rows in the archive, keyed by split.

    Returns
    -------
    str
        The card, ready to be written as ``MODEL_CARD.md``.
    """
    spec = run.task_spec
    revision_line = f"Base model revision: `{revision}`\n" if revision else ""
    labels = ", ".join(f"`{label}`" for label in spec.target_labels) or "not fixed"
    rank = f"rank {lora_rank}" if lora_rank else "LoRA"
    system_prompt = json.dumps(spec.system_prompt, ensure_ascii=False)
    revision_arg = f', revision="{revision}"' if revision and "/" in base_model else ""
    data = ", ".join(f"{n} {split}" for split, n in rows.items() if n) or "not included"
    return f"""# {spec.title}

Base model: {base_model}
{revision_line}Adapter: {rank} LoRA, trained with MomenTUM (run `{run.run_id}`)

## What this is

A small model specialised in one task: {spec.domain or spec.title}. It reads one input and
answers in the format below, with no conversation around it. The archive holds a LoRA adapter,
a set of small weight matrices that are added to the base model above; the base model is
downloaded separately and is needed to run it.

- Output format: {spec.output_format}
- Labels: {labels}
- System prompt used in training (use the same one): {system_prompt}

## Contents

- `adapter/`: the adapter weights, its configuration and the tokenizer
- `dataset/`: the rows it was trained and validated on ({data})
- `train_slm.py`: the exact training script, to reproduce or continue the training

## How to use it

**In Python** (`pip install torch transformers peft`), from the unzipped folder:

```python
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

base = AutoModelForCausalLM.from_pretrained("{base_model}"{revision_arg})
model = PeftModel.from_pretrained(base, "adapter")
tokenizer = AutoTokenizer.from_pretrained("adapter")

messages = [
    {{"role": "system", "content": {system_prompt}}},
    {{"role": "user", "content": "<the input to process>"}},
]
ids = tokenizer.apply_chat_template(messages, add_generation_prompt=True, return_tensors="pt")
out = model.generate(ids, max_new_tokens=128, do_sample=False)
print(tokenizer.decode(out[0][ids.shape[1]:], skip_special_tokens=True))
```

**As a standalone model** for Ollama, LM Studio or llama.cpp: merge the adapter into the base
model, then convert the merged folder to GGUF with llama.cpp's `convert_hf_to_gguf.py` and
load that file (in Ollama, a `Modelfile` with `FROM ./model.gguf` and `ollama create`).

```python
model.merge_and_unload().save_pretrained("merged")
tokenizer.save_pretrained("merged")
```

**As an API**: servers such as vLLM load the base model and serve the adapter on top of it
(`--enable-lora --lora-modules task=adapter`).
"""
