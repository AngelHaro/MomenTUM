"""JSON completions from the configured inference provider: Verda (Kimi), an OpenAI-compatible server or Anthropic."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from anthropic import AsyncAnthropic

from momentum.config import Settings

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """Raised when an LLM call fails or returns invalid structured output."""


class LLMOutputError(LLMError):
    """The provider returned an incomplete or invalid structured response."""


@dataclass(slots=True)
class TokenUsageStats:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost_usd: float = 0.0

    def add(self, prompt_tokens: int, completion_tokens: int) -> None:
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        # Kimi K3.1 Pro Verda Inference approx blended rate (~$0.60/1M in, $2.50/1M out)
        self.estimated_cost_usd = round(
            self.estimated_cost_usd
            + (prompt_tokens * 0.60 / 1_000_000.0)
            + (completion_tokens * 2.50 / 1_000_000.0),
            6,
        )


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Robustly parse a JSON object from an LLM response (handling markdown fences and prose)."""
    text = raw_text.strip()
    if not text:
        raise LLMOutputError("Empty LLM response when expecting JSON.")

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        try:
            parsed = json.loads(fenced.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError as exc:
            raise LLMOutputError(f"Could not parse JSON object from LLM output: {exc}") from exc

    raise LLMOutputError("No valid JSON object found in LLM output.")


class LLMClient:
    """Routes structured JSON completions to Verda Kimi K3.1 Pro (primary) or Anthropic Claude."""

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(90.0, connect=10.0),
        )
        self._anthropic: AsyncAnthropic | None = (
            AsyncAnthropic(api_key=settings.anthropic_api_key)
            if settings.anthropic_api_key
            else None
        )
        self.usage = TokenUsageStats()

    async def aclose(self) -> None:
        if self._anthropic is not None:
            await self._anthropic.close()
        if self._owns_client:
            await self._http.aclose()

    def resolve_provider(
        self,
        override: Literal["auto", "verda", "anthropic", "openai", "heuristic"] | None = None,
    ) -> Literal["verda", "anthropic", "openai", "heuristic"]:
        choice = override or self._settings.llm_provider
        if choice in {"verda", "auto"} and self._settings.verda_inference_api_key:
            return "verda"
        if choice == "anthropic" and self._settings.anthropic_api_key:
            return "anthropic"
        if choice == "openai" and self._settings.openai_base_url:
            return "openai"
        raise LLMError("Configured inference provider is unavailable.")

    @property
    def available(self) -> bool:
        """Whether a configured inference provider can serve requests."""
        try:
            self.resolve_provider()
        except LLMError:
            return False
        return True

    def resolve_model(
        self,
        *,
        tier: Literal["fast", "strong"] = "fast",
        override: Literal["auto", "verda", "anthropic", "openai", "heuristic"] | None = None,
    ) -> tuple[Literal["verda", "anthropic", "openai", "heuristic"], str]:
        provider = self.resolve_provider(override)
        if provider == "verda":
            model = (
                self._settings.verda_fast_model
                if tier == "fast"
                else self._settings.verda_strong_model
            )
            return "verda", model
        if provider == "anthropic":
            model = (
                self._settings.anthropic_fast_model
                if tier == "fast"
                else self._settings.anthropic_strong_model
            )
            return "anthropic", model
        if provider == "openai":
            model = (
                self._settings.openai_fast_model
                if tier == "fast"
                else self._settings.openai_strong_model
            )
            return "openai", model
        return "heuristic", "heuristic-v1"

    async def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        tier: Literal["fast", "strong"] = "fast",
        max_tokens: int = 3072,
        temperature: float = 0.1,
        reasoning_effort: Literal["none", "low", "high", "max"] | None = None,
        provider_override: Literal["auto", "verda", "anthropic", "openai", "heuristic"]
        | None = None,
    ) -> dict[str, Any]:
        """Request a structured JSON object from Verda Kimi K3.1 Pro (or Anthropic backup)."""
        provider, model = self.resolve_model(tier=tier, override=provider_override)
        if provider == "heuristic":
            raise LLMError("No LLM API key configured; heuristic mode active.")

        if provider == "openai":
            return await self._call_openai_compatible(
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
            )

        if provider == "verda":
            return await self._call_verda(
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=max_tokens,
                temperature=temperature,
                reasoning_effort=reasoning_effort,
            )

        return await self._call_anthropic(
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
        )

    async def _call_verda(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
        reasoning_effort: Literal["none", "low", "high", "max"] | None = None,
    ) -> dict[str, Any]:
        """Call Verda's OpenAI-compatible inference API (Kimi K3.1 Pro) with token accounting."""
        base = self._settings.verda_inference_base_url.rstrip("/")
        url = f"{base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._settings.verda_inference_api_key}",
            "Content-Type": "application/json",
        }
        effort = reasoning_effort or self._settings.verda_reasoning_effort
        # Kimi K3.1 Pro counts reasoning tokens inside max_tokens; enforce >= 3072
        effective_max_tokens = max(max_tokens, 3072) if effort != "none" else max_tokens
        payload: dict[str, Any] = {
            "model": model,
            "temperature": temperature,
            "max_tokens": effective_max_tokens,
            "reasoning_effort": effort,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            resp = await self._http.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            usage = data.get("usage") or {}
            self.usage.add(
                int(usage.get("prompt_tokens") or 0),
                int(usage.get("completion_tokens") or 0),
            )
            message = data["choices"][0]["message"]
            raw = message.get("content") or ""
        except Exception as exc:
            raise LLMError(f"Verda Kimi Inference API error ({model}): {exc}") from exc

        return extract_json_object(raw)

    async def _call_openai_compatible(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
    ) -> dict[str, Any]:
        """Call any OpenAI-compatible chat endpoint, such as Ollama, LM Studio or vLLM."""
        url = f"{self._settings.openai_base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self._settings.openai_api_key:
            headers["Authorization"] = f"Bearer {self._settings.openai_api_key}"
        payload: dict[str, Any] = {
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            resp = await self._http.post(
                url, json=payload, headers=headers, timeout=self._settings.openai_timeout_seconds
            )
            resp.raise_for_status()
            data = resp.json()
            usage = data.get("usage") or {}
            self.usage.add(
                int(usage.get("prompt_tokens") or 0),
                int(usage.get("completion_tokens") or 0),
            )
            raw = data["choices"][0]["message"].get("content") or ""
        except Exception as exc:
            raise LLMError(f"OpenAI-compatible inference error ({model} at {url}): {exc}") from exc

        return extract_json_object(raw)

    async def _call_anthropic(
        self,
        *,
        model: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
    ) -> dict[str, Any]:
        del temperature  # Anthropic SDK v2 omits temperature from messages.create()
        if self._anthropic is None:
            raise LLMError("Anthropic client not initialized (missing ANTHROPIC_API_KEY).")
        try:
            response = await self._anthropic.messages.create(
                model=model,
                max_tokens=max_tokens,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
            )
        except Exception as exc:
            raise LLMError(f"Anthropic API error ({model}): {exc}") from exc

        usage = getattr(response, "usage", None)
        if usage is not None:
            self.usage.add(
                int(getattr(usage, "input_tokens", 0) or 0),
                int(getattr(usage, "output_tokens", 0) or 0),
            )
        chunks = [
            block.text for block in response.content if getattr(block, "type", None) == "text"
        ]
        raw = "\n".join(chunks).strip()
        return extract_json_object(raw)
