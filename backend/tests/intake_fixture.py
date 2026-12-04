"""Inference response for the existing offline workflow tests."""

import json

import respx

from app.pipeline.planner_agent import _fallback_task_spec
from app.schemas import UsageProfile


def register_inference_response() -> None:
    examples = [
        {"input_text": "My card was charged twice.", "output_text": "billing"},
        {"input_text": "The app crashes.", "output_text": "technical"},
        {"input_text": "Reset my password.", "output_text": "account"},
    ]
    spec = _fallback_task_spec("Classify support tickets", UsageProfile())
    content = json.dumps({
        "sample_io_pairs": examples,
        "task_spec": spec.model_dump(),
        "clarifying_questions": ["Are the three categories correct?"],
        "assistant_message": "Please review the examples.",
    })
    respx.post("https://inference.test/v1/chat/completions").respond(
        200, json={"choices": [{"message": {"content": content}}]}
    )
