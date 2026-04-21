"""
NemoClaw Data Models

All structured data types used across the pipeline:
discovery, extraction, analysis, and export.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


# ─── Discovery ────────────────────────────────────────────

@dataclass
class DiscoveredPost:
    """A social-media post identified as potentially containing valuable tech content."""

    url: str
    creator: str
    caption: str
    engagement_pattern: str | None = None   # "comment_keyword" | "dm_request" | "bio_link" | None
    keyword: str | None = None              # The keyword to comment, if applicable
    detected_topics: list[str] = field(default_factory=list)
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def is_gated(self) -> bool:
        return self.engagement_pattern is not None


# ─── Extraction ───────────────────────────────────────────

@dataclass
class RawContent:
    """Raw content extracted from a URL, DM, or landing page before analysis."""

    source_url: str
    source_type: str            # "instagram_post" | "github_repo" | "landing_page" | "dm" | "bio_link"
                                # | "youtube_video" | "instagram_reel" | "instagram_dm" | "instagram_dm_native"
                                # | "guide_link" | "website_research"
    title: str | None = None
    text: str = ""
    links: list[str] = field(default_factory=list)
    creator: str = ""
    extracted_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    # Video-specific fields
    video_id: str | None = None          # YouTube video ID
    has_transcript: bool = False         # Whether a real transcript was fetched
    # Reels-specific fields
    gated_type: str | None = None        # "comment_keyword" | "dm_request" | "bio_link" | None
    engage_keyword: str | None = None    # Keyword used to comment for gated content
    # Instagram native DM: URLs captured from ⋮→Copy link (device clipboard) or end-of-run clipboard
    # recovery — verbatim strings for desktop Phase 3 only (never scraped WebView/thread guesses).
    instagram_native_clipboard_urls: list[str] = field(default_factory=list)


# ─── Knowledge ────────────────────────────────────────────

@dataclass
class KnowledgeNote:
    """
    A fully processed, structured knowledge note ready for Obsidian export.

    This is the final output of the NemoClaw pipeline — every field is
    distilled from raw content by the analysis engine.
    """

    title: str
    category: str                   # "AI Tool" | "GitHub Repo" | "Workflow" | "Platform" | "Guide" | "Tutorial" | "Resource"
    what_it_is: str
    problem_it_solves: str
    why_it_matters: str
    key_features: list[str]
    ideal_user: str
    setup_difficulty: str           # "Easy" | "Medium" | "Advanced"
    limitations: list[str]
    source_url: str
    github_url: str | None = None
    related_tools: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    quality_score: float = 0.0
    discovered_from: str = ""       # Creator handle or source URL
    discovered_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    # Extended fields (video + reels)
    core_workflow: str = ""
    tools_mentioned: list[str] = field(default_factory=list)
    setup_steps: list[str] = field(default_factory=list)
    key_timestamps: list[str] = field(default_factory=list)
    notion_url: str | None = None
    gated_content_note: str = ""
    source_type: str = ""           # Carries through from RawContent
    # Compact vault layout: raw excerpt + one markdown analysis block + footer URLs
    source_material: str = ""
    deep_analysis: str = ""
    citation_urls: list[str] = field(default_factory=list)

    def to_frontmatter(self) -> dict:
        """Convert to YAML frontmatter dict for Obsidian."""
        if self.deep_analysis.strip():
            fm = {
                "title": self.title,
                "category": self.category,
                "source_url": self.source_url,
            }
            if self.source_type:
                fm["source_type"] = self.source_type
            return fm
        fm = {
            "title": self.title,
            "category": self.category,
            "quality_score": round(self.quality_score, 2),
            "source_url": self.source_url,
            "github_url": self.github_url or "",
            "discovered_from": self.discovered_from,
            "discovered_at": self.discovered_at,
            "tags": self.tags,
            "setup_difficulty": self.setup_difficulty,
        }
        if self.notion_url:
            fm["notion_url"] = self.notion_url
        if self.source_type:
            fm["source_type"] = self.source_type
        return fm

    def to_markdown(self) -> str:
        """Render the complete Markdown note with YAML frontmatter."""
        def _string_values(values: list) -> list[str]:
            out: list[str] = []
            for value in values:
                if value is None:
                    continue
                if isinstance(value, list):
                    out.extend(_string_values(value))
                    continue
                cleaned = str(value).strip()
                if cleaned:
                    out.append(cleaned)
            return out

        # Build frontmatter
        fm_lines = ["---"]
        fm = self.to_frontmatter()
        for key, value in fm.items():
            if isinstance(value, list):
                fm_lines.append(f"{key}:")
                for item in _string_values(value):
                    fm_lines.append(f"  - {item}")
            else:
                # Quote strings that might contain special YAML characters
                if isinstance(value, str) and any(c in value for c in ':#[]{}'):
                    fm_lines.append(f'{key}: "{value}"')
                else:
                    fm_lines.append(f"{key}: {value}")
        fm_lines.append("---")
        fm_lines.append("")

        if self.deep_analysis.strip():
            body_lines = [f"# {self.title}", "", "## Source", ""]
            src = (self.source_material or "").strip()
            body_lines.append(src if src else "_(No primary text was captured.)_")
            body_lines.extend(["", "## Analysis", "", self.deep_analysis.strip(), "", "## Original sources", ""])
            seen: set[str] = set()
            for u in self.citation_urls:
                u = (u or "").strip()
                if not u or u in seen:
                    continue
                seen.add(u)
                body_lines.append(f"- {u}")
            gu = (self.github_url or "").strip()
            if gu and gu not in seen:
                seen.add(gu)
                body_lines.append(f"- {gu}")
            nu = (self.notion_url or "").strip()
            if nu and nu not in seen:
                body_lines.append(f"- {nu}")
            if self.source_url and self.source_url.strip() not in seen:
                body_lines.append(f"- {self.source_url.strip()}")
            body_lines.append("")
            return "\n".join(fm_lines) + "\n".join(body_lines)

        # Build body (legacy structured notes)
        body_lines = [
            f"# {self.title}",
            "",
            "## What It Is",
            self.what_it_is,
            "",
            "## Problem It Solves",
            self.problem_it_solves,
            "",
            "## Why It Matters",
            self.why_it_matters,
            "",
            "## Key Features",
        ]
        for feat in _string_values(self.key_features):
            body_lines.append(f"- {feat}")

        body_lines.extend([
            "",
            "## Ideal User",
            self.ideal_user,
            "",
            f"## Setup Difficulty",
            self.setup_difficulty,
            "",
            "## Limitations",
        ])
        if self.limitations:
            for lim in _string_values(self.limitations):
                body_lines.append(f"- {lim}")
        else:
            body_lines.append("- None noted")

        # Setup steps (video/guide content)
        if self.setup_steps:
            body_lines.extend(["", "## Setup / How To Use"])
            for i, step in enumerate(_string_values(self.setup_steps), 1):
                body_lines.append(f"{i}. {step}")

        # Core workflow
        if self.core_workflow:
            body_lines.extend(["", "## Core Workflow", self.core_workflow])

        # Tools mentioned
        if self.tools_mentioned:
            body_lines.extend(["", "## Tools Mentioned"])
            for tool in _string_values(self.tools_mentioned):
                body_lines.append(f"- {tool}")

        # Key timestamps (YouTube)
        if self.key_timestamps:
            body_lines.extend(["", "## Key Timestamps"])
            for ts in _string_values(self.key_timestamps):
                body_lines.append(f"- {ts}")

        # Gated content note (Instagram Reels)
        if self.gated_content_note:
            body_lines.extend(["", "## About This Content", f"> {self.gated_content_note}"])

        body_lines.extend([
            "",
            "## Links",
            f"- **Source**: [{self.source_url}]({self.source_url})",
        ])
        if self.github_url:
            body_lines.append(f"- **GitHub**: [{self.github_url}]({self.github_url})")
        if self.notion_url:
            body_lines.append(f"- **Notion**: [{self.notion_url}]({self.notion_url})")

        if self.related_tools:
            body_lines.extend(["", "## Related Tools"])
            for tool in _string_values(self.related_tools):
                body_lines.append(f"- [[{tool}]]")

        body_lines.append("")  # Trailing newline

        return "\n".join(fm_lines) + "\n".join(body_lines)


# ─── Session ──────────────────────────────────────────────

@dataclass
class SessionReport:
    """Summary report for a completed research session."""

    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    ended_at: str = ""
    targets_scanned: int = 0
    posts_discovered: int = 0
    notes_created: int = 0
    notes_skipped_duplicate: int = 0
    notes_skipped_quality: int = 0
    notes: list[KnowledgeNote] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def finalize(self) -> None:
        self.ended_at = datetime.now(timezone.utc).isoformat()

    def to_markdown(self) -> str:
        """Render the session report as Markdown."""
        lines = [
            f"# Research Session Report",
            "",
            f"**Started**: {self.started_at}",
            f"**Ended**: {self.ended_at}",
            "",
            "## Summary",
            "",
            f"| Metric | Count |",
            f"|--------|-------|",
            f"| Targets scanned | {self.targets_scanned} |",
            f"| Posts discovered | {self.posts_discovered} |",
            f"| Notes created | {self.notes_created} |",
            f"| Skipped (duplicate) | {self.notes_skipped_duplicate} |",
            f"| Skipped (low quality) | {self.notes_skipped_quality} |",
            f"| Errors | {len(self.errors)} |",
            "",
        ]

        if self.notes:
            lines.append("## Notes Created")
            lines.append("")
            for note in self.notes:
                lines.append(f"- **{note.title}** ({note.category}) — quality: {note.quality_score:.2f}")
            lines.append("")

        if self.errors:
            lines.append("## Errors")
            lines.append("")
            for err in self.errors:
                lines.append(f"- {err}")
            lines.append("")

        return "\n".join(lines)
