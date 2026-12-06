"""Inference responses shared by the offline workflow tests.

The planner fails closed: it accepts only three complete pricing proposals with exactly one
recommended tier. These fixtures therefore return the full contract, as a real provider must.
"""

import json

import httpx
import respx

from momentum.pipeline.planner_agent import _fallback_task_spec
from momentum.schemas import UsageProfile

_TIER_MODELS = {
    "lean": "Qwen/Qwen2.5-0.5B-Instruct",
    "balanced": "Qwen/Qwen2.5-1.5B-Instruct",
    "max_accuracy": "Qwen/Qwen2.5-3B-Instruct",
}


def complete_proposals(recommended: str = "balanced") -> list[dict]:
    """Return three proposals that satisfy every field the planner requires."""
    return [
        {
            "option_id": tier,
            "label": tier,
            "recommended": tier == recommended,
            "model_id": model_id,
            "target_dataset_examples": 96,
            "max_device_batch_size": 8,
            "use_spot_for_pilot": False,
            "serving_gpu": "L40S",
            "pilot_runs": 0,
            "estimated_gpu_hours": 0.4,
            "estimated_duration_minutes": 18,
            "data_strategy": "Use the confirmed examples and grounded sources.",
            "expected_accuracy_range": "85% - 90%",
            "tradeoffs": "Fixture proposal.",
            "lora_r": 16,
            "learning_rate": 0.0002,
            "epochs": 3,
        }
        for tier, model_id in _TIER_MODELS.items()
    ]


def register_inference_response(supervisor_action: str = "stop_early_success") -> None:
    examples = [
        {
            "input_text": "My card was charged twice.",
            "output_text": '{"category": "billing", "priority": "normal"}',
        },
        {
            "input_text": "The app crashes.",
            "output_text": '{"category": "technical", "priority": "normal"}',
        },
        {
            "input_text": "Reset my password.",
            "output_text": '{"category": "account", "priority": "normal"}',
        },
    ]
    spec = _fallback_task_spec("Classify support tickets", UsageProfile())
    content = json.dumps(
        {
            "sample_io_pairs": examples,
            "task_spec": spec.model_dump(),
            "clarifying_questions": ["Are the three categories correct?"],
            "assistant_message": "Please review the examples.",
            "io_confirmed": True,
            "generate_options": True,
            "option_proposals": complete_proposals(),
        }
    )
    supervisor = json.dumps(
        {"action": supervisor_action, "reasoning": "Fixture supervisor decision."}
    )

    def respond(request):
        system = json.loads(request.content)["messages"][0]["content"]
        body = supervisor if "Training Supervisor" in system else content
        return httpx.Response(200, json={"choices": [{"message": {"content": body}}]})

    respx.post("https://inference.test/v1/chat/completions").mock(side_effect=respond)
