"""Inference response for the existing offline workflow tests."""

import json

import respx


def register_inference_response() -> None:
    examples = [
        {"input_text": "My card was charged twice.", "output_text": "billing"},
        {"input_text": "The app crashes.", "output_text": "technical"},
        {"input_text": "Reset my password.", "output_text": "account"},
    ]
    content = json.dumps({"sample_io_pairs": examples})
    respx.post("https://inference.test/v1/chat/completions").respond(
        200, json={"choices": [{"message": {"content": content}}]}
    )
