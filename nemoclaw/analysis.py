"""
NemoClaw Analysis Engine

LLM-powered content analysis that distills raw extracted content
into structured KnowledgeNote objects. Acts as the "brain" that
separates signal from noise.
"""

from __future__ import annotations

import re
from typing import Any

from nemoclaw.llm import NemoClawLLM
from nemoclaw.models import RawContent, KnowledgeNote
from nemoclaw.agents.prompts import UNIFIED_ANALYSIS_PROMPT, QUALITY_SCORING_PROMPT


def _record_analysis_lightning(llm: Any, raw: RawContent, note: KnowledgeNote | None) -> None:
    try:
        cfg = getattr(llm, "config", None)
        from nemoclaw.training.agent_lightning_hooks import record_analysis_for_lightning

        record_analysis_for_lightning(cfg, raw=raw, note=note)
    except Exception:
        pass


class AnalysisEngine:
    """
    NemoClaw's analytical core. Takes raw content and produces
    structured, high-quality knowledge notes.

    Uses the LLM for:
    - Content distillation (strip marketing, extract substance)
    - Quality scoring (novelty, depth, actionability, signal-to-noise)
    - Category classification
    - Entity extraction (tool names, URLs, features)
    """

    def __init__(self, llm: NemoClawLLM, quality_threshold: float = 0.6):
        self.llm = llm
        self.quality_threshold = quality_threshold

    async def analyze(self, raw: RawContent) -> KnowledgeNote | None:
        """
        Analyze raw content and produce a structured KnowledgeNote.

        Returns None if the content fails quality scoring.
        """
        social_fast = raw.source_type in (
            "instagram_reel",
            "instagram_dm",
            "instagram_dm_native",
            "guide_link",
        )
        if social_fast:
            quality_score = 0.72
        elif raw.source_type == "youtube_video":
            quality_score = await self.score_quality(raw.text)
            quality_score = max(quality_score, 0.6)
        else:
            quality_score = await self.score_quality(raw.text)
            if quality_score < self.quality_threshold:
                _record_analysis_lightning(self.llm, raw, None)
                return None

        limit = _analysis_content_limit(raw)
        analysis_text = _analysis_input_text(raw)
        prompt = UNIFIED_ANALYSIS_PROMPT.format(
            source_url=raw.source_url,
            source_type=raw.source_type,
            creator=raw.creator or "",
            title=raw.title or "",
            extra_lines=_extra_lines_for_raw(raw),
            content=analysis_text[:limit],
        )

        result = await self.llm.structured_analyze(prompt)

        if "error" in result:
            import logging

            logging.getLogger("nemoclaw.analysis").warning(
                f"Analysis LLM error: {result.get('error', 'unknown')} — raw: {result.get('raw_response', '')[:200]}"
            )
            salvaged = _salvage_partial_analysis(result.get("raw_response", ""))
            da = (salvaged.get("deep_analysis") or "").strip()
            if not da and salvaged.get("what_it_is"):
                da = "## Summary\n\n" + salvaged["what_it_is"]
            sm = _source_material_for_note(raw)
            cite = _citation_urls(raw)

            # Derive title from the first heading in deep_analysis when the LLM's
            # JSON title field was missing or garbled in the malformed response.
            salvage_title = (salvaged.get("title") or "").strip() or (raw.title or "").strip()
            if not salvage_title and da:
                salvage_title = _title_from_analysis_body(da)
            salvage_title = salvage_title or "Untitled"

            # Source-type-aware defaults so salvaged notes land in the right vault
            # folder instead of all collapsing to "Resource".
            salvage_category = (salvaged.get("category") or "").strip()
            if not salvage_category:
                salvage_category = _default_category_for_source_type(raw.source_type)

            if da:
                note = KnowledgeNote(
                    title=salvage_title,
                    category=salvage_category,
                    what_it_is=_snippet_from_deep(da),
                    problem_it_solves="",
                    why_it_matters="",
                    key_features=[],
                    ideal_user="Unknown",
                    setup_difficulty="Unknown",
                    limitations=["Auto-analysis partially failed — review Source and Analysis."],
                    source_url=raw.source_url,
                    github_url=salvaged.get("github_url") or _find_github_url(raw.links),
                    quality_score=quality_score,
                    discovered_from=raw.creator,
                    source_type=raw.source_type,
                    source_material=sm,
                    deep_analysis=da,
                    citation_urls=cite,
                    notion_url=salvaged.get("notion_url"),
                )
            else:
                note = KnowledgeNote(
                    title=salvage_title,
                    category=salvage_category,
                    what_it_is=salvaged.get("what_it_is") or _best_effort_summary_excerpt(raw),
                    problem_it_solves="Unable to analyze automatically",
                    why_it_matters="Extracted from " + raw.source_url,
                    key_features=[],
                    ideal_user="Unknown",
                    setup_difficulty="Unknown",
                    limitations=["Auto-analysis failed — manual review needed"],
                    source_url=raw.source_url,
                    github_url=_find_github_url(raw.links),
                    quality_score=quality_score,
                    discovered_from=raw.creator,
                    source_type=raw.source_type,
                    source_material=sm,
                    citation_urls=cite,
                )
            _record_analysis_lightning(self.llm, raw, note)
            return note

        category = result.get("category", "Resource")
        if raw.source_type == "youtube_video" and category not in ("AI Tool", "GitHub Repo", "Workflow", "Platform"):
            if category not in ("Guide", "Tutorial"):
                category = "Tutorial"
        elif raw.source_type in (
            "instagram_reel",
            "instagram_dm",
            "instagram_dm_native",
            "guide_link",
        ) and category not in ("AI Tool", "GitHub Repo", "Workflow", "Platform", "Guide", "Tutorial"):
            category = "Guide"
        elif raw.source_type == "website_research" and category not in (
            "AI Tool",
            "GitHub Repo",
            "Workflow",
            "Platform",
            "Guide",
            "Tutorial",
            "Resource",
        ):
            category = "Guide"

        deep = (result.get("deep_analysis") or "").strip()
        if not deep:
            deep = _legacy_deep_from_flat_json(result)
        if not deep:
            deep = (
                "## Note\n\n"
                "_(No analysis body was returned — use the Source section above.)_"
            )

        sm = _source_material_for_note(raw)
        cite = _citation_urls(raw)

        note = KnowledgeNote(
            title=result.get("title", raw.title or "Untitled"),
            category=category,
            what_it_is=_snippet_from_deep(deep) if deep else (result.get("what_it_is") or "")[:500],
            problem_it_solves="",
            why_it_matters="",
            key_features=[],
            ideal_user="",
            setup_difficulty="Medium",
            limitations=[],
            source_url=raw.source_url,
            github_url=result.get("github_url") or _find_github_url(raw.links),
            related_tools=[],
            tags=[],
            quality_score=quality_score,
            discovered_from=raw.creator,
            core_workflow="",
            tools_mentioned=[],
            setup_steps=[],
            key_timestamps=[],
            notion_url=result.get("notion_url"),
            gated_content_note="",
            source_type=raw.source_type,
            source_material=sm,
            deep_analysis=deep,
            citation_urls=cite,
        )

        _record_analysis_lightning(self.llm, raw, note)
        return note

    async def score_quality(self, content: str) -> float:
        """
        Score content quality from 0.0 to 1.0.

        Uses a multi-criteria scoring system:
        - Novelty (0.25): Is this genuinely new or useful?
        - Depth (0.25): Real technical detail vs surface-level?
        - Actionability (0.25): Can someone USE this?
        - Signal-to-noise (0.25): Substance vs marketing/filler?
        """
        if not content or len(content.strip()) < 50:
            return 0.0

        prompt = QUALITY_SCORING_PROMPT.format(content=content[:4000])
        result = await self.llm.structured_analyze(prompt)

        if "error" in result:
            import logging
            logging.getLogger("nemoclaw.analysis").warning(
                f"Quality scoring failed: {result.get('error', '')} — using default 0.5"
            )
            return 0.5

        try:
            overall = float(result.get("overall", 0.5))
            return max(0.0, min(1.0, overall))
        except (ValueError, TypeError):
            return 0.5

    async def analyze_batch(self, raw_contents: list[RawContent]) -> list[KnowledgeNote]:
        """Analyze a batch of raw content items, returning only quality notes."""
        notes = []
        for raw in raw_contents:
            note = await self.analyze(raw)
            if note is not None:
                notes.append(note)
        return notes


