#!/usr/bin/env python3
"""
SigNal — AI Knowledge Acquisition Agent

Turn scattered social-media tech content into a permanent,
organized, searchable, local knowledge base.

Usage:
    python signal_cli.py discover --creators @techcreator1 @techcreator2
    python signal_cli.py extract --url https://github.com/browser-use/browser-use
    python signal_cli.py website --url https://playwright.dev/python/docs/intro
    python signal_cli.py instagram-native --url https://www.instagram.com/reel/XXXXXXXXXXX/
    python signal_cli.py session --config config.yaml
    python signal_cli.py providers
    python signal_cli.py stats

Inference routing inspired by NVIDIA NemoClaw.
Powered by NemoClaw engine + browser-use.
"""

from __future__ import annotations

import argparse
import logging
import os
import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

load_dotenv()

logging.basicConfig(
    level=getattr(logging, os.getenv("SIGNAL_LOG_LEVEL", "INFO").upper(), logging.INFO),
    format="%(levelname)s [%(name)s] %(message)s",
)

console = Console()

# ─── ASCII Banner ─────────────────────────────────────────

BANNER = r"""
[bold cyan]
 ███████╗██╗ ██████╗ ███╗   ██╗ █████╗ ██╗
 ██╔════╝██║██╔════╝ ████╗  ██║██╔══██╗██║
 ███████╗██║██║  ███╗██╔██╗ ██║███████║██║
 ╚════██║██║██║   ██║██║╚██╗██║██╔══██║██║
 ███████║██║╚██████╔╝██║ ╚████║██║  ██║███████╗
 ╚══════╝╚═╝ ╚═════╝ ╚═╝  ╚═══╝╚═╝  ╚═╝╚══════╝
[/]
[dim]AI Knowledge Acquisition Agent — powered by NemoClaw[/dim]
"""


def print_banner():
    console.print(BANNER)


# ─── Commands ─────────────────────────────────────────────


async def cmd_discover(args: argparse.Namespace) -> None:
    """Run discovery on Instagram creators."""
    from nemoclaw.orchestrator import NemoClawOrchestrator

    orch = NemoClawOrchestrator(config_path=args.config)
    report = await orch.run_session(creators=args.creators)

    if report.notes_created == 0:
        console.print("\n[yellow]No notes created in this session.[/]")
    else:
        console.print(f"\n[green]✓ Session complete — {report.notes_created} notes created.[/]")


async def cmd_website(args: argparse.Namespace) -> None:
    """Run the deep website research pipeline (browser-use + PDF merge + analysis)."""
    from nemoclaw.orchestrator import NemoClawOrchestrator

    orch = NemoClawOrchestrator(config_path=args.config)
    note = await orch.extract_website(args.url)

    if note:
        console.print(f"\n[green]✓ Website research complete.[/]")
        console.print(Panel(
            f"[bold]{note.title}[/]\n"
            f"Category: {note.category}\n"
            f"Quality: {note.quality_score:.2f}\n"
            f"Tags: {', '.join(note.tags)}",
            title="Research Note",
            border_style="green",
        ))
    else:
        console.print("\n[yellow]No note created — empty capture, low quality, or duplicate.[/]")


async def cmd_extract(args: argparse.Namespace) -> None:
    """Extract knowledge from a single URL."""
    from nemoclaw.orchestrator import NemoClawOrchestrator

    orch = NemoClawOrchestrator(config_path=args.config)
    note = await orch.extract_single(args.url)

    if note:
        console.print(f"\n[green]✓ Extraction complete.[/]")
        console.print(Panel(
            f"[bold]{note.title}[/]\n"
            f"Category: {note.category}\n"
            f"Quality: {note.quality_score:.2f}\n"
            f"Tags: {', '.join(note.tags)}",
            title="Extracted Note",
            border_style="green",
        ))
    else:
        console.print("\n[yellow]No note created — content may be low quality or a duplicate.[/]")


async def cmd_instagram_native(args: argparse.Namespace) -> None:
    """Run the Android/Appium native Instagram pipeline."""
    from nemoclaw.orchestrator import NemoClawOrchestrator

    orch = NemoClawOrchestrator(config_path=args.config)

    if args.status:
        status = await orch.get_instagram_native_status()
        lines = [
            f"Enabled: {status['enabled']}",
            f"Strategy: {status['strategy']}",
            f"Device: {status.get('device_serial') or 'none'}",
            f"ADB: {status.get('adb_path') or 'missing'}",
            f"Emulator: {status.get('emulator_path') or 'missing'}",
            f"Appium CLI: {status.get('appium_path') or 'missing'}",
            f"Appium Python Client: {'yes' if status.get('appium_python_client') else 'no'}",
            f"Ready: {status.get('ready')}",
        ]
        if status.get("issues"):
            lines.append("")
            lines.append("Issues:")
            lines.extend(f"- {item}" for item in status["issues"])
        console.print(Panel("\n".join(lines), title="Instagram Native Status", border_style="cyan"))
        return

    note = await orch.extract_instagram_native(args.url)
    if note:
        console.print(f"\n[green]✓ Native Instagram extraction complete.[/]")
        console.print(Panel(
            f"[bold]{note.title}[/]\n"
            f"Category: {note.category}\n"
            f"Quality: {note.quality_score:.2f}\n"
            f"Tags: {', '.join(note.tags)}",
            title="Extracted Note",
            border_style="green",
        ))
    else:
        console.print("\n[yellow]No note created from the native Instagram pipeline.[/]")


