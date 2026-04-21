"""
NemoClaw Orchestrator

The central coordinator for the knowledge acquisition pipeline.
Manages the flow: Discovery → Extraction → Analysis → Dedup → Export.

Uses NemoClaw-style inference routing for provider-agnostic LLM access.
"""

from __future__ import annotations

import asyncio
from typing import Any, TYPE_CHECKING
from urllib.parse import urlparse

from rich.console import Console
from rich.panel import Panel

from nemoclaw.models import (
    DiscoveredPost,
    RawContent,
    KnowledgeNote,
    SessionReport,
)
from nemoclaw.analysis import AnalysisEngine
from nemoclaw.vault import VaultManager
from nemoclaw.llm import InferenceRouter, create_browser_llm, detect_available_providers, PROVIDERS
from nemoclaw.utils import (
    load_config,
    is_github_url,
    is_google_docs_document_url,
    is_youtube_url,
    is_instagram_reel,
    extract_youtube_urls_from_text,
    normalize_github_repo_url,
    normalize_google_docs_url,
    prioritize_native_followup_links,
)

if TYPE_CHECKING:
    from browser_use import Browser
    from nemoclaw.agents.extraction import ExtractionAgent

console = Console()


def _create_browser(config: dict) -> "Browser":
    """Create the browser-use Browser instance."""
    from browser_use import Browser

    browser_config = config.get("browser", {})

    if browser_config.get("use_real_profile", True):
        # Use existing Chrome profile for pre-authenticated sessions
        profile = None
        try:
            profiles = Browser.list_chrome_profiles()
            if profiles:
                profile = profiles[0]["directory"]
            return Browser.from_system_chrome(profile_directory=profile)
        except Exception:
            # Fallback: try without specifying profile
            try:
                return Browser.from_system_chrome()
            except Exception:
                console.print("[yellow]Could not connect to Chrome profile, using isolated browser[/]")
                window_size = browser_config.get("window_size", {"width": 1280, "height": 900})
                return Browser(
                    headless=browser_config.get("headless", False),
                    window_size=window_size,
                )
    else:
        # Isolated browser
        window_size = browser_config.get("window_size", {"width": 1280, "height": 900})
        return Browser(
            headless=browser_config.get("headless", False),
            window_size=window_size,
        )


def _is_native_followup_link(url: str) -> bool:
    """True for off-Meta http(s) destinations (hostname suffix match, not substring)."""
    raw = (url or "").strip()
    if not raw.lower().startswith("http"):
        return False
    try:
        host = (urlparse(raw).hostname or "").lower().strip(".")
    except Exception:
        return False
    if not host:
        return False
    blocked_suffixes = (
        "instagram.com",
        "facebook.com",
        "fb.com",
        "fb.me",
        "messenger.com",
        "meta.com",
        "threads.net",
        "threads.com",
        "cdninstagram.com",
    )
    for suf in blocked_suffixes:
        if host == suf or host.endswith("." + suf):
            return False
    return True