def _analysis_content_limit(raw: RawContent) -> int:
    if raw.source_type == "github_repo":
        return 180000
    if raw.source_type == "youtube_video":
        return 12000
    if raw.source_type == "instagram_dm_native":
        if _has_native_phase3_followup(raw) or len(raw.text or "") > 12_000:
            return 250_000
        return 40_000
    if raw.source_type in ("instagram_reel", "instagram_dm", "guide_link"):
        return 10000
    if raw.source_type in ("landing_page", "website_research"):
        return 200_000
    return 8000


def _analysis_input_text(raw: RawContent) -> str:
    text = (raw.text or "").strip()
    if raw.source_type != "instagram_dm_native" or not text:
        return text
    return _prioritize_native_phase3_blocks(text)


def _has_native_phase3_followup(raw: RawContent) -> bool:
    return any(_is_native_phase3_block(block) for block in _split_structured_blocks(raw.text or ""))


def _split_structured_blocks(text: str) -> list[str]:
    return [block.strip() for block in re.split(r"\n{2,}(?=--- )", (text or "").strip()) if block.strip()]


def _is_native_phase3_block(block: str) -> bool:
    prefixes = (
        "--- NATIVE LINKED GITHUB:",
        "--- NATIVE LINKED CONTENT:",
        "--- NATIVE LINKED YOUTUBE:",
        "--- EMBEDDED YOUTUBE (from landing page):",
        "--- EMBEDDED YOUTUBE (from page):",
        "--- LINKED PDF (from landing page):",
    )
    return any(block.startswith(prefix) for prefix in prefixes)