async def cmd_session(args: argparse.Namespace) -> None:
    """Run a full research session using config targets."""
    from nemoclaw.orchestrator import NemoClawOrchestrator

    orch = NemoClawOrchestrator(config_path=args.config)

    creators = args.creators if args.creators else None
    urls = args.urls if args.urls else None

    report = await orch.run_session(
        creators=creators,
        urls=urls,
        website_urls=args.website_urls,
        mark_urls_as_website=args.all_urls_website,
    )

    if report.notes_created == 0:
        console.print("\n[yellow]No notes created in this session.[/]")
    else:
        console.print(f"\n[green]✓ Session complete — {report.notes_created} notes created.[/]")


def cmd_stats(args: argparse.Namespace) -> None:
    """Show vault statistics."""
    from nemoclaw.vault import VaultManager
    from nemoclaw.utils import load_config
    from rich.table import Table

    config = load_config(args.config)
    vault = VaultManager(config["vault"]["path"])
    stats = vault.get_stats()

    table = Table(title="Vault Statistics", border_style="cyan")
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")

    table.add_row("Vault path", stats["vault_path"])
    table.add_row("Total notes", str(stats["total_notes"]))
    table.add_row("Index entries", str(stats["index_entries"]))

    if stats["by_category"]:
        table.add_section()
        for cat, count in sorted(stats["by_category"].items()):
            table.add_row(f"  {cat}", str(count))

    console.print(table)


def cmd_providers(args: argparse.Namespace) -> None:
    """Show available LLM providers and their status."""
    from nemoclaw.llm import PROVIDERS, detect_available_providers
    from nemoclaw.utils import load_config
    from rich.table import Table

    config = load_config(args.config)
    available = detect_available_providers()
    active_provider = config.get("inference", {}).get("provider", "google")
    active_model = config.get("inference", {}).get("model", "")

    table = Table(title="NemoClaw Inference Providers", border_style="cyan")
    table.add_column("Provider", style="bold")
    table.add_column("Status", justify="center")
    table.add_column("API Key Env")
    table.add_column("Models")

    for name, info in PROVIDERS.items():
        is_available = name in available
        is_active = name == active_provider

        status = "[green]● Active[/]" if is_active else ("[green]✓ Ready[/]" if is_available else "[dim]○ Not set[/]")
        key_env = info.get("key_env") or "[dim]none needed[/]"
        models = ", ".join(info["models"][:3]) if info["models"] else "[dim]auto-detect[/]"
        if len(info["models"]) > 3:
            models += f" (+{len(info['models']) - 3})"

        table.add_row(name, status, key_env, models)

    console.print(table)
    console.print(f"\n[dim]Active: {active_provider} / {active_model}[/]")
    if not available:
        console.print("[yellow]No providers detected! Set an API key in .env[/]")


# ─── CLI Parser ───────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="signal",
        description="SigNal — AI Knowledge Acquisition Agent",
    )
    parser.add_argument(
        "--config", "-c",
        default="config.yaml",
        help="Path to config.yaml (default: config.yaml)",
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # discover
    p_discover = subparsers.add_parser(
        "discover",
        help="Browse Instagram creators and discover valuable posts",
    )
    p_discover.add_argument(
        "--creators",
        nargs="+",
        required=True,
        help="Instagram handles to browse (e.g., @techcreator1 @techcreator2)",
    )

    # extract
    p_extract = subparsers.add_parser(
        "extract",
        help="Extract knowledge from a single URL",
    )
    p_extract.add_argument(
        "--url",
        required=True,
        help="URL to extract (GitHub repo, landing page, blog post, etc.)",
    )

    # website (deep site research)
    p_website = subparsers.add_parser(
        "website",
        help="Deep website research: full-page capture, browser agent, linked PDFs → vault",
    )
    p_website.add_argument(
        "--url",
        required=True,
        help="https URL to study (generic sites; YouTube/Reels route to existing pipelines)",
    )

    # instagram-native
    p_instagram_native = subparsers.add_parser(
        "instagram-native",
        help="Run the Android/Appium native Instagram pipeline",
    )
    p_instagram_native.add_argument(
        "--url",
        help="Instagram reel URL for the native-app pipeline",
    )
    p_instagram_native.add_argument(
        "--status",
        action="store_true",
        help="Show Android/Appium/Instagram native readiness instead of extracting",
    )

    # session
    p_session = subparsers.add_parser(
        "session",
        help="Run a full research session with configured targets",
    )
    p_session.add_argument(
        "--creators",
        nargs="*",
        default=None,
        help="Additional Instagram handles (merged with config targets)",
    )
    p_session.add_argument(
        "--urls",
        nargs="*",
        default=None,
        help="Additional URLs (merged with config targets)",
    )
    p_session.add_argument(
        "--website-urls",
        nargs="*",
        default=None,
        dest="website_urls",
        help="URLs to run through the website-research pipeline (merged with config targets.website_urls)",
    )
    p_session.add_argument(
        "--all-urls-website",
        action="store_true",
        dest="all_urls_website",
        help="Treat every URL from --urls (session CLI only) as a website-research target",
    )

    # stats
    subparsers.add_parser(
        "stats",
        help="Show vault statistics",
    )

    # providers
    subparsers.add_parser(
        "providers",
        help="Show available LLM providers and their status",
    )

    return parser


# ─── Main ─────────────────────────────────────────────────


def main():
    print_banner()

    parser = build_parser()
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    if args.command == "stats":
        cmd_stats(args)
    elif args.command == "providers":
        cmd_providers(args)
    elif args.command == "discover":
        asyncio.run(cmd_discover(args))
    elif args.command == "extract":
        asyncio.run(cmd_extract(args))
    elif args.command == "website":
        asyncio.run(cmd_website(args))
    elif args.command == "instagram-native":
        if not args.status and not args.url:
            parser.error("instagram-native requires --url unless --status is used")
        asyncio.run(cmd_instagram_native(args))
    elif args.command == "session":
        asyncio.run(cmd_session(args))
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