class NemoClawOrchestrator:
    """
    Core NemoClaw engine that orchestrates the knowledge acquisition pipeline.

    Pipeline stages:
    1. Discovery — browse targets, identify valuable posts
    2. Extraction — follow links, retrieve actual content
    3. Analysis — distill content into structured notes
    4. Dedup — check against existing vault
    5. Export — write notes to Obsidian vault

    Uses NemoClaw-style inference routing — the agent talks to the
    InferenceRouter, which dispatches to whichever LLM provider is
    configured (Google, OpenAI, Anthropic, NVIDIA, Ollama, etc.)
    """

    def __init__(self, config_path: str = "config.yaml"):
        self.config = load_config(config_path)
        auto_crosslink = self.config.get("vault", {}).get("auto_crosslink", True)
        self.vault = VaultManager(self.config["vault"]["path"], auto_crosslink=auto_crosslink)

        # ─── Inference setup (NemoClaw-style routing) ─────
        inference_config = self.config.get("inference", self.config.get("llm", {}))
        self.provider = inference_config.get("provider", "google")
        self.model = inference_config.get("model", "gemini-2.5-flash")
        self.analysis_model = inference_config.get("analysis_model", self.model)

        # Create the analysis router (separate from browser-use LLM)
        self.router = InferenceRouter(
            provider=self.provider,
            model=self.analysis_model,
            config=self.config,
        )

        # Validate provider
        if not self.router.validate():
            # Try auto-detection
            console.print("[yellow]Configured provider unavailable, auto-detecting...[/]")
            self.router = InferenceRouter.auto_detect(config=self.config)
            self.provider = self.router.provider
            self.model = self.router.model

        self.analysis_engine = AnalysisEngine(
            llm=self.router,
            quality_threshold=self.config["agent"].get("quality_threshold", 0.6),
        )

    async def run_session(
        self,
        creators: list[str] | None = None,
        urls: list[str] | None = None,
        website_urls: list[str] | None = None,
        mark_urls_as_website: bool = False,
    ) -> SessionReport:
        """
        Execute a full research session.

        Processes both Instagram creators (discovery + extraction) and
        direct URLs (extraction only).
        """
        report = SessionReport()

        # Merge with config targets
        ig_targets = list(creators or []) + self.config.get("targets", {}).get("instagram", [])
        url_targets = list(urls or []) + self.config.get("targets", {}).get("urls", [])
        website_cfg = self.config.get("targets", {}).get("website_urls") or []
        website_set = {str(u).strip() for u in website_cfg if str(u).strip()}
        website_set.update(str(u).strip() for u in (website_urls or []) if str(u).strip())
        if mark_urls_as_website:
            website_set.update(str(u).strip() for u in (urls or []) if str(u).strip())

        # Show session info with provider details
        provider_info = self.router.get_provider_info()
        console.print(Panel.fit(
            f"[bold cyan]NemoClaw Research Session[/]\n\n"
            f"Provider: {provider_info['provider']} / {provider_info['model']}\n"
            f"Instagram targets: {len(ig_targets)}\n"
            f"URL targets: {len(url_targets)}\n"
            f"Mode: {self.config['agent']['mode']}\n"
            f"Quality threshold: {self.config['agent']['quality_threshold']}",
            border_style="cyan",
        ))

        # Create browser-use LLM and browser
        browser_llm = create_browser_llm(self.provider, self.model, self.config)
        browser = _create_browser(self.config)

        try:
            from nemoclaw.agents.discovery import DiscoveryAgent
            from nemoclaw.agents.extraction import ExtractionAgent

            discovery = DiscoveryAgent(browser_llm, browser, self.config)
            extraction = ExtractionAgent(browser_llm, browser, self.config)
            rate_limit = self.config["agent"].get("rate_limit_seconds", 3)

            # ─── Phase 1: Process Instagram creators ──────────
            for handle in ig_targets:
                report.targets_scanned += 1
                console.print(f"\n[bold magenta]→ Discovering: @{handle.lstrip('@')}[/]")

                try:
                    posts = await discovery.browse_creator(handle)
                    report.posts_discovered += len(posts)

                    console.print(f"  Found [green]{len(posts)}[/] valuable posts")

                    for post in posts:
                        await self._process_discovered_post(
                            post, extraction, report
                        )
                        await asyncio.sleep(rate_limit)

                except Exception as e:
                    error_msg = f"Discovery failed for @{handle}: {e}"
                    report.errors.append(error_msg)
                    console.print(f"  [red]Error: {e}[/]")

            # ─── Phase 2: Process direct URLs ─────────────────
            for url in url_targets:
                report.targets_scanned += 1
                ukey = str(url).strip()
                use_website = ukey in website_set
                label = "Website research" if use_website else "Extracting"
                console.print(f"\n[bold magenta]→ {label}: {url}[/]")

                try:
                    if use_website:
                        await self._process_website_url(
                            url, extraction, report, browser_llm=browser_llm, browser=browser
                        )
                    else:
                        await self._process_url(url, extraction, report, browser_llm=browser_llm, browser=browser)
                    await asyncio.sleep(rate_limit)
                except Exception as e:
                    error_msg = f"Extraction failed for {url}: {e}"
                    report.errors.append(error_msg)
                    console.print(f"  [red]Error: {e}[/]")

        finally:
            # Always close the browser
            try:
                await browser.close()
            except Exception:
                pass

        # Finalize report
        report.finalize()

        # Save session report to vault
        report_path = self.vault.save_session_report(report)
        console.print(f"\n[dim]Session report saved: {report_path}[/]")

        # Print summary
        self._print_summary(report)

        return report

    async def extract_single(self, url: str) -> KnowledgeNote | None:
        """
        Extract knowledge from a single URL.

        Routes automatically:
          - YouTube URLs  → transcript + metadata pipeline (no browser needed)
          - Instagram Reels → ReelsAgent (browser + optional ghost engage)
          - Everything else → ExtractionAgent (browser)
        """
        url_type = (
            "YouTube" if is_youtube_url(url)
            else "Instagram Reel" if is_instagram_reel(url)
            else "URL"
        )
        console.print(Panel.fit(
            f"[bold cyan]NemoClaw Extract[/]\n\n"
            f"Type: {url_type}\n"
            f"URL: {url}\n"
            f"Provider: {self.provider} / {self.model}\n"
            f"Analysis: {self.analysis_model}",
            border_style="cyan",
        ))

        # ── YouTube: no browser required ──────────────────────────────────
        if is_youtube_url(url):
            return await self._extract_youtube(url)

        # ── Instagram Reels: browser + optional ghost engage ──────────────
        if is_instagram_reel(url):
            browser_llm = create_browser_llm(self.provider, self.model, self.config)
            browser = _create_browser(self.config)
            try:
                return await self._extract_reel(url, browser_llm, browser)
            finally:
                try:
                    await browser.close()
                except Exception:
                    pass

        # ── Generic URL: browser extraction ───────────────────────────────
        browser_llm = create_browser_llm(self.provider, self.model, self.config)
        browser = _create_browser(self.config)

        try:
            from nemoclaw.agents.extraction import ExtractionAgent

            extraction = ExtractionAgent(browser_llm, browser, self.config)

            console.print("[dim]Extracting content...[/]")
            raw = await extraction.extract_from_url(url)

            if not raw:
                console.print("[yellow]No content extracted.[/]")
                return None

            console.print("[dim]Analyzing content...[/]")
            note = await self.analysis_engine.analyze(raw)

            if not note:
                console.print("[yellow]Content failed quality threshold.[/]")
                return None

            filepath = self.vault.save_note(note)
            if filepath:
                console.print(f"[green]✓ Note saved: {filepath}[/]")
            else:
                console.print("[yellow]Duplicate — already in vault.[/]")

            return note

        finally:
            try:
                await browser.close()
            except Exception:
                pass

    async def extract_website(self, url: str) -> KnowledgeNote | None:
        """
        Deep website research: select-all capture + browser-use pass + linked PDF text,
        then analysis → vault. Uses the configured inference provider (not OpenAI-specific).

        YouTube and Instagram Reels URLs are routed to their existing pipelines.
        """
        url_type = (
            "YouTube" if is_youtube_url(url)
            else "Instagram Reel" if is_instagram_reel(url)
            else "Website research"
        )
        console.print(Panel.fit(
            f"[bold cyan]NemoClaw Website Research[/]\n\n"
            f"Type: {url_type}\n"
            f"URL: {url}\n"
            f"Provider: {self.provider} / {self.model}\n"
            f"Analysis: {self.analysis_model}",
            border_style="cyan",
        ))

        if is_youtube_url(url):
            console.print("[dim]Routing to YouTube transcript pipeline.[/]")
            return await self._extract_youtube(url)

        if is_instagram_reel(url):
            console.print("[dim]Routing to Instagram Reels pipeline.[/]")
            browser_llm = create_browser_llm(self.provider, self.model, self.config)
            browser = _create_browser(self.config)
            try:
                return await self._extract_reel(url, browser_llm, browser)
            finally:
                try:
                    await browser.close()
                except Exception:
                    pass

        browser_llm = create_browser_llm(self.provider, self.model, self.config)
        browser = _create_browser(self.config)

        try:
            from nemoclaw.agents.website import WebsiteResearchAgent

            wresearch = WebsiteResearchAgent(browser_llm, browser, self.config)
            console.print("[dim]Capturing site (full page + agent + PDFs)...[/]")
            raw = await wresearch.extract(url)

            if not raw:
                console.print("[yellow]No content captured from website pipeline.[/]")
                return None

            console.print("[dim]Analyzing captured material...[/]")
            note = await self.analysis_engine.analyze(raw)

            if not note:
                console.print("[yellow]Content failed quality threshold.[/]")
                return None

            filepath = self.vault.save_note(note)
            if filepath:
                console.print(f"[green]✓ Note saved: {filepath}[/]")
            else:
                console.print("[yellow]Duplicate — already in vault.[/]")

            return note

        finally:
            try:
                await browser.close()
            except Exception:
                pass

    async def get_instagram_native_status(self) -> dict[str, Any]:
        """Inspect the Android/Appium/native Instagram stack."""
        from nemoclaw.agents.instagram_native import InstagramNativeAgent

        agent = InstagramNativeAgent(self.config)
        status = await agent.get_status()
        return status.to_dict()

    async def extract_instagram_native(self, url: str) -> KnowledgeNote | None:
        """
        Run the separate native-app Instagram pipeline.

        This keeps the existing Playwright-based Reel workflow intact and adds a
        second Android/Appium path for native-only DM surfaces.
        """
        from nemoclaw.agents.instagram_native import InstagramNativeAgent

        console.print(Panel.fit(
            f"[bold cyan]SigNal Instagram Native Extract[/]\n\n"
            f"Type: Instagram Reel (hybrid: browser engage + native DM)\n"
            f"URL: {url}\n"
            f"Provider: {self.provider} / {self.model}\n"
            f"Analysis: {self.analysis_model}",
            border_style="cyan",
        ))

        console.print(
            "[dim]Phase 1: browser comment/follow (when enabled) | "
            "Phase 2: emulator DMs/CTAs | Phase 3: browser link study[/]"
        )
        agent = InstagramNativeAgent(self.config)
        raw = await agent.extract(url)

        if not raw:
            console.print("[yellow]No content extracted from native Instagram pipeline.[/]")
            return None

        native_cfg = self.config.get("instagram_native", {})
        follow_native_links = bool(native_cfg.get("follow_native_links", True))
        max_link_studies = int(native_cfg.get("max_link_studies", 8))
        deep_native = bool(native_cfg.get("deep_native_link_study", True))

        if not follow_native_links:
            native_links = []
        elif raw.source_type == "instagram_dm_native":
            native_links = list(
                dict.fromkeys(raw.instagram_native_clipboard_urls or [])
            )[:max_link_studies]
            if not native_links:
                console.print(
                    "[dim]Instagram native: no ⋮→Copy link clipboard URL — "
                    "skipping Phase 3 desktop browser (no scraped/fallback links).[/]"
                )
        else:
            native_links = prioritize_native_followup_links(
                [link for link in raw.links if _is_native_followup_link(link)]
            )
        if follow_native_links and native_links:
            console.print(
                f"[dim]Phase 3: desktop browser — navigate to captured URL; "
                f"GitHub=HTTP/repo_study, YouTube=transcript, else select-all+clipboard text then analysis LLM "
                f"(browser-use agent is fallback only). Up to {min(len(native_links), max_link_studies)} link(s).[/]"
            )
            for i, u in enumerate(native_links[:max_link_studies], start=1):
                console.print(f"[dim]  {i}. {u}[/]")
            browser_llm = create_browser_llm(self.provider, self.model, self.config)
            from nemoclaw.agents.extraction import ExtractionAgent, _try_fetch_pdf_sync
            from nemoclaw.agents.youtube import extract_youtube

            enriched_parts: list[str] = []
            extra_links: list[str] = []

            for link in native_links[:max_link_studies]:
                browser = None
                phase3_url = normalize_github_repo_url(link) if is_github_url(link) else link
                if is_google_docs_document_url(phase3_url):
                    phase3_url = normalize_google_docs_url(phase3_url)
                try:
                    if is_youtube_url(link):
                        yt_raw = await extract_youtube(link)
                        if yt_raw and yt_raw.text:
                            enriched_parts.append(
                                f"--- NATIVE LINKED YOUTUBE: {yt_raw.title or link} ---\n{yt_raw.text}"
                            )
                            extra_links.append(link)
                        continue

                    browser = _create_browser(self.config)
                    try:
                        await browser.navigate_to(phase3_url, new_tab=False)
                        console.print(f"[dim]Phase 3: opened desktop browser on {phase3_url}[/]")
                    except Exception as nav_exc:
                        console.print(
                            f"[yellow]Phase 3 browser navigation failed for {phase3_url}: {nav_exc}[/]"
                        )

                    if is_github_url(link):
                        from nemoclaw.agents.github_repo import extract_github_repo

                        gh_raw = await extract_github_repo(
                            phase3_url, creator=raw.creator, config=self.config
                        )
                        if gh_raw and gh_raw.text.strip():
                            enriched_parts.append(
                                f"--- NATIVE LINKED GITHUB: {gh_raw.title or phase3_url} ---\n{gh_raw.text}"
                            )
                            extra_links.extend(gh_raw.links or [])
                            extra_links.append(phase3_url)
                        continue

                    extraction = ExtractionAgent(browser_llm, browser, self.config)
                    try:
                        use_deep = deep_native
                        linked_raw = await extraction.extract_from_url(
                            phase3_url, creator=raw.creator, deep=use_deep
                        )
                        if linked_raw and linked_raw.text:
                            enriched_parts.append(
                                f"--- NATIVE LINKED CONTENT: {linked_raw.title or phase3_url} ---\n{linked_raw.text}"
                            )
                            extra_links.extend(linked_raw.links or [])
                            extra_links.append(phase3_url)

                            blob = linked_raw.text + "\n" + "\n".join(linked_raw.links or [])
                            for yu in extract_youtube_urls_from_text(blob, max_urls=3):
                                if yu.rstrip("/") == phase3_url.rstrip("/"):
                                    continue
                                try:
                                    yt_emb = await extract_youtube(yu)
                                    if yt_emb and yt_emb.text:
                                        enriched_parts.append(
                                            f"--- EMBEDDED YOUTUBE (from landing page): "
                                            f"{yt_emb.title or yu} ---\n{yt_emb.text}"
                                        )
                                        extra_links.append(yu)
                                except Exception as ey:
                                    console.print(
                                        f"[yellow]Embedded YouTube enrich failed for {yu}: {ey}[/]"
                                    )

                            creator_tag = raw.creator or ""
                            for pl in linked_raw.links or []:
                                pl_base = pl.lower().split("?", 1)[0]
                                if not pl_base.endswith(".pdf"):
                                    continue
                                try:
                                    pdf_raw = await asyncio.to_thread(
                                        _try_fetch_pdf_sync, pl, creator_tag
                                    )
                                    if pdf_raw and (pdf_raw.text or "").strip():
                                        enriched_parts.append(
                                            f"--- LINKED PDF (from landing page): {pl} ---\n{pdf_raw.text}"
                                        )
                                        extra_links.append(pl)
                                except Exception as ep:
                                    console.print(f"[yellow]PDF enrich failed for {pl}: {ep}[/]")
                    except Exception as e:
                        console.print(f"[yellow]Native link study failed for {link}: {e}[/]")
                finally:
                    try:
                        if browser is not None:
                            await browser.close()
                    except Exception:
                        pass

            if enriched_parts:
                raw.text = raw.text + "\n\n" + "\n\n".join(enriched_parts)
                raw.links = list(dict.fromkeys([*raw.links, *extra_links]))

        # Native DM: require at least one captured external URL before analysis/vault.
        if raw.source_type == "instagram_dm_native":
            clip_urls = [u for u in (raw.instagram_native_clipboard_urls or []) if (u or "").strip()]
            if not clip_urls:
                console.print(
                    "[yellow]Instagram native: no DM external link (clipboard/handoff) — "
                    "skipping analysis and vault.[/]"
                )
                return None

        console.print("[dim]Analyzing native Instagram content...[/]")
        note = await self.analysis_engine.analyze(raw)

        if not note:
            console.print("[yellow]Content failed quality threshold.[/]")
            return None

        filepath = self.vault.save_note(note)
        if filepath:
            console.print(f"[green]✓ Note saved: {filepath}[/]")
        else:
            console.print("[yellow]Duplicate — already in vault.[/]")

        return note

    async def _extract_youtube(self, url: str) -> KnowledgeNote | None:
        """YouTube pipeline: transcript + yt-dlp metadata → analysis → vault."""
        from nemoclaw.agents.youtube import extract_youtube

        console.print("[dim]Fetching YouTube transcript and metadata...[/]")
        raw = await extract_youtube(url)

        if not raw:
            console.print("[yellow]Could not extract YouTube content.[/]")
            return None

        has_transcript = getattr(raw, 'has_transcript', False)
        console.print(
            f"[dim]Transcript: {'✓ fetched' if has_transcript else '✗ unavailable (using description/chapters)'}[/]"
        )

        console.print("[dim]Analyzing video content...[/]")
        note = await self.analysis_engine.analyze(raw)

        if not note:
            console.print("[yellow]Content failed quality threshold.[/]")
            return None

        filepath = self.vault.save_note(note)
        if filepath:
            console.print(f"[green]✓ Note saved: {filepath}[/]")
        else:
            console.print("[yellow]Duplicate — already in vault.[/]")

        return note

    async def _extract_reel(self, url: str, browser_llm, browser) -> KnowledgeNote | None:
        """Instagram Reels pipeline: caption → optional engage → analysis → vault."""
        from nemoclaw.agents.reels import ReelsAgent

        agent_mode = self.config.get('agent', {}).get('mode', 'safe')
        ghost_set = bool(self.config.get('instagram_ghost', {}).get('username'))

        console.print(
            f"[dim]Reels mode: {agent_mode}"
            + (" (ghost account ready)" if ghost_set and agent_mode == 'engage' else "")
            + "[/]"
        )

        reels_agent = ReelsAgent(browser_llm, browser, self.config)

        try:
            raw = await reels_agent.extract(url)
        except Exception as e:
            console.print(f"[red]Reels extraction error: {e}[/]")
            raw = None

        if not raw:
            console.print("[yellow]No content extracted from Reel.[/]")
            return None

        console.print("[dim]Analyzing reel content...[/]")
        note = await self.analysis_engine.analyze(raw)

        if not note:
            console.print("[yellow]Content failed quality threshold.[/]")
            return None

        filepath = self.vault.save_note(note)
        if filepath:
            console.print(f"[green]✓ Note saved: {filepath}[/]")
        else:
            console.print("[yellow]Duplicate — already in vault.[/]")

        return note

    async def _process_discovered_post(
        self,
        post: DiscoveredPost,
        extraction: ExtractionAgent,
        report: SessionReport,
    ) -> None:
        """Process a single discovered post through the extraction→analysis→export pipeline."""
        console.print(f"  [dim]Processing: {post.url}[/]")

        # Extract content from the post itself
        raw = await extraction.extract_from_instagram_post(post.url, creator=post.creator)

        if not raw:
            report.errors.append(f"No content extracted from {post.url}")
            return

        # If the post mentions links, try extracting from those too
        if raw.links:
            for link in raw.links[:3]:  # Limit to first 3 links
                link_raw = await extraction.extract_from_url(link, creator=post.creator)
                if link_raw and len(link_raw.text) > len(raw.text):
                    raw = link_raw  # Use the richer content
                    break

        # Analyze
        note = await self.analysis_engine.analyze(raw)

        if not note:
            report.notes_skipped_quality += 1
            console.print(f"    [yellow]Skipped — below quality threshold[/]")
            return

        # Save to vault
        filepath = self.vault.save_note(note)
        if filepath:
            report.notes_created += 1
            report.notes.append(note)
            console.print(f"    [green]✓ {note.title} → {filepath.name}[/]")
        else:
            report.notes_skipped_duplicate += 1
            console.print(f"    [yellow]Skipped — duplicate[/]")

    async def _process_url(
        self,
        url: str,
        extraction: ExtractionAgent,
        report: SessionReport,
        browser_llm=None,
        browser=None,
    ) -> None:
        """Process a direct URL through the extraction→analysis→export pipeline.

        Routes YouTube and Instagram Reels to their dedicated pipelines.
        """
        # YouTube — no browser needed
        if is_youtube_url(url):
            note = await self._extract_youtube(url)
            if note is None:
                report.notes_skipped_quality += 1
                console.print(f"  [yellow]YouTube: below quality threshold or no content[/]")
            else:
                # vault saving already done in _extract_youtube
                report.notes_created += 1
                report.notes.append(note)
                console.print(f"  [green]✓ {note.title}[/]")
            return

        # Instagram Reels — needs browser
        if is_instagram_reel(url):
            if browser_llm and browser:
                note = await self._extract_reel(url, browser_llm, browser)
                if note is None:
                    report.notes_skipped_quality += 1
                    console.print(f"  [yellow]Reel: below quality threshold or no content[/]")
                else:
                    report.notes_created += 1
                    report.notes.append(note)
                    console.print(f"  [green]✓ {note.title}[/]")
            else:
                report.errors.append(f"Reels extraction requires browser: {url}")
            return

        # Generic URL
        raw = await extraction.extract_from_url(url)

        if not raw:
            report.errors.append(f"No content extracted from {url}")
            console.print(f"  [yellow]No content extracted[/]")
            return

        note = await self.analysis_engine.analyze(raw)

        if not note:
            report.notes_skipped_quality += 1
            console.print(f"  [yellow]Below quality threshold[/]")
            return

        filepath = self.vault.save_note(note)
        if filepath:
            report.notes_created += 1
            report.notes.append(note)
            console.print(f"  [green]✓ {note.title} → {filepath.name}[/]")
        else:
            report.notes_skipped_duplicate += 1
            console.print(f"  [yellow]Duplicate[/]")

    async def _process_website_url(
        self,
        url: str,
        extraction: ExtractionAgent,
        report: SessionReport,
        browser_llm=None,
        browser=None,
    ) -> None:
        """Run WebsiteResearchAgent → analysis → vault. Delegates YouTube/Reels to ``_process_url``."""
        if is_youtube_url(url) or is_instagram_reel(url):
            await self._process_url(url, extraction, report, browser_llm=browser_llm, browser=browser)
            return

        if not browser_llm or not browser:
            report.errors.append(f"Website research requires browser session: {url}")
            console.print("  [yellow]No browser session for website research[/]")
            return

        from nemoclaw.agents.website import WebsiteResearchAgent

        wresearch = WebsiteResearchAgent(browser_llm, browser, self.config)
        raw = await wresearch.extract(url)

        if not raw:
            report.errors.append(f"No content extracted (website pipeline) from {url}")
            console.print(f"  [yellow]No content extracted[/]")
            return

        note = await self.analysis_engine.analyze(raw)

        if not note:
            report.notes_skipped_quality += 1
            console.print(f"  [yellow]Below quality threshold[/]")
            return

        filepath = self.vault.save_note(note)
        if filepath:
            report.notes_created += 1
            report.notes.append(note)
            console.print(f"  [green]✓ {note.title} → {filepath.name}[/]")
        else:
            report.notes_skipped_duplicate += 1
            console.print(f"  [yellow]Duplicate[/]")

    def _print_summary(self, report: SessionReport) -> None:
        """Print a beautiful session summary."""
        from rich.table import Table

        table = Table(title="Session Summary", border_style="cyan")
        table.add_column("Metric", style="bold")
        table.add_column("Value", justify="right")

        table.add_row("Targets scanned", str(report.targets_scanned))
        table.add_row("Posts discovered", str(report.posts_discovered))
        table.add_row("Notes created", f"[green]{report.notes_created}[/]")
        table.add_row("Skipped (duplicate)", str(report.notes_skipped_duplicate))
        table.add_row("Skipped (low quality)", str(report.notes_skipped_quality))
        table.add_row("Errors", f"[red]{len(report.errors)}[/]" if report.errors else "0")

        console.print()
        console.print(table)

        if report.notes:
            console.print("\n[bold]Notes created:[/]")
            for note in report.notes:
                console.print(f"  • [cyan]{note.title}[/] ({note.category}) — {note.quality_score:.2f}")

        # Vault stats
        stats = self.vault.get_stats()
        console.print(f"\n[dim]Vault: {stats['total_notes']} total notes in {stats['vault_path']}[/]")