def _is_native_context_block(block: str) -> bool:
    prefixes = (
        "--- REEL CAPTION ---",
        "--- INSTAGRAM NATIVE DM ---",
        "--- EXTERNAL SURFACE ",
    )
    return any(block.startswith(prefix) for prefix in prefixes)


def _prioritize_native_phase3_blocks(text: str) -> str:
    blocks = _split_structured_blocks(text)
    phase3_blocks: list[str] = []
    context_blocks: list[str] = []
    other_blocks: list[str] = []
    for block in blocks:
        if _is_native_phase3_block(block):
            phase3_blocks.append(block)
        elif _is_native_context_block(block):
            context_blocks.append(block)
        else:
            other_blocks.append(block)
    if not phase3_blocks:
        return text
    return "\n\n".join([*phase3_blocks, *context_blocks, *other_blocks]).strip()


def _extra_lines_for_raw(raw: RawContent) -> str:
    lines: list[str] = []
    if raw.source_type in ("instagram_reel", "instagram_dm", "instagram_dm_native", "guide_link"):
        lines.append(f"- Gated Type: {getattr(raw, 'gated_type', None) or 'none'}")
        lines.append(f"- Engage Keyword: {getattr(raw, 'engage_keyword', None) or 'none'}")
    blob = raw.text or ""
    if "--- SELECT-ALL / FULL PAGE TEXT ---" in blob or "--- GOOGLE DOC EXPORT" in blob:
        lines.append(
            "- Capture: primary body from full-page select-all / clipboard / DOM and/or Google Doc plain export."
        )
    if (
        "--- PAGE IMAGE URLS" in blob
        or "--- PAGE VIDEO / STREAM URLS" in blob
        or "--- EMBEDDED YOUTUBE (from page):" in blob
    ):
        lines.append(
            "- Supplements: transcripts, image URLs, and video/stream URLs below — "
            "produce one consolidated research-style deep_analysis (you do not have raw pixels; "
            "infer roles from URLs, filenames, embed hosts, and surrounding text)."
        )
    if raw.source_type == "website_research":
        lines.append(
            "- Website research: content may combine full-page capture, a second browser pass, "
            "and `LINKED PDF TEXT` blocks — merge into one coherent report; state if a section "
            "clearly came only from a PDF or only from the HTML capture."
        )
    return ("\n".join(lines) + "\n") if lines else ""


