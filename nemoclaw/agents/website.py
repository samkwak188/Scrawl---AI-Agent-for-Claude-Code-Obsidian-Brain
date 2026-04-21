"""
NemoClaw Website Research Agent — end-to-end capture for arbitrary HTTPS sites.

Combines full-page select-all / DOM capture (reuse from extraction), a deeper
browser-use pass for scroll + optional marketing lead forms + in-tab PDF reading,
then HTTP PDF text extraction for linked documents.

Uses the same configured inference provider as the rest of SigNal (e.g. NVIDIA,
Google Gemini, Anthropic) — no OpenAI-specific APIs.

References:
  - browser-use: https://github.com/browser-use/browser-use
  - Playwright Python: https://playwright.dev/python/docs/intro
  - Playwright downloads: https://playwright.dev/python/docs/downloads
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from browser_use import Agent, Browser, Tools, ActionResult

from nemoclaw.models import RawContent
from nemoclaw.agents.prompts import (
    WEBSITE_RESEARCH_SYSTEM_PROMPT,
    WEBSITE_RESEARCH_TASK_TEMPLATE,
)
from nemoclaw.agents.extraction import (
    _extract_full_page_via_select_all,
    _try_fetch_pdf_sync,
    _try_fetch_google_doc_export_txt,
    _IGNORE_EXTRACT_SHAPE,
)
from nemoclaw.utils import (
    is_github_url,
    normalize_github_repo_url,
    is_google_docs_document_url,
    normalize_google_docs_url,
)

logger = logging.getLogger("nemoclaw.website")


_PDF_PATH_RE = re.compile(r"\.pdf(\?|#|$)", re.I)


def _is_pdf_link(url: str) -> bool:
    u = (url or "").strip()
    if not u:
        return False
    return bool(_PDF_PATH_RE.search(u.split("?", 1)[0]))


def _merge_website_text_blocks(
    select_blob: str | None,
    agent_blob: str | None,
    *,
    max_chars: int,
) -> str:
    chunks: list[str] = []
    for label, blob in (
        ("--- FULL PAGE CAPTURE (select-all / DOM / export) ---", select_blob),
        ("--- BROWSER RESEARCH PASS (scroll / forms / PDF viewer) ---", agent_blob),
    ):
        t = (blob or "").strip()
        if not t:
            continue
        chunks.append(f"{label}\n\n{t}")
    if not chunks:
        return ""
    merged = "\n\n".join(chunks).strip()
    if len(merged) > max_chars:
        merged = merged[:max_chars] + "\n\n--- TRUNCATED TO max_total_chars ---\n"
    return merged


def _best_agent_raw(rows: list[RawContent], source_url: str, creator: str) -> RawContent | None:
    rows = [r for r in rows if r and (r.text or "").strip()]
    if not rows:
        return None
    best = max(rows, key=lambda r: len((r.text or "").strip()))
    seen: set[str] = set()
    merged_links: list[str] = []
    for r in sorted(rows, key=lambda x: len(x.text or ""), reverse=True):
        for link in r.links or []:
            u = (link or "").strip()
            if u and u not in seen:
                seen.add(u)
                merged_links.append(u)
    canon = (source_url or "").strip()
    if canon and canon not in seen:
        merged_links.insert(0, canon)
    return RawContent(
        source_url=canon or best.source_url,
        source_type="website_research",
        title=best.title,
        text=(best.text or "").strip(),
        links=merged_links[:100],
        creator=creator or best.creator,
    )


class WebsiteResearchAgent:
    """
    Deep website capture: select-all path + browser-use research task + PDF link text.
    """

    def __init__(self, llm: Any, browser: Browser, config: dict):
        self.llm = llm
        self.browser = browser
        self.config = config
        self._rows: list[RawContent] = []

    def _lightning(self, raw: RawContent | None, source_url: str) -> RawContent | None:
        try:
            from nemoclaw.training.agent_lightning_hooks import record_extraction_for_lightning

            record_extraction_for_lightning(self.config, source_url=source_url, raw=raw, stage="website")
        except Exception:
            pass
        return raw

    async def extract(self, url: str, creator: str = "") -> RawContent | None:
        wcfg = self.config.get("website_research") or {}
        if not wcfg.get("enabled", True):
            logger.warning("website_research.enabled is false — skipping pipeline")
            return None

        max_total = int(wcfg.get("max_total_chars", 500_000))
        max_pdf = max(0, int(wcfg.get("max_pdf_followups", 5)))
        gate_name = (wcfg.get("lead_capture_name") or "Research Reader").strip()
        gate_email = (wcfg.get("lead_capture_email") or "reader@example.com").strip()
        run_select = bool(wcfg.get("run_select_all_first", True))
        run_agent = bool(wcfg.get("run_browser_agent", True))

        work_url = (url or "").strip()
        if not work_url.lower().startswith("http"):
            logger.error("Website research requires http(s) URL: %r", url)
            return None

        if is_github_url(work_url):
            work_url = normalize_github_repo_url(work_url)
            from nemoclaw.agents.github_repo import extract_github_repo

            gh = await extract_github_repo(work_url, creator=creator, config=self.config)
            if gh and (gh.text or "").strip():
                gh.source_type = "website_research"
                gh.source_url = work_url
                return self._lightning(gh, work_url)
            return self._lightning(None, work_url)

        pdf_direct = await asyncio.to_thread(_try_fetch_pdf_sync, work_url, creator)
        if pdf_direct and (pdf_direct.text or "").strip():
            pdf_direct.source_type = "website_research"
            return self._lightning(pdf_direct, work_url)

        if is_google_docs_document_url(work_url):
            work_url = normalize_google_docs_url(work_url)

        ex_cfg = self.config.get("extraction") or {}
        if (
            is_google_docs_document_url(work_url)
            and ex_cfg.get("google_doc_export_first", True)
            and ex_cfg.get("try_google_doc_export", True)
        ):
            export = await asyncio.to_thread(_try_fetch_google_doc_export_txt, work_url)
            min_c = int(ex_cfg.get("google_doc_export_min_chars", 400))
            if export and len(export.strip()) >= min_c:
                rc = RawContent(
                    source_url=work_url,
                    source_type="website_research",
                    title=None,
                    text="--- GOOGLE DOC EXPORT (plain text) ---\n\n" + export.strip(),
                    links=[work_url],
                    creator=creator,
                )
                return self._lightning(rc, work_url)

        select_raw: RawContent | None = None
        if run_select:
            try:
                select_raw = await _extract_full_page_via_select_all(
                    self.browser, work_url, creator, self.config, deep=True
                )
                if select_raw:
                    select_raw.source_type = "website_research"
            except Exception as exc:
                logger.warning("Website select-all capture failed: %s", exc)

        agent_raw: RawContent | None = None
        if run_agent:
            self._rows = []
            tools = Tools(exclude_actions=["write_file", "replace_file"])

            @tools.action(
                description=(
                    "REQUIRED: save one full website study. Call exactly ONCE with complete substantive text. "
                    "Parameters: title (string), content (full body), links (comma-separated URLs or empty). "
                    + _IGNORE_EXTRACT_SHAPE
                )
            )
            async def nemoclaw_record_website(
                title: str = "",
                content: str = "",
                links: str = "",
                extract_links: bool = False,
                extract_images: bool = False,
                start_from_char: int = 0,
                already_collected: list[str] | None = None,
            ) -> ActionResult:
                link_list = [x.strip() for x in links.split(",") if x.strip()] if links else []
                raw = RawContent(
                    source_url=work_url,
                    source_type="website_research",
                    title=title or None,
                    text=content,
                    links=link_list,
                    creator=creator,
                )
                self._rows.append(raw)
                return ActionResult(
                    extracted_content=f"Recorded website study: {title or 'untitled'}",
                    is_done=True,
                )

            task = WEBSITE_RESEARCH_TASK_TEMPLATE.format(
                url=work_url,
                gate_name=gate_name,
                gate_email=gate_email,
            )

            llm_timeout = int(wcfg.get("llm_timeout", 240))
            max_actions = int(wcfg.get("max_actions_per_step", 8))
            explore = int(wcfg.get("planning_exploration_limit", 12))
            loop_win = int(wcfg.get("loop_detection_window", 22))
            initial_nav = [{"navigate": {"url": work_url, "new_tab": False}}]

            agent = Agent(
                task=task,
                llm=self.llm,
                browser=self.browser,
                tools=tools,
                extend_system_message=WEBSITE_RESEARCH_SYSTEM_PROMPT,
                use_vision=False,
                llm_timeout=llm_timeout,
                max_clickable_elements_length=24000,
                max_actions_per_step=max_actions,
                planning_exploration_limit=explore,
                loop_detection_window=loop_win,
                initial_actions=initial_nav,
                directly_open_url=False,
            )

            try:
                history = await agent.run(max_steps=int(wcfg.get("max_steps", 48)))
                if not self._rows and history.final_result():
                    self._rows.append(
                        RawContent(
                            source_url=work_url,
                            source_type="website_research",
                            title=None,
                            text=history.final_result() or "",
                            links=[],
                            creator=creator,
                        )
                    )
            except Exception as exc:
                logger.warning("Website browser-use agent failed: %s", exc)

            agent_raw = _best_agent_raw(self._rows, work_url, creator)

        merged_text = _merge_website_text_blocks(
            select_raw.text if select_raw else None,
            agent_raw.text if agent_raw else None,
            max_chars=max_total,
        )
        if not merged_text.strip():
            logger.warning("Website research: empty merged text for %s", work_url)
            return self._lightning(None, work_url)

        merged_links: list[str] = []
        seen: set[str] = set()
        for src in (select_raw, agent_raw):
            if not src:
                continue
            for u in [*(src.links or []), src.source_url]:
                u = (u or "").strip()
                if u and u not in seen:
                    seen.add(u)
                    merged_links.append(u)

        title = None
        if agent_raw and agent_raw.title:
            title = agent_raw.title
        elif select_raw and select_raw.title:
            title = select_raw.title

        base = RawContent(
            source_url=work_url,
            source_type="website_research",
            title=title,
            text=merged_text,
            links=merged_links[:100],
            creator=creator,
        )

        if max_pdf:
            blob = merged_text + "\n" + "\n".join(merged_links)
            pdf_urls: list[str] = []
            for u in merged_links:
                if _is_pdf_link(u):
                    pdf_urls.append(u)
            for u in re.findall(r"https?://[^\s\"'<>]+", blob):
                if _is_pdf_link(u) and u not in pdf_urls:
                    pdf_urls.append(u)
            for pu in pdf_urls[:max_pdf]:
                try:
                    pr = await asyncio.to_thread(_try_fetch_pdf_sync, pu, creator)
                    if pr and (pr.text or "").strip():
                        base.text += (
                            f"\n\n--- LINKED PDF TEXT: {pu} ---\n\n" + (pr.text or "").strip()
                        )
                        if pu not in seen:
                            merged_links.append(pu)
                            seen.add(pu)
                except Exception as exc:
                    logger.debug("PDF follow-up failed for %s: %s", pu, exc)

            if len(base.text) > max_total:
                base.text = base.text[:max_total] + "\n\n--- TRUNCATED AFTER PDF MERGE ---\n"

        base.links = merged_links[:100]
        logger.info(
            "Website research merged: %d chars, %d links, title=%r",
            len(base.text or ""),
            len(base.links or []),
            (base.title or "")[:80],
        )
        return self._lightning(base, work_url)
