# Microsoft Agent Lightning integration — detailed changelog (April 2026)

Reference: [microsoft/agent-lightning](https://github.com/microsoft/agent-lightning).

> **Note:** On case-insensitive volumes, `changelog.md` and `CHANGELOG.md` resolve to the same path. This file is the dedicated Agent Lightning record; the main project changelog is **`CHANGELOG.md`** at the repo root.

---

## Summary: what changed

SigNal can now:

1. **Emit reward-style telemetry** during normal runs (optional), using Agent Lightning’s `emit_reward`, so extraction and analysis outcomes align with the same tracing model used for training.
2. **Run extraction as Lightning rollouts** via `@llm_rollout`, driven by `Trainer.dev` and a JSONL task file, with an `LLM` resource mapped into **browser-use** chat models.

No changes were made to the core Instagram Reels state machine (`reels.py`) for this feature.

---

## How this improves the workflow

| Before | After |
|--------|--------|
| Pipeline ran **one-shot**: extract → analyze → vault, with no standard hook for “how good was this step?” | With **`agent_lightning.telemetry: true`**, **numeric rewards + attributes** (URL, stage, text length, etc.) are recorded on extraction/analysis paths. |
| No in-repo path to exercise **Trainer + LitAgent + store** on SigNal’s own browser extraction | **`python -m nemoclaw.training.run_dev`** enqueues URL tasks, runs **Baseline** under **`Trainer.dev`**, and uses **`DummyTracer`** (no AgentOps required for local smoke tests). |
| Training examples assume a generic LLM agent | **`nemoclaw/training/llm_bridge.py`** maps Lightning **`LLM`** (`endpoint`, `model`, `api_key`) to **`browser_use`** `ChatOpenAI` / `ChatGoogle` / `ChatAnthropic` using the same provider names as `nemoclaw/llm.py`. |

**Limitation:** Full RL / APO “learning” still requires choosing an **Algorithm**, datasets, and often **LLMProxy** per upstream docs. This work adds **instrumentation + a dev rollout loop** for **URL extraction**, not a full training recipe by itself.

---

## Dependency choice (not in `pyproject.toml`)

Declaring `agentlightning` in optional extras broke **`uv lock`**: `agentlightning` → `agentops` → `psutil<7.0.1` vs `browser-use` → `psutil==7.2.2`.

**Install when needed:** `uv pip install agentlightning`

---

## Configuration (`config.yaml`)

```yaml
agent_lightning:
  telemetry: false   # true → emit_reward on extraction/analysis during normal runs
```

Comments in `config.yaml` also list the dev command and install line.

---

## New files

| Path | Purpose |
|------|---------|
| `nemoclaw/training/__init__.py` | Re-exports hook helpers. |
| `nemoclaw/training/env.py` | `AGL_ROLLOUT_ACTIVE_ENV` constant. |
| `nemoclaw/training/agent_lightning_hooks.py` | `record_extraction_for_lightning`, `record_analysis_for_lightning`, reward heuristics; skips when rollout env flag is set. |
| `nemoclaw/training/llm_bridge.py` | `browser_llm_from_agl_resource(...)`. |
| `nemoclaw/training/signal_rollout.py` | `get_signal_extraction_litagent()` — `@llm_rollout` wrapping `ExtractionAgent.extract_from_url`. |
| `nemoclaw/training/run_dev.py` | CLI for `Trainer.dev`. |
| `docs/agent-lightning.md` | This document. |

---

## Modified files

| Path | Change |
|------|--------|
| `config.yaml` | `agent_lightning` block + comments. |
| `nemoclaw/agents/extraction.py` | `_finalize_agent_lightning_extract`; called for **github**, **pdf**, **google_doc_export**, **select_all**, **browser_agent** exits. |
| `nemoclaw/analysis.py` | `_record_analysis_lightning`; quality reject, salvage paths, success path. |

---

## Environment variable

| Variable | Value | Effect |
|----------|-------|--------|
| `SIGNAL_AGENT_LIGHTNING_ROLLOUT` | `1` during `signal_rollout` | Per-stage extraction telemetry is skipped so rollout `emit_reward` is not duplicated. |

---

## CLI

```bash
uv pip install agentlightning
python -m nemoclaw.training.run_dev --config config.yaml --tasks tasks.jsonl
```

**JSONL task line example:**

```json
{"url": "https://example.com/guide", "creator": "", "deep": false}
```

Optional: `creator`, `deep`, `config_path` (injected by `run_dev` if omitted).

---

## Reward semantics (heuristic)

Proxy signals for tracing / experiments, not ground-truth labels. See `_extraction_reward` / `_analysis_reward` in `agent_lightning_hooks.py` and rollout logic in `signal_rollout.py`.

---

## Cross-reference

Main project history and workflows: **[CHANGELOG.md](../CHANGELOG.md)** (§5 summarizes Agent Lightning).