def _source_material_max_chars(raw: RawContent) -> int:
    if raw.source_type == "instagram_dm_native":
        return 220_000
    if raw.source_type in ("landing_page", "website_research"):
        return min(220_000, max(80_000, len(raw.text or "") + 8_000))
    return 50_000


def _source_material_for_note(raw: RawContent, max_chars: int | None = None) -> str:
    text = _analysis_input_text(raw).strip()
    if not text:
        return ""
    cap = max_chars if max_chars is not None else _source_material_max_chars(raw)
    if raw.source_type == "youtube_video":
        header = f"**YouTube:** {raw.source_url}\n\n"
        room = max(0, cap - len(header))
        return header + text[:room]
    if raw.source_type == "github_repo":
        header = f"**Repository:** {raw.source_url}\n\n"
        room = max(0, cap - len(header))
        return header + text[:room]
    return text[:cap]


def _best_effort_summary_excerpt(raw: RawContent, max_chars: int = 500) -> str:
    text = _analysis_input_text(raw)
    for block in _split_structured_blocks(text):
        lines = []
        for line in block.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("--- ") and stripped.endswith(" ---"):
                continue
            lines.append(stripped)
        if lines:
            return "\n".join(lines)[:max_chars]
    return text[:max_chars]


def _citation_urls(raw: RawContent) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    ordered: list[str] = [raw.source_url]
    ordered.extend(getattr(raw, "instagram_native_clipboard_urls", None) or [])
    ordered.extend(raw.links or [])
    for u in ordered:
        u = (u or "").strip()
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _snippet_from_deep(deep: str) -> str:
    for line in (deep or "").split("\n"):
        t = line.strip().lstrip("#").strip()
        if t:
            return t[:500]
    return "See Analysis section."


def _legacy_deep_from_flat_json(result: dict) -> str:
    """If the model returned the old many-field JSON, fold it into one markdown block."""
    parts: list[str] = []
    w = (result.get("what_it_is") or "").strip()
    if w:
        parts.append("## Overview\n\n" + w)
    p = (result.get("problem_it_solves") or "").strip()
    if p:
        parts.append("## Problem\n\n" + p)
    y = (result.get("why_it_matters") or "").strip()
    if y:
        parts.append("## Why it matters\n\n" + y)
    kf = result.get("key_features") or []
    if isinstance(kf, list) and kf:
        lines = "\n".join(f"- {x}" for x in kf if str(x).strip())
        if lines:
            parts.append("## Key points\n\n" + lines)
    lim = result.get("limitations") or []
    if isinstance(lim, list) and lim:
        lines = "\n".join(f"- {x}" for x in lim if str(x).strip())
        if lines:
            parts.append("## Limitations\n\n" + lines)
    return "\n\n".join(parts).strip()


def _find_github_url(links: list[str]) -> str | None:
    """Find the first GitHub URL in a list of links."""
    for link in links:
        if "github.com" in link:
            return link
    return None


def _title_from_analysis_body(deep: str, max_len: int = 120) -> str:
    """Extract a usable title from the first non-empty heading in a deep_analysis block."""
    for line in (deep or "").splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped and not stripped.startswith("_") and not stripped.startswith("("):
            return stripped[:max_len]
    return ""


def _default_category_for_source_type(source_type: str) -> str:
    """Source-type-aware category default so salvaged notes land in the right vault folder."""
    if source_type == "github_repo":
        return "GitHub Repo"
    if source_type == "youtube_video":
        return "Tutorial"
    if source_type in ("instagram_reel", "instagram_dm", "instagram_dm_native", "guide_link"):
        return "Guide"
    if source_type == "website_research":
        return "Guide"
    return "Resource"


def _salvage_partial_analysis(raw_response: str) -> dict[str, str]:
    salvaged: dict[str, str] = {}
    text = raw_response or ""
    for key in ("title", "category", "what_it_is", "deep_analysis", "github_url", "notion_url"):
        match = re.search(rf'"{key}"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
        if not match:
            continue
        value = bytes(match.group(1), "utf-8").decode("unicode_escape").strip()
        if value:
            salvaged[key] = value
    return salvaged
