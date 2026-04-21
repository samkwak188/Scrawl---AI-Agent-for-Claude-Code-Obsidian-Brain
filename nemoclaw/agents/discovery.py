"""
NemoClaw Discovery Agent

Uses browser-use to browse Instagram profiles and identify
posts containing valuable technical content.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from browser_use import Agent, Browser, Tools, ActionResult

from nemoclaw.models import DiscoveredPost
from nemoclaw.agents.prompts import (
    DISCOVERY_SYSTEM_PROMPT,
    DISCOVERY_TASK_TEMPLATE,
    DISCOVERY_TASK_TEMPLATE_WITH_LOGIN,
)


class DiscoveryAgent:
    """
    Browser-use agent that discovers valuable tech content on Instagram.

    Navigates to creator profiles, scrolls through posts, and identifies
    ones containing tools, repos, workflows, or technical guides.
    """

    def __init__(self, llm: Any, browser: Browser, config: dict):
        self.llm = llm
        self.browser = browser
        self.config = config
        self._discovered: list[DiscoveredPost] = []

    async def browse_creator(self, handle: str) -> list[DiscoveredPost]:
        """
        Navigate to a creator's Instagram profile and scan recent posts
        for valuable technical content.

        Args:
            handle: Instagram handle (with or without @)

        Returns:
            List of DiscoveredPost objects for posts worth extracting.
        """
        # Clean handle
        handle = handle.lstrip("@")
        self._discovered = []

        # Set up custom tools for the browser-use agent
        tools = Tools()

        @tools.action(description=(
            "Save a discovered post that contains valuable technical content. "
            "Call this for each post you identify as worth extracting. "
            "Provide the post URL, full caption text, engagement pattern type "
            "(comment_keyword, dm_request, bio_link, or null), "
            "the keyword if applicable, and a list of detected topics."
        ))
        async def save_discovered_post(
            post_url: str,
            caption: str,
            engagement_pattern: str = "",
            keyword: str = "",
            topics: str = "",
        ) -> ActionResult:
            post = DiscoveredPost(
                url=post_url,
                creator=handle,
                caption=caption,
                engagement_pattern=engagement_pattern if engagement_pattern else None,
                keyword=keyword if keyword else None,
                detected_topics=[t.strip() for t in topics.split(",") if t.strip()] if topics else [],
            )
            self._discovered.append(post)
            return ActionResult(
                extracted_content=f"Saved post: {post_url} (pattern: {engagement_pattern or 'direct'})"
            )

        # Build task prompt
        max_posts = self.config.get("agent", {}).get("max_posts_per_session", 20)
        use_real_profile = self.config.get("browser", {}).get("use_real_profile", True)

        if use_real_profile:
            task = DISCOVERY_TASK_TEMPLATE_WITH_LOGIN.format(
                handle=handle, max_posts=max_posts
            )
        else:
            task = DISCOVERY_TASK_TEMPLATE.format(
                handle=handle, max_posts=max_posts
            )

        # Create and run the browser-use agent
        # use_vision=False: DOM-only mode — works with non-multimodal models (e.g. NVIDIA Nemotron)
        agent = Agent(
            task=task,
            llm=self.llm,
            browser=self.browser,
            tools=tools,
            extend_system_message=DISCOVERY_SYSTEM_PROMPT,
            use_vision=False,
            llm_timeout=120,
            max_clickable_elements_length=20000,
        )

        try:
            history = await agent.run()
        except Exception as e:
            # Log error but return whatever was discovered so far
            print(f"[NemoClaw] Discovery error for @{handle}: {e}")

        return self._discovered

    async def scan_post(self, post_url: str) -> DiscoveredPost | None:
        """
        Analyze a single Instagram post URL and determine if it contains
        valuable technical content.

        Returns a DiscoveredPost if valuable, None otherwise.
        """
        self._discovered = []

        tools = Tools()

        @tools.action(description="Save this post if it contains valuable technical content.")
        async def save_discovered_post(
            caption: str,
            engagement_pattern: str = "",
            keyword: str = "",
            topics: str = "",
            browser_session: BrowserSession = None,
        ) -> ActionResult:
            post = DiscoveredPost(
                url=post_url,
                creator="unknown",
                caption=caption,
                engagement_pattern=engagement_pattern if engagement_pattern else None,
                keyword=keyword if keyword else None,
                detected_topics=[t.strip() for t in topics.split(",") if t.strip()] if topics else [],
            )
            self._discovered.append(post)
            return ActionResult(extracted_content=f"Post saved for extraction.")

        task = f"""\
Navigate to this Instagram post: {post_url}

Read the full caption. Determine if it contains valuable technical content \
(tools, repos, workflows, guides, AI resources).

If it does, use save_discovered_post to record it with:
- The full caption text
- The engagement pattern (comment_keyword, dm_request, bio_link, or empty)
- The keyword if there is one
- Detected topics as comma-separated string

If the post has no real technical value, skip it and use done.
"""

        agent = Agent(
            task=task,
            llm=self.llm,
            browser=self.browser,
            tools=tools,
            extend_system_message=DISCOVERY_SYSTEM_PROMPT,
            use_vision=False,
            llm_timeout=120,
            max_clickable_elements_length=20000,
        )

        try:
            await agent.run()
        except Exception as e:
            print(f"[NemoClaw] Post scan error: {e}")

        return self._discovered[0] if self._discovered else None
