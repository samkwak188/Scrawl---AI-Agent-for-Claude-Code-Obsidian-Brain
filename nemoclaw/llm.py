"""
NemoClaw Inference Router

Inspired by NVIDIA NemoClaw's provider-agnostic inference routing pattern.
The agent talks to the router — the router dispatches to whichever LLM
provider is configured: Google Gemini, OpenAI, Anthropic, NVIDIA Endpoints,
local Ollama, or any OpenAI-compatible server.

Key design from NemoClaw:
- Agent never connects to a provider directly
- Provider credentials stay on the host (env vars)
- Switch providers at runtime without restarting
- Validate provider before first request
"""

from __future__ import annotations

import json
import os
from typing import Any

from dotenv import load_dotenv
from rich.console import Console

load_dotenv()

console = Console()


# ─── Provider Registry ────────────────────────────────────
# Mirrors NemoClaw's supported providers from:
# https://docs.nvidia.com/nemoclaw/latest/inference/inference-options.html

PROVIDERS: dict[str, dict] = {
    "google": {
        "key_env": "GEMINI_API_KEY",
        "alt_key_env": "GOOGLE_API_KEY",  # browser-use also checks this
        "models": [
            "gemini-2.5-flash",
            "gemini-2.5-pro",
            "gemini-2.5-flash-lite",
            "gemini-3-flash-preview",
            "gemini-3.1-pro-preview",
            "gemini-3.1-flash-lite-preview",
        ],
        "default_model": "gemini-2.5-flash",
        "description": "Google Gemini — cheapest, fastest, 1M context",
    },
    "openai": {
        "key_env": "OPENAI_API_KEY",
        "models": [
            "gpt-5.4-mini",
            "gpt-5.4-nano",
            "gpt-5.4",
            "gpt-5.4-pro-2026-03-05",
        ],
        "default_model": "gpt-5.4-mini",
        "description": "OpenAI — reliable, broad compatibility",
    },
    "anthropic": {
        "key_env": "ANTHROPIC_API_KEY",
        "models": [
            "claude-sonnet-4-6",
            "claude-haiku-4-5",
            "claude-opus-4-6",
        ],
        "default_model": "claude-sonnet-4-6",
        "description": "Anthropic Claude — excellent reasoning and analysis",
    },
    "nvidia": {
        "key_env": "NVIDIA_API_KEY",
        "models": [
            "nvidia/nemotron-3-nano-30b-a3b",       # Fast: 3B active params, ideal for browser-use
            "nvidia/nemotron-3-super-120b-a12b",     # Thorough: 120B, ideal for analysis
            "nvidia/kimi-k2.5",
            "nvidia/glm-5",
            "nvidia/minimax-m2.5",
            "meta/llama-3.3-70b-instruct",
        ],
        "default_model": "nvidia/nemotron-3-nano-30b-a3b",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "description": "NVIDIA Endpoints — single key for everything, free 1000 req/day",
    },
    "ollama": {
        "key_env": None,  # No API key needed
        "models": [],     # Auto-detected
        "default_model": "llama3.1:8b",
        "base_url": "http://localhost:11434",
        "description": "Local Ollama — fully offline, no API key needed",
    },
    "compatible": {
        "key_env": "COMPATIBLE_API_KEY",
        "models": [],  # User-provided
        "default_model": None,
        "description": "Any OpenAI-compatible endpoint (OpenRouter, llama.cpp, etc.)",
    },
}


def _get_api_key(provider: str) -> str | None:
    """Retrieve the API key for a provider from environment variables."""
    info = PROVIDERS.get(provider, {})
    key = os.getenv(info.get("key_env", ""))
    if not key and "alt_key_env" in info:
        key = os.getenv(info.get("alt_key_env", ""))
    return key


def detect_available_providers() -> list[str]:
    """
    Auto-detect which providers have API keys configured.
    Returns a list of available provider names, ordered by preference.
    """
    available = []
    priority = ["nvidia", "google", "openai", "anthropic", "ollama", "compatible"]

    for p in priority:
        info = PROVIDERS[p]
        if p == "ollama":
            # Check if Ollama is running
            try:
                import urllib.request
                urllib.request.urlopen("http://localhost:11434/api/tags", timeout=2)
                available.append(p)
            except Exception:
                pass
        elif info.get("key_env"):
            key = os.getenv(info["key_env"], "")
            if not key and "alt_key_env" in info:
                key = os.getenv(info["alt_key_env"], "")
            if key:
                available.append(p)

    return available


