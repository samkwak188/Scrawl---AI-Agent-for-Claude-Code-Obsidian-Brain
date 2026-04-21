"""
NemoClaw — AI Knowledge Acquisition Engine

The core engine that powers SigNal's knowledge discovery,
extraction, analysis, and organization pipeline.

Inference routing inspired by NVIDIA NemoClaw:
https://github.com/NVIDIA/NemoClaw
"""

from __future__ import annotations

from importlib import import_module

__all__ = [
    "NemoClawOrchestrator",
    "InferenceRouter",
    "NemoClawLLM",
    "KnowledgeNote",
    "DiscoveredPost",
    "RawContent",
    "SessionReport",
    "VaultManager",
    "AnalysisEngine",
    "DedupEngine",
]

_EXPORTS = {
    "NemoClawOrchestrator": ("nemoclaw.orchestrator", "NemoClawOrchestrator"),
    "InferenceRouter": ("nemoclaw.llm", "InferenceRouter"),
    "NemoClawLLM": ("nemoclaw.llm", "NemoClawLLM"),
    "KnowledgeNote": ("nemoclaw.models", "KnowledgeNote"),
    "DiscoveredPost": ("nemoclaw.models", "DiscoveredPost"),
    "RawContent": ("nemoclaw.models", "RawContent"),
    "SessionReport": ("nemoclaw.models", "SessionReport"),
    "VaultManager": ("nemoclaw.vault", "VaultManager"),
    "AnalysisEngine": ("nemoclaw.analysis", "AnalysisEngine"),
    "DedupEngine": ("nemoclaw.dedup", "DedupEngine"),
}


def __getattr__(name: str):
    target = _EXPORTS.get(name)
    if not target:
        raise AttributeError(f"module 'nemoclaw' has no attribute {name!r}")

    module_name, attr_name = target
    module = import_module(module_name)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value
