"""
Run SigNal extraction through Microsoft Agent Lightning ``Trainer.dev`` + ``Baseline``.

Requires: ``uv pip install agentlightning`` (declared outside ``pyproject.toml`` because of a psutil pin clash with ``browser-use``).

Example tasks file (JSONL, one JSON object per line)::

    {"url": "https://example.com/guide", "creator": "", "deep": false}

Usage::

    python -m nemoclaw.training.run_dev --config config.yaml --tasks tasks.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from nemoclaw.llm import PROVIDERS, _get_api_key
from nemoclaw.training.signal_rollout import get_signal_extraction_litagent
from nemoclaw.utils import load_config


def _load_jsonl_tasks(path: Path) -> list[dict]:
    rows: list[dict] = []
    for i, line in enumerate(path.read_text().splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as e:
            raise SystemExit(f"{path}:{i}: invalid JSON: {e}") from e
        if not isinstance(row, dict):
            raise SystemExit(f"{path}:{i}: each line must be a JSON object")
        rows.append(row)
    if not rows:
        raise SystemExit(f"No tasks in {path}")
    return rows


def _initial_llm_resource(cfg: dict):
    from agentlightning.types import LLM

    inf = cfg.get("inference", {})
    provider = inf.get("provider", "nvidia")
    model = inf.get("model") or PROVIDERS.get(provider, {}).get("default_model", "")
    if not model:
        raise SystemExit("config inference.model is missing")

    if provider == "nvidia":
        return LLM(
            endpoint=PROVIDERS["nvidia"]["base_url"],
            model=model,
            api_key=os.getenv("NVIDIA_API_KEY"),
        )
    if provider == "openai":
        return LLM(
            endpoint="https://api.openai.com/v1",
            model=model,
            api_key=os.getenv("OPENAI_API_KEY"),
        )
    if provider == "google":
        return LLM(
            endpoint="https://unused.local/google",
            model=model,
            api_key=_get_api_key("google"),
        )
    if provider == "anthropic":
        return LLM(
            endpoint="https://api.anthropic.com",
            model=model,
            api_key=os.getenv("ANTHROPIC_API_KEY"),
        )
    if provider == "ollama":
        return LLM(
            endpoint="http://localhost:11434/v1",
            model=model,
            api_key="ollama",
        )
    if provider == "compatible":
        base = (inf.get("base_url") or "http://localhost:8000/v1").rstrip("/")
        return LLM(
            endpoint=base,
            model=model,
            api_key=os.getenv("COMPATIBLE_API_KEY", "none"),
        )
    raise SystemExit(f"Unsupported inference.provider for run_dev: {provider}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Agent Lightning dev loop for SigNal URL extraction")
    p.add_argument("--config", default="config.yaml", help="Path to config.yaml")
    p.add_argument("--tasks", required=True, type=Path, help="JSONL file of {url, ...} tasks")
    args = p.parse_args(argv)

    try:
        from agentlightning import Trainer
        from agentlightning.tracer import DummyTracer
    except ImportError as e:
        raise SystemExit(
            "agentlightning is not installed. Run: uv pip install agentlightning\n"
            "(Omitted from pyproject.toml optional-deps due to psutil conflicts with browser-use.)"
        ) from e

    cfg_path = Path(args.config).resolve()
    cfg = load_config(cfg_path)
    tasks = _load_jsonl_tasks(args.tasks)
    cfg_str = str(cfg_path)
    for row in tasks:
        row.setdefault("config_path", cfg_str)

    agent = get_signal_extraction_litagent()
    trainer = Trainer(
        n_runners=1,
        max_rollouts=len(tasks),
        tracer=DummyTracer(),
        initial_resources={"default": _initial_llm_resource(cfg)},
    )
    trainer.dev(agent, train_dataset=tasks)


if __name__ == "__main__":
    main(sys.argv[1:])
