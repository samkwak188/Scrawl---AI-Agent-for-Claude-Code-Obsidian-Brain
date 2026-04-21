"""Optional Agent Lightning hooks and rollout entrypoints (requires the `training` extra)."""

from __future__ import annotations

__all__ = [
    "agent_lightning_telemetry_enabled",
    "record_extraction_for_lightning",
    "record_analysis_for_lightning",
]

from nemoclaw.training.agent_lightning_hooks import (
    agent_lightning_telemetry_enabled,
    record_analysis_for_lightning,
    record_extraction_for_lightning,
)
