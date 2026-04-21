#!/usr/bin/env python3
"""
SigNal GUI — Web Interface

A premium dark-mode web UI for the NemoClaw knowledge acquisition engine.
Same pipeline as the CLI, but accessible to non-technical users.

Usage:
    python signal_gui.py
    # Opens http://localhost:8765 in your browser
"""

from __future__ import annotations

import asyncio
import logging
import os
import webbrowser
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Any, Optional

import yaml
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

load_dotenv()

logging.basicConfig(
    level=getattr(logging, os.getenv("SIGNAL_LOG_LEVEL", "INFO").upper(), logging.INFO),
    format="%(levelname)s [%(name)s] %(message)s",
)

# ─── Paths ────────────────────────────────────────────────

PROJECT_DIR = Path(__file__).parent
GUI_DIR = PROJECT_DIR / "gui"
CONFIG_PATH = PROJECT_DIR / "config.yaml"


# ─── Lifespan ─────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Open browser on startup."""
    # Small delay to let uvicorn bind the port first
    async def open_browser():
        await asyncio.sleep(1.0)
        webbrowser.open("http://localhost:8765")
    asyncio.create_task(open_browser())
    yield


app = FastAPI(
    title="SigNal",
    description="AI Knowledge Acquisition Agent — Web UI",
    lifespan=lifespan,
)

# Serve static files (CSS, JS)
app.mount("/static", StaticFiles(directory=str(GUI_DIR)), name="static")


# ─── Request Models ───────────────────────────────────────

class ExtractRequest(BaseModel):
    url: str

class InstagramNativeExtractRequest(BaseModel):
    url: str

class DiscoverRequest(BaseModel):
    creators: list[str]

class SessionRequest(BaseModel):
    creators: Optional[list[str]] = None
    urls: Optional[list[str]] = None
    website_urls: Optional[list[str]] = None
    all_urls_website: bool = False

