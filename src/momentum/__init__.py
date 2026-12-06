"""MomenTUM: fine-tune a small language model for one task, from a plain-language brief.

The package is a FastAPI backend (:mod:`momentum.main`) that plans the model with a language
model, takes payment, curates a dataset, trains a LoRA adapter on a GPU worker and delivers it
as a ZIP. See the documentation in ``docs/`` for the architecture.
"""

__version__ = "0.4.0"
