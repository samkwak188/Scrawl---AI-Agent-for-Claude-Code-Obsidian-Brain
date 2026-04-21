"""
Agent Lightning ``llm_rollout`` for SigNal URL extraction.

Task payloads are plain dicts (also what ``Trainer`` / ``Baseline`` enqueue):

- ``url`` (required)
- ``creator`` (optional)
- ``deep`` (optional bool)
- ``config_path`` (optional str, default applied by ``run_dev``)
"""

from __future__ import annotations

import os
from typing import Any

from nemoclaw.agents.extraction import ExtractionAgent
from nemoclaw.orchestrator import _create_browser
from nemoclaw.training.env import AGL_ROLLOUT_ACTIVE_ENV
from nemoclaw.training.llm_bridge import browser_llm_from_agl_resource
from nemoclaw.utils import load_config


def _payload(task: Any) -> dict[str, Any]:
    if not isinstance(task, dict):
        raise TypeError(f"Expected dict task input, got {type(task)}")
    return task


def _rollout_reward(raw: Any) -> float:
    if raw is None:
        return 0.0
    text = (raw.text or "").strip()
    if not text:
        return 0.0
    return min(1.0, 0.15 + 0.85 * (min(len(text), 50_000) / 50_000))


def make_signal_extraction_litagent():
    """Import-time factory so missing ``agentlightning`` fails with a clear error."""
    from agentlightning import emit_reward, llm_rollout

    @llm_rollout
    async def signal_extraction_rollout(task: dict, llm: Any, rollout: Any = None) -> float:
        payload = _payload(task)
        url = (payload.get("url") or "").strip()
        if not url:
            emit_reward(0.0, attributes={"signal.error": "missing_url"})
            return 0.0

        cfg_path = payload.get("config_path") or "config.yaml"
        cfg = load_config(cfg_path)

        inference = cfg.get("inference", {})
        provider = inference.get("provider", "nvidia")
        creator = str(payload.get("creator") or "")
        deep = bool(payload.get("deep", False))

        browser_llm = browser_llm_from_agl_resource(llm, provider, cfg)
        browser = _create_browser(cfg)
        os.environ[AGL_ROLLOUT_ACTIVE_ENV] = "1"
        try:
            agent = ExtractionAgent(browser_llm, browser, cfg)
            raw = await agent.extract_from_url(url, creator=creator, deep=deep)
            reward = _rollout_reward(raw)
            emit_reward(
                reward,
                attributes={
                    "signal.stage": "rollout_extraction",
                    "signal.source_url": url[:2048],
                },
            )
            return reward
        finally:
            os.environ.pop(AGL_ROLLOUT_ACTIVE_ENV, None)
            try:
                await browser.close()
            except Exception:
                pass

    return signal_extraction_rollout


signal_extraction_litagent = None  # set on first access

__all__ = ["get_signal_extraction_litagent", "rollout_training_active"]


def rollout_training_active() -> bool:
    return os.environ.get(AGL_ROLLOUT_ACTIVE_ENV) == "1"


def get_signal_extraction_litagent():
    global signal_extraction_litagent
    if signal_extraction_litagent is None:
        signal_extraction_litagent = make_signal_extraction_litagent()
    return signal_extraction_litagent
