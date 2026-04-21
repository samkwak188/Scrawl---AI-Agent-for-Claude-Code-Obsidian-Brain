"""
NemoClaw Vault Manager

Manages the SigNal Analysis folder: creating notes, maintaining
directory structure, handling dedup, and auto cross-linking.

The analysis folder is Obsidian-compatible — users open it as a vault.
"""

from __future__ import annotations

from pathlib import Path

from nemoclaw.models import KnowledgeNote, SessionReport
from nemoclaw.dedup import DedupEngine
from nemoclaw.crosslink import crosslink_vault
from nemoclaw.utils import (
    sanitize_filename,
    resolve_vault_path,
    ensure_vault_structure,
    note_pipeline_folder,
    format_date_for_filename,
)


class VaultManager:
    """
    Manages the SigNal Analysis folder — writes notes, checks duplicates,
    auto cross-links related notes, and maintains the folder structure.
    """

    def __init__(self, vault_path: str, auto_crosslink: bool = True):
        self.vault_path = resolve_vault_path(vault_path)
        self.auto_crosslink = auto_crosslink
        ensure_vault_structure(self.vault_path)
        self.dedup = DedupEngine(self.vault_path)

    def save_note(self, note: KnowledgeNote) -> Path | None:
        """
        Save a KnowledgeNote as a Markdown file in the vault.

        Returns the path to the created file, or None if it was a duplicate.
        """
        existing_path = self._find_note_by_source_url(note.source_url)
        if existing_path and self._should_replace_existing(existing_path, note):
            filepath = self._build_note_path(note, existing_path=existing_path)
            filepath.parent.mkdir(parents=True, exist_ok=True)
            filepath.write_text(note.to_markdown(), encoding="utf-8")
            if filepath != existing_path and existing_path.exists():
                existing_path.unlink()
            self.dedup.register(note)
            if self.auto_crosslink:
                try:
                    updated = crosslink_vault(self.vault_path)
                    if updated > 0:
                        print(f"[NemoClaw] Cross-linked {updated} notes with [[wikilinks]]")
                except Exception as e:
                    print(f"[NemoClaw] Cross-link warning: {e}")
            return filepath

        # Check for duplicates
        if self.dedup.is_duplicate(note):
            return None

        filepath = self._build_note_path(note)
        filepath.parent.mkdir(parents=True, exist_ok=True)

        # Write the note
        filepath.write_text(note.to_markdown(), encoding="utf-8")

        # Register in dedup index
        self.dedup.register(note)

        # Auto cross-link: scan all notes and create [[wikilinks]]
        if self.auto_crosslink:
            try:
                updated = crosslink_vault(self.vault_path)
                if updated > 0:
                    print(f"[NemoClaw] Cross-linked {updated} notes with [[wikilinks]]")
            except Exception as e:
                print(f"[NemoClaw] Cross-link warning: {e}")

        return filepath

    def save_session_report(self, report: SessionReport) -> Path:
        """Save a session report to the _sessions folder."""
        sessions_dir = self.vault_path / "_sessions"
        sessions_dir.mkdir(parents=True, exist_ok=True)

        date_str = format_date_for_filename()
        filename = f"{date_str}-session.md"
        filepath = sessions_dir / filename

        # Handle collision
        counter = 1
        while filepath.exists():
            filename = f"{date_str}-session-{counter}.md"
            filepath = sessions_dir / filename
            counter += 1

        filepath.write_text(report.to_markdown(), encoding="utf-8")
        return filepath

    def is_duplicate(self, note: KnowledgeNote) -> bool:
        """Check if a note already exists in the vault."""
        return self.dedup.is_duplicate(note)

    def get_stats(self) -> dict:
        """Get vault statistics."""
        total_notes = 0
        by_category = {}

        for folder in self.vault_path.iterdir():
            if folder.is_dir() and not folder.name.startswith(("_", ".")):
                md_files = list(folder.glob("*.md"))
                count = len(md_files)
                total_notes += count
                if count > 0:
                    by_category[folder.name] = count

        return {
            "total_notes": total_notes,
            "by_category": by_category,
            "vault_path": str(self.vault_path),
            "index_entries": len(self.dedup.index.get("urls", {})),
        }

    def _find_note_by_source_url(self, source_url: str) -> Path | None:
        if not source_url:
            return None
        needle_variants = [
            f'source_url: "{source_url}"',
            f"source_url: '{source_url}'",
            f"source_url: {source_url}",
        ]
        for path in self.vault_path.rglob("*.md"):
            if "_sessions" in path.parts:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            if any(needle in text for needle in needle_variants):
                return path
        return None

    def _should_replace_existing(self, existing_path: Path, note: KnowledgeNote) -> bool:
        try:
            existing_text = existing_path.read_text(encoding="utf-8")
        except OSError:
            return False
        existing_low = existing_text.lower()
        note_preview = "\n".join(
            [
                str(note.title or ""),
                str(note.what_it_is or ""),
                str(note.problem_it_solves or ""),
                " ".join(str(item) for item in (note.limitations or [])),
            ]
        ).lower()
        existing_placeholder = (
            "unretrieved gated content" in existing_low
            or "no url was harvested" in existing_low
            or "not retrieved" in existing_low
        )
        new_placeholder = (
            "unretrieved gated content" in note_preview
            or "no url was harvested" in note_preview
            or "not retrieved" in note_preview
        )
        existing_incomplete = (
            "unable to analyze automatically" in existing_low
            or "auto-analysis failed" in existing_low
        )
        new_incomplete = (
            "unable to analyze automatically" in note_preview
            or "auto-analysis failed" in note_preview
        )
        if existing_placeholder and not new_placeholder:
            return True
        if existing_incomplete and not new_incomplete:
            return True
        return False

    def _build_note_path(self, note: KnowledgeNote, existing_path: Path | None = None) -> Path:
        folder_name = note_pipeline_folder(
            source_type=note.source_type,
            source_url=note.source_url,
            github_url=note.github_url,
            notion_url=note.notion_url,
            category=note.category,
        )
        folder = self.vault_path / folder_name
        filename = sanitize_filename(note.title) + ".md"
        filepath = folder / filename
        counter = 1
        while filepath.exists() and filepath != existing_path:
            filename = sanitize_filename(note.title) + f" ({counter}).md"
            filepath = folder / filename
            counter += 1
        return filepath