def create_browser_llm(provider: str, model: str, config: dict | None = None) -> Any:
    """
    Create the LLM instance for browser-use agents.

    Routes through the NemoClaw-style provider system.
    Supports all 6 providers documented in NemoClaw's inference options.
    """
    if provider == "google":
        from browser_use import ChatGoogle
        return ChatGoogle(model=model)

    elif provider == "openai":
        from browser_use import ChatOpenAI
        return ChatOpenAI(model=model)

    elif provider == "anthropic":
        from browser_use import ChatAnthropic
        return ChatAnthropic(model=model)

    elif provider == "nvidia":
        from browser_use import ChatOpenAI
        return ChatOpenAI(
            model=model,
            base_url=PROVIDERS["nvidia"]["base_url"],
            api_key=os.getenv("NVIDIA_API_KEY", ""),
            timeout=300.0,
            max_completion_tokens=8192,
            temperature=0.1,
            frequency_penalty=0.0,
            add_schema_to_system_prompt=True,
            dont_force_structured_output=True,
            remove_min_items_from_schema=True,
            remove_defaults_from_schema=True,
        )

    elif provider == "ollama":
        # Ollama uses OpenAI-compatible endpoint
        from browser_use import ChatOpenAI
        return ChatOpenAI(
            model=model,
            base_url="http://localhost:11434/v1",
            api_key="ollama",  # Ollama doesn't need a key but the field can't be empty
        )

    elif provider == "compatible":
        # Generic OpenAI-compatible endpoint
        from browser_use import ChatOpenAI
        base_url = (config or {}).get("inference", {}).get("base_url", "http://localhost:8000/v1")
        return ChatOpenAI(
            model=model,
            base_url=base_url,
            api_key=os.getenv("COMPATIBLE_API_KEY", "none"),
        )

    else:
        raise ValueError(
            f"Unknown provider: '{provider}'. "
            f"Supported: {', '.join(PROVIDERS.keys())}"
        )


