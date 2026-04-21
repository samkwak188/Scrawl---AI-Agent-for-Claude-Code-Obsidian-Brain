"""
NemoClaw Browser Agents

browser-use powered agents for content discovery and extraction.
"""

from __future__ import annotations

from importlib import import_module

__all__ = ["DiscoveryAgent", "ExtractionAgent", "WebsiteResearchAgent"]

_EXPORTS = {
    "DiscoveryAgent": ("nemoclaw.agents.discovery", "DiscoveryAgent"),
    "ExtractionAgent": ("nemoclaw.agents.extraction", "ExtractionAgent"),
    "WebsiteResearchAgent": ("nemoclaw.agents.website", "WebsiteResearchAgent"),
}


def __getattr__(name: str):
    target = _EXPORTS.get(name)
    if not target:
        raise AttributeError(f"module 'nemoclaw.agents' has no attribute {name!r}")

    module_name, attr_name = target
    module = import_module(module_name)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value