class SettingsRequest(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = None
    quality_threshold: Optional[float] = None
    rate_limit_seconds: Optional[int] = None
    vault_path: Optional[str] = None
    mode: Optional[str] = None
    instagram_native_enabled: Optional[bool] = None
    instagram_native_avd_name: Optional[str] = None
    instagram_native_appium_server_url: Optional[str] = None


# ─── HTML Entry ───────────────────────────────────────────

@app.get("/")
async def serve_index():
    """Serve the main HTML page."""
    return FileResponse(str(GUI_DIR / "index.html"))


# ─── API: Stats ───────────────────────────────────────────

@app.get("/api/stats")
async def get_stats():
    """Get vault statistics for the dashboard."""
    from nemoclaw.vault import VaultManager
    from nemoclaw.utils import load_config

    try:
        config = load_config(str(CONFIG_PATH))
        vault = VaultManager(config["vault"]["path"], auto_crosslink=False)
        stats = vault.get_stats()

        # Collect recent notes by scanning vault folders
        recent_notes = _get_recent_notes(vault.vault_path)

        return {
            "total_notes": stats["total_notes"],
            "by_category": stats["by_category"],
            "index_entries": stats["index_entries"],
            "vault_path": stats["vault_path"],
            "recent_notes": recent_notes,
        }
    except Exception as e:
        return {
            "total_notes": 0,
            "by_category": {},
            "index_entries": 0,
            "vault_path": "~/SigNal-Vault",
            "recent_notes": [],
        }


def _get_recent_notes(vault_path: Path, limit: int = 10) -> list[dict]:
    """Scan vault for recently modified .md files and extract frontmatter."""
    notes = []

    for folder in vault_path.iterdir():
        if not folder.is_dir() or folder.name.startswith((".", "_")):
            continue
        for md_file in folder.glob("*.md"):
            try:
                text = md_file.read_text(encoding="utf-8")
                meta = _parse_frontmatter(text)
                if meta:
                    meta["_mtime"] = md_file.stat().st_mtime
                    meta["_folder"] = folder.name
                    notes.append(meta)
            except Exception:
                pass

    # Sort by modification time (newest first)
    notes.sort(key=lambda n: n.get("_mtime", 0), reverse=True)

    # Return cleaned results
    return [
        {
            "title": n.get("title", n.get("_folder", "Untitled")),
            "category": n.get("category", "Resource"),
            "quality_score": float(n.get("quality_score", 0)),
            "discovered_from": n.get("discovered_from", ""),
            "source_url": n.get("source_url", ""),
        }
        for n in notes[:limit]
    ]


def _parse_frontmatter(text: str) -> dict | None:
    """Extract YAML frontmatter from a markdown file."""
    if not text.startswith("---"):
        return None
    try:
        end = text.index("---", 3)
        fm_text = text[3:end].strip()
        return yaml.safe_load(fm_text) or {}
    except (ValueError, yaml.YAMLError):
        return None


# ─── API: Extract ─────────────────────────────────────────

@app.post("/api/extract")
async def run_extract(req: ExtractRequest):
    """Extract knowledge from a single URL."""
    from nemoclaw.orchestrator import NemoClawOrchestrator

    try:
        orch = NemoClawOrchestrator(config_path=str(CONFIG_PATH))
        note = await orch.extract_single(req.url)

        if note:
            return {
                "status": "success",
                "note": {
                    "title": note.title,
                    "category": note.category,
                    "what_it_is": note.what_it_is,
                    "problem_it_solves": note.problem_it_solves,
                    "why_it_matters": note.why_it_matters,
                    "key_features": note.key_features,
                    "ideal_user": note.ideal_user,
                    "setup_difficulty": note.setup_difficulty,
                    "limitations": note.limitations,
                    "source_url": note.source_url,
                    "github_url": note.github_url,
                    "related_tools": note.related_tools,
                    "tags": note.tags,
                    "quality_score": note.quality_score,
                    "discovered_from": note.discovered_from,
                },
            }
        else:
            return {
                "status": "skipped",
                "note": None,
                "message": "Content below quality threshold or already in vault.",
            }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/website/extract")
async def run_website_extract(req: ExtractRequest):
    """Deep website research for a single URL (same payload shape as /api/extract)."""
    from nemoclaw.orchestrator import NemoClawOrchestrator

    try:
        orch = NemoClawOrchestrator(config_path=str(CONFIG_PATH))
        note = await orch.extract_website(req.url)

        if note:
            return {
                "status": "success",
                "note": {
                    "title": note.title,
                    "category": note.category,
                    "what_it_is": note.what_it_is,
                    "problem_it_solves": note.problem_it_solves,
                    "why_it_matters": note.why_it_matters,
                    "key_features": note.key_features,
                    "ideal_user": note.ideal_user,
                    "setup_difficulty": note.setup_difficulty,
                    "limitations": note.limitations,
                    "source_url": note.source_url,
                    "github_url": note.github_url,
                    "related_tools": note.related_tools,
                    "tags": note.tags,
                    "quality_score": note.quality_score,
                    "discovered_from": note.discovered_from,
                },
            }
        return {
            "status": "skipped",
            "note": None,
            "message": "Empty capture, below quality threshold, or duplicate.",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/instagram/native/status")
async def get_instagram_native_status():
    """Inspect local Android/Appium/Instagram native automation readiness."""
    from nemoclaw.orchestrator import NemoClawOrchestrator

    try:
        orch = NemoClawOrchestrator(config_path=str(CONFIG_PATH))
        return await orch.get_instagram_native_status()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/instagram/native/extract")
async def run_instagram_native_extract(req: InstagramNativeExtractRequest):
    """Extract an Instagram reel through the native Android/Appium pipeline."""
    from nemoclaw.orchestrator import NemoClawOrchestrator

    try:
        orch = NemoClawOrchestrator(config_path=str(CONFIG_PATH))
        note = await orch.extract_instagram_native(req.url)

        if note:
            return {
                "status": "success",
                "note": {
                    "title": note.title,
                    "category": note.category,
                    "what_it_is": note.what_it_is,
                    "problem_it_solves": note.problem_it_solves,
                    "why_it_matters": note.why_it_matters,
                    "key_features": note.key_features,
                    "ideal_user": note.ideal_user,
                    "setup_difficulty": note.setup_difficulty,
                    "limitations": note.limitations,
                    "source_url": note.source_url,
                    "github_url": note.github_url,
                    "related_tools": note.related_tools,
                    "tags": note.tags,
                    "quality_score": note.quality_score,
                    "discovered_from": note.discovered_from,
                },
            }

        return {
            "status": "skipped",
            "note": None,
            "message": "Native Instagram pipeline ran but produced no saved note.",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ─── API: Discover ────────────────────────────────────────

@app.post("/api/discover")
async def run_discover(req: DiscoverRequest):
    """Browse Instagram creators and discover tech content."""
    from nemoclaw.orchestrator import NemoClawOrchestrator

    try:
        orch = NemoClawOrchestrator(config_path=str(CONFIG_PATH))
        report = await orch.run_session(creators=req.creators)

        return {
            "status": "success",
            "report": {
                "targets_scanned": report.targets_scanned,
                "posts_discovered": report.posts_discovered,
                "notes_created": report.notes_created,
                "notes_skipped_duplicate": report.notes_skipped_duplicate,
                "notes_skipped_quality": report.notes_skipped_quality,
                "errors": report.errors,
            },
            "notes": [
                {
                    "title": n.title,
                    "category": n.category,
                    "quality_score": n.quality_score,
                    "discovered_from": n.discovered_from,
                    "source_url": n.source_url,
                }
                for n in report.notes
            ],
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ─── API: Session ─────────────────────────────────────────

@app.post("/api/session")
async def run_session(req: SessionRequest):
    """Run a full research session."""
    from nemoclaw.orchestrator import NemoClawOrchestrator

    try:
        orch = NemoClawOrchestrator(config_path=str(CONFIG_PATH))
        report = await orch.run_session(
            creators=req.creators,
            urls=req.urls,
            website_urls=req.website_urls,
            mark_urls_as_website=req.all_urls_website,
        )

        return {
            "status": "success",
            "report": {
                "targets_scanned": report.targets_scanned,
                "posts_discovered": report.posts_discovered,
                "notes_created": report.notes_created,
                "notes_skipped_duplicate": report.notes_skipped_duplicate,
                "notes_skipped_quality": report.notes_skipped_quality,
                "errors": report.errors,
            },
            "notes": [
                {
                    "title": n.title,
                    "category": n.category,
                    "quality_score": n.quality_score,
                    "discovered_from": n.discovered_from,
                    "source_url": n.source_url,
                }
                for n in report.notes
            ],
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ─── API: Providers ───────────────────────────────────────

@app.get("/api/providers")
async def get_providers():
    """List all available LLM providers and their status."""
    from nemoclaw.llm import PROVIDERS, detect_available_providers, InferenceRouter
    from nemoclaw.utils import load_config

    config = load_config(str(CONFIG_PATH))
    available = detect_available_providers()

    inference = config.get("inference", config.get("llm", {}))
    active_provider = inference.get("provider", "nvidia")
    active_model = inference.get("model", "")

    # Check if active provider is validated
    router = InferenceRouter(provider=active_provider, model=active_model, config=config)
    validated = router.validate()

    providers_list = []
    for name, info in PROVIDERS.items():
        providers_list.append({
            "name": name,
            "description": info.get("description", ""),
            "key_env": info.get("key_env"),
            "models": info.get("models", []),
            "default_model": info.get("default_model", ""),
            "available": name in available,
        })

    return {
        "providers": providers_list,
        "active_provider": active_provider,
        "active_model": active_model,
        "provider_validated": validated,
    }


# ─── API: Settings ────────────────────────────────────────

@app.get("/api/settings")
async def get_settings():
    """Get current configuration."""
    from nemoclaw.utils import load_config

    config = load_config(str(CONFIG_PATH))
    inference = config.get("inference", config.get("llm", {}))

    return {
        "provider": inference.get("provider", "nvidia"),
        "model": inference.get("model", ""),
        "quality_threshold": config.get("agent", {}).get("quality_threshold", 0.6),
        "rate_limit_seconds": config.get("agent", {}).get("rate_limit_seconds", 3),
        "vault_path": config.get("vault", {}).get("path", "~/SigNal-Vault"),
        "mode": config.get("agent", {}).get("mode", "safe"),
        "instagram_native_enabled": config.get("instagram_native", {}).get("enabled", False),
        "instagram_native_avd_name": config.get("instagram_native", {}).get("avd_name", "Pixel_8_API_34"),
        "instagram_native_appium_server_url": config.get("instagram_native", {}).get(
            "appium_server_url", "http://127.0.0.1:4723"
        ),
    }


@app.post("/api/settings")
async def save_settings(req: SettingsRequest):
    """Save configuration changes to config.yaml."""
    try:
        # Read current config
        with open(CONFIG_PATH, "r") as f:
            config = yaml.safe_load(f) or {}

        # Update inference section
        if "inference" not in config:
            config["inference"] = {}
        if req.provider is not None:
            config["inference"]["provider"] = req.provider
        if req.model is not None:
            config["inference"]["model"] = req.model
            config["inference"]["analysis_model"] = req.model

        # Update agent section
        if "agent" not in config:
            config["agent"] = {}
        if req.quality_threshold is not None:
            config["agent"]["quality_threshold"] = req.quality_threshold
        if req.rate_limit_seconds is not None:
            config["agent"]["rate_limit_seconds"] = req.rate_limit_seconds
        if req.mode is not None:
            config["agent"]["mode"] = req.mode

        if "instagram_native" not in config:
            config["instagram_native"] = {}
        if req.instagram_native_enabled is not None:
            config["instagram_native"]["enabled"] = req.instagram_native_enabled
        if req.instagram_native_avd_name is not None:
            config["instagram_native"]["avd_name"] = req.instagram_native_avd_name
        if req.instagram_native_appium_server_url is not None:
            config["instagram_native"]["appium_server_url"] = req.instagram_native_appium_server_url

        # Update vault section
        if "vault" not in config:
            config["vault"] = {}
        if req.vault_path is not None:
            config["vault"]["path"] = req.vault_path

        # Write back
        with open(CONFIG_PATH, "w") as f:
            yaml.dump(config, f, default_flow_style=False, sort_keys=False)

        return {"status": "saved"}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ─── Main ─────────────────────────────────────────────────

if __name__ == "__main__":
    print()
    print("  ╔═══════════════════════════════════════════╗")
    print("  ║   SigNal — AI Knowledge Agent             ║")
    print("  ║   Web UI running at http://localhost:8765  ║")
    print("  ╚═══════════════════════════════════════════╝")
    print()

    uvicorn.run(
        "signal_gui:app",
        host="127.0.0.1",
        port=8765,
        reload=False,
        log_level="info",
    )
