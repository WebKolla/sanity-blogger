"""Claude client: Bedrock (bedrock-mantle) or the Claude API, same code path.

Every call asks for structured output (``output_config.format`` with a JSON
schema), so responses are always valid JSON matching the schema - no regex
scraping of free text and no silent fallbacks to placeholder content.
"""

from __future__ import annotations

import json
import time
from typing import Any

from .config import Settings
from .credentials import Credentials
from .log import Logger
from .metrics import Metrics


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(
        self,
        settings: Settings,
        credentials: Credentials,
        metrics: Metrics | None = None,
        log: Logger | None = None,
        client: Any = None,
    ):
        self.settings = settings
        self.credentials = credentials
        self.metrics = metrics
        self.log = log or Logger(component="llm")
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            if self.settings.llm_provider == "bedrock":
                from anthropic import AnthropicBedrockMantle

                self._client = AnthropicBedrockMantle(
                    aws_region=self.settings.aws_region,
                    max_retries=self.settings.llm_max_retries,
                    timeout=600.0,
                )
            else:
                from anthropic import Anthropic

                self._client = Anthropic(
                    api_key=self.credentials.require("anthropic_api_key"),
                    max_retries=self.settings.llm_max_retries,
                    timeout=600.0,
                )
        return self._client

    def structured(
        self,
        *,
        agent: str,
        system: str,
        prompt: str,
        schema: dict,
        max_tokens: int = 16000,
        effort: str = "medium",
    ) -> dict:
        """Run one request and return the JSON object that matches ``schema``."""
        models = [self.settings.model_id]
        if self.settings.fallback_model_id:
            models.append(self.settings.fallback_model_id)

        last_reason = None
        for model in models:
            message = self._call(model, system, prompt, schema, max_tokens, effort, agent)
            if message.stop_reason == "refusal":
                category = getattr(getattr(message, "stop_details", None), "category", None)
                last_reason = f"refusal (category={category})"
                self.log.warning("Model declined the request", model=model, category=category)
                continue
            if message.stop_reason == "max_tokens":
                raise LLMError(
                    f"{agent}: response hit max_tokens={max_tokens} before finishing; "
                    "raise max_tokens or shorten the requested article length"
                )
            text = next((b.text for b in message.content if getattr(b, "type", None) == "text"), None)
            if not text:
                raise LLMError(f"{agent}: response contained no text block")
            try:
                return json.loads(text)
            except json.JSONDecodeError as exc:
                raise LLMError(f"{agent}: structured output was not valid JSON: {exc}") from exc

        raise LLMError(f"{agent}: no model produced an answer ({last_reason})")

    def _call(self, model, system, prompt, schema, max_tokens, effort, agent):
        started = time.monotonic()
        params = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "output_config": {
                "effort": effort,
                "format": {"type": "json_schema", "schema": schema},
            },
        }
        # Streaming keeps long generations clear of HTTP timeouts.
        with self.client.messages.stream(**params) as stream:
            message = stream.get_final_message()

        usage = getattr(message, "usage", None)
        input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        cost = 0.0
        if self.metrics:
            cost = self.metrics.record_llm_usage(agent, model, input_tokens, output_tokens)
        self.log.info(
            "Claude call finished",
            agent=agent,
            model=model,
            stop_reason=message.stop_reason,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            est_cost_usd=round(cost, 4),
            seconds=round(time.monotonic() - started, 1),
        )
        return message


def object_schema(properties: dict, required: list[str] | None = None) -> dict:
    """JSON schema helper: closed object, every property required by default."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties) if required is None else required,
        "additionalProperties": False,
    }


STRING = {"type": "string"}
STRING_LIST = {"type": "array", "items": {"type": "string"}}
