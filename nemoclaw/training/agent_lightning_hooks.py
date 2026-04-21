"""
Inference-time hooks compatible with Microsoft Agent Lightning reward spans.

When ``agent_lightning.telemetry`` is true in config, successful extraction/analysis
paths call ``emit_reward`` so traces line up with Trainer rollouts. Requires
``pip install agentlightning`` (or the ``training`` extra).
"""

from __future__ import annotations

import os
import re
from typing import Any

from nemoclaw.models import KnowledgeNote, RawContent
from nemoclaw.training.env import AGL_ROLLOUT_ACTIVE_ENV


def _agl_section(config: dict | None) -> dict[str, Any]:
    if not config:
        return {}
    return dict(config.get("agent_lightning") or {})


def agent_lightning_telemetry_enabled(config: dict | None) -> bool:
    return bool(_agl_section(config).get("telemetry"))


def _inside_trainer_rollout() -> bool:
    """Skip duplicate rewards while ``signal_rollout`` runs (it emits the rollout reward)."""
    return os.environ.get(AGL_ROLLOUT_ACTIVE_ENV) == "1"


def _extraction_reward(raw: RawContent | None) -> float:
    if raw is None:
        return 0.0
    text = (raw.text or "").strip()
    if not text:
        return 0.05
    # Base signal: text length, capped at 50k (very long boilerplate should not dominate).
    base = min(1.0, 0.15 + 0.75 * (min(len(text), 50_000) / 50_000))
    # Structural bonuses reward content richness over raw verbosity.
    bonus = 0.0
    if re.search(r"^#{1,3}\s+\S", text, re.MULTILINE):  # has headings
        bonus += 0.04
    if "```" in text:  # has code blocks
        bonus += 0.04
    if re.search(r"^\s*[-*]\s+\S", text, re.MULTILINE):  # has bullet lists
        bonus += 0.02
    return min(1.0, base + bonus)


def _analysis_reward(note: KnowledgeNote | None) -> float:
    if note is None:
        return 0.0
    body = (note.deep_analysis or "").strip()
    if not body:
        return 0.35
    # Base signal: body length, capped at 12k.
    base = min(1.0, 0.35 + 0.55 * (min(len(body), 12_000) / 12_000))
    # Structural bonuses reward depth and completeness over length.
    bonus = 0.0
    h2_count = len(re.findall(r"^##\s+\S", body, re.MULTILINE))
    if h2_count >= 2:  # multiple distinct sections present
        bonus += 0.05
    if re.search(r"(?i)^##.*(limitation|caveat|drawback|weakness)", body, re.MULTILINE):
        bonus += 0.04  # limitations section exists
    if re.search(r"(?i)^##.*(how.to|step|workflow|setup|install|quickstart)", body, re.MULTILINE):
        bonus += 0.03  # actionable how-to section exists
    # Penalise very short analysis — likely a parse failure or empty filler.
    if len(body) < 400:
        bonus -= 0.10
    return min(1.0, max(0.0, base + bonus))


def record_extraction_for_lightning(
    config: dict | None,
    *,
    source_url: str,
    raw: RawContent | None,
    stage: str,
) -> None:
    if _inside_trainer_rollout():
        return
    if not agent_lightning_telemetry_enabled(config):
        return
    try:
        from agentlightning import emit_reward
    except ImportError:
        return
    try:
        emit_reward(
            _extraction_reward(raw),
            attributes={
                "signal.stage": stage,
                "signal.source_url": source_url[:2048],
                "signal.has_raw": raw is not None,
                "signal.text_len": len((raw.text or "") if raw else ""),
            },
        )
    except Exception:
        pass


def record_analysis_for_lightning(
    config: dict | None,
    *,
    raw: RawContent,
    note: KnowledgeNote | None,
) -> None:
    if _inside_trainer_rollout():
        return
    if not agent_lightning_telemetry_enabled(config):
        return
    try:
        from agentlightning import emit_reward
    except ImportError:
        return
    try:
        emit_reward(
            _analysis_reward(note),
            attributes={
                "signal.stage": "analysis",
                "signal.source_url": (raw.source_url or "")[:2048],
                "signal.source_type": raw.source_type,
                "signal.has_note": note is not None,
            },
        )
    except Exception:
        pass
