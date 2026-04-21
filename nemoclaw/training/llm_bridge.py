"""Map Agent Lightning ``LLM`` resources to browser-use chat models."""

from __future__ import annotations

import os
from typing import Any

from nemoclaw.llm import PROVIDERS


def browser_llm_from_agl_resource(llm: Any, provider: str, config: dict | None = None) -> Any:
    """
    Build a browser-use LLM from a Lightning ``LLM`` resource and SigNal provider name.

    OpenAI-compatible providers use ``llm.endpoint`` / ``llm.model`` / ``llm.api_key``.
    Google uses ``ChatGoogle`` with ``llm.model`` (env keys unchanged).
    """
    config = config or {}
    if provider == "google":
        from browser_use import ChatGoogle

        return ChatGoogle(model=llm.model)

    from browser_use import ChatOpenAI

    if provider == "nvidia":
        base = (llm.endpoint or PROVIDERS["nvidia"]["base_url"] or "").rstrip("/")
        key = llm.api_key or os.getenv("NVIDIA_API_KEY", "")
        return ChatOpenAI(
            model=llm.model,
            base_url=base,
            api_key=key,
            timeout=300.0,
            max_completion_tokens=8192,
            temperature=0.1,
            frequency_penalty=0.0,
            add_schema_to_system_prompt=True,
            dont_force_structured_output=True,
            remove_min_items_from_schema=True,
            remove_defaults_from_schema=True,
        )

    if provider == "openai":
        key = llm.api_key or os.getenv("OPENAI_API_KEY", "")
        return ChatOpenAI(model=llm.model, api_key=key)

    if provider == "anthropic":
        from browser_use import ChatAnthropic

        key = llm.api_key or os.getenv("ANTHROPIC_API_KEY", "")
        return ChatAnthropic(model=llm.model, api_key=key)

    if provider == "ollama":
        return ChatOpenAI(
            model=llm.model,
            base_url=(llm.endpoint or "http://localhost:11434/v1").rstrip("/"),
            api_key=llm.api_key or "ollama",
        )

    if provider == "compatible":
        base_url = (llm.endpoint or "").rstrip("/") or (
            (config.get("inference") or {}).get("base_url") or "http://localhost:8000/v1"
        )
        key = llm.api_key or os.getenv("COMPATIBLE_API_KEY", "none")
        return ChatOpenAI(model=llm.model, base_url=base_url, api_key=key)

    raise ValueError(f"Unsupported inference.provider for Agent Lightning rollouts: {provider}")