class InferenceRouter:
    """
    NemoClaw-style inference router.

    The agent talks to the router — the router dispatches to
    whichever LLM provider is configured. Supports runtime
    provider switching and auto-detection.

    Follows NemoClaw's architecture:
    - Agent → InferenceRouter → Provider
    - Credentials stay in env vars, never exposed to agents
    - Validate before first request
    """

    def __init__(self, provider: str = "google", model: str | None = None, config: dict | None = None):
        self.config = config or {}
        self.provider = provider
        self.model = model or PROVIDERS.get(provider, {}).get("default_model", "")
        self._llm: Any = None
        self._validated = False

    @classmethod
    def from_config(cls, config: dict) -> InferenceRouter:
        """Create an InferenceRouter from a config.yaml dict."""
        inference = config.get("inference", config.get("llm", {}))
        provider = inference.get("provider", "google")
        model = inference.get("analysis_model", inference.get("model"))
        return cls(provider=provider, model=model, config=config)

    @classmethod
    def auto_detect(cls, config: dict | None = None) -> InferenceRouter:
        """
        Auto-detect the best available provider.
        Priority: google → openai → anthropic → nvidia → ollama
        """
        available = detect_available_providers()
        if not available:
            console.print("[red]No LLM providers detected![/]")
            console.print("[dim]Set one of: GEMINI_API_KEY, OPENAI_API_KEY, ANTHROPIC_API_KEY, NVIDIA_API_KEY[/]")
            console.print("[dim]Or start Ollama for local inference.[/]")
            raise RuntimeError("No LLM provider available. Set an API key in .env")

        provider = available[0]
        console.print(f"[dim]Auto-detected provider: {provider} ({PROVIDERS[provider]['description']})[/]")
        return cls(provider=provider, config=config)

    def validate(self) -> bool:
        """
        Validate the provider is accessible before first use.
        Mirrors NemoClaw's provider validation step.
        """
        if self._validated:
            return True

        info = PROVIDERS.get(self.provider)
        if not info:
            console.print(f"[red]Unknown provider: {self.provider}[/]")
            return False

        # Check API key
        if self.provider not in ("ollama",):
            key_env = info.get("key_env", "")
            key = os.getenv(key_env, "")
            if not key and "alt_key_env" in info:
                key = os.getenv(info["alt_key_env"], "")
            if not key:
                console.print(f"[red]Missing API key: set {key_env} in .env[/]")
                return False

        self._validated = True
        return True

    def _get_llm(self) -> Any:
        """Lazy-initialize the LLM client."""
        if self._llm is None:
            if not self.validate():
                raise RuntimeError(f"Provider '{self.provider}' validation failed")
            self._llm = self._create_llm()
        return self._llm

    def _create_llm(self) -> Any:
        """Create the LangChain chat model for analysis tasks."""
        if self.provider == "google":
            from langchain_google_genai import ChatGoogleGenerativeAI
            return ChatGoogleGenerativeAI(
                model=self.model,
                google_api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"),
            )

        elif self.provider == "openai":
            from langchain_openai import ChatOpenAI
            return ChatOpenAI(model=self.model)

        elif self.provider == "anthropic":
            from langchain_anthropic import ChatAnthropic
            return ChatAnthropic(model=self.model)

        elif self.provider == "nvidia":
            # Use NVIDIA's official ChatNVIDIA for optimal compatibility
            # Falls back to ChatOpenAI with NVIDIA base_url if unavailable
            try:
                from langchain_nvidia_ai_endpoints import ChatNVIDIA
                return ChatNVIDIA(
                    model=self.model,
                    api_key=os.getenv("NVIDIA_API_KEY", ""),
                )
            except ImportError:
                from langchain_openai import ChatOpenAI
                return ChatOpenAI(
                    model=self.model,
                    base_url=PROVIDERS["nvidia"]["base_url"],
                    api_key=os.getenv("NVIDIA_API_KEY", ""),
                )

        elif self.provider == "ollama":
            from langchain_openai import ChatOpenAI
            return ChatOpenAI(
                model=self.model,
                base_url="http://localhost:11434/v1",
                api_key="ollama",
            )

        elif self.provider == "compatible":
            from langchain_openai import ChatOpenAI
            base_url = self.config.get("inference", {}).get("base_url", "http://localhost:8000/v1")
            return ChatOpenAI(
                model=self.model,
                base_url=base_url,
                api_key=os.getenv("COMPATIBLE_API_KEY", "none"),
            )

        raise ValueError(f"Cannot create LLM for provider: {self.provider}")

    def switch_provider(self, provider: str, model: str | None = None) -> None:
        """Switch to a different provider at runtime."""
        self.provider = provider
        self.model = model or PROVIDERS.get(provider, {}).get("default_model", "")
        self._llm = None
        self._validated = False
        console.print(f"[dim]Switched to: {provider} / {self.model}[/]")

    async def analyze(self, prompt: str) -> str:
        """Send an analysis prompt and return the text response."""
        from langchain_core.messages import HumanMessage

        llm = self._get_llm()
        messages = [HumanMessage(content=prompt)]
        response = await llm.ainvoke(messages)
        return response.content

    async def structured_analyze(self, prompt: str) -> dict:
        """
        Send a prompt expecting JSON output and parse the response.
        Handles common issues: markdown fences, partial JSON, etc.
        """
        def _parse_jsonish(raw_text: str) -> dict | None:
            cleaned = raw_text.strip()
            if cleaned.startswith("```json"):
                cleaned = cleaned[7:]
            elif cleaned.startswith("```"):
                cleaned = cleaned[3:]
            if cleaned.endswith("```"):
                cleaned = cleaned[:-3]
            cleaned = cleaned.strip()

            try:
                return json.loads(cleaned)
            except json.JSONDecodeError:
                start = cleaned.find('{')
                end = cleaned.rfind('}')
                if start != -1 and end != -1:
                    try:
                        return json.loads(cleaned[start:end + 1])
                    except json.JSONDecodeError:
                        return None
                return None

        raw = await self.analyze(prompt)
        parsed = _parse_jsonish(raw)
        if parsed is not None:
            return parsed

        repair_prompt = (
            "The following model output was intended to be JSON but is malformed or truncated.\n"
            "Repair it into a valid JSON object.\n"
            "Return ONLY JSON.\n"
            "Do not add commentary.\n"
            "If a field is incomplete, omit it instead of inventing content.\n\n"
            f"{raw[:6000]}"
        )
        repaired_raw = await self.analyze(repair_prompt)
        repaired = _parse_jsonish(repaired_raw)
        if repaired is not None:
            return repaired

        return {"error": "Failed to parse JSON", "raw_response": raw}

    def get_provider_info(self) -> dict:
        """Return current provider configuration for display."""
        info = PROVIDERS.get(self.provider, {})
        return {
            "provider": self.provider,
            "model": self.model,
            "description": info.get("description", "Unknown"),
            "validated": self._validated,
        }


# ─── Backward Compatibility ──────────────────────────────

# Keep NemoClawLLM as an alias for code that imports it
NemoClawLLM = InferenceRouter
