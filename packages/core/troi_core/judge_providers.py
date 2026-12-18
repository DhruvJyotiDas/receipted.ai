"""Optional LLM provider adapters for the structured judge. Off by default.

A provider is used only when the operator configures one (``TROI_LLM_PROVIDER=anthropic`` plus an API key from the
environment or secret store, never from chat or source code) **and** the workspace has opted in to the LLM judge.
The ``anthropic`` package is optional (``uv pip install anthropic``) and is imported lazily, so the basic
product has no dependency on it.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

# USD per million tokens (input, output). Configurable because prices change; used only for budget accounting.
DEFAULT_PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-sonnet-5-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-opus-5-5": (Decimal("4.00"), Decimal("20.00")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
}


class ProviderError(RuntimeError):
    pass


class AnthropicAdapter:
    """Messages API with structured JSON output. No tools are offered to the model."""

    name = "anthropic"

    def __init__(self, model: str, *, api_key: str | None = None, client: Any = None,
                 prices: Mapping[str, tuple[Decimal, Decimal]] | None = None, max_tokens: int = 2048):
        self.model, self.max_tokens = model, max_tokens
        self.prices = dict(prices or DEFAULT_PRICES)
        if client is None:
            try:
                import anthropic  # type: ignore[import-not-found]
            except ImportError as exc:  # pragma: no cover - depends on the optional extra
                raise ProviderError("the 'anthropic' package is not installed (uv pip install anthropic)") from exc
            client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
        self.client = client

    def cost(self, usage: Any) -> Decimal | None:
        price = self.prices.get(self.model)
        if price is None or usage is None:
            return None
        tokens_in = Decimal(getattr(usage, "input_tokens", 0) or 0)
        tokens_out = Decimal(getattr(usage, "output_tokens", 0) or 0)
        return (tokens_in * price[0] + tokens_out * price[1]) / Decimal(1_000_000)

    def complete_json(self, system: str, user: str, schema: Mapping[str, Any], *, timeout: float
                      ) -> tuple[str, Decimal | None]:
        response = self.client.with_options(timeout=timeout, max_retries=1).beta.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": dict(schema)}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        cost = self.cost(getattr(response, "usage", None))
        if getattr(response, "stop_reason", None) == "refusal":
            raise ProviderError("the model declined to review this transaction")
        if getattr(response, "stop_reason", None) == "max_tokens":
            raise ProviderError("the judge output was truncated")
        text = next((b.text for b in response.content if getattr(b, "type", None) == "text"), None)
        if text is None:
            raise ProviderError("the response contained no text output")
        return text, cost


def configured_adapter(provider: str, model: str, api_key: str) -> AnthropicAdapter | None:
    """The operator-configured adapter, or ``None`` when no provider is configured (the default)."""
    if provider in ("", "none"):
        return None
    if provider != "anthropic":
        raise ProviderError(f"unknown LLM provider {provider!r}")
    if not api_key:
        raise ProviderError("an LLM provider is configured but no API key is set (TROI_LLM_API_KEY)")
    return AnthropicAdapter(model, api_key=api_key)
