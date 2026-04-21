"""
NemoClaw Deduplication Engine

Prevents duplicate knowledge notes across sessions using
URL-based, title-based, and content-similarity checks.
"""

from __future__ import annotations

import json
from pathlib import Path

from nemoclaw.models import KnowledgeNote
from nemoclaw.utils import normalize_title


class DedupEngine:
    """
    Deduplication engine for the knowledge vault.

    Maintains a persistent index (knowledge_index.json) that maps
    URLs and normalized titles to existing notes for fast lookup.

    Three dedup strategies:
    1. URL-exact: Same source_url or github_url → definite duplicate
    2. Title-normalized: Same normalized title → likely duplicate
    3. Content-similarity: Jaccard overlap on extracted features → potential duplicate
    """

    def __init__(self, vault_path: Path):
        self.vault_path = vault_path
        self.index_path = vault_path / "knowledge_index.json"
        self.index = self._load_index()

    def is_duplicate(self, note: KnowledgeNote) -> bool:
        """
        Check if a knowledge note is a duplicate of an existing one.

        Returns True if any dedup strategy identifies a match.
        """
        # Strategy 1: URL-exact match
        if note.source_url in self.index.get("urls", {}):
            return True
        if note.github_url and note.github_url in self.index.get("urls", {}):
            return True

        # Strategy 2: Normalized title match
        norm_title = normalize_title(note.title)
        if norm_title in self.index.get("titles", {}):
            return True

        # Strategy 3: Content similarity (Jaccard on key features + title words)
        note_tokens = self._tokenize(note)
        for existing_tokens in self.index.get("token_sets", {}).values():
            similarity = self._jaccard(note_tokens, set(existing_tokens))
            if similarity > 0.7:  # 70% overlap threshold
                return True

        return False

    def register(self, note: KnowledgeNote) -> None:
        """
        Register a note in the dedup index after it's been saved to the vault.
        """
        norm_title = normalize_title(note.title)
        note_id = norm_title  # Use normalized title as the unique ID

        # Register URL
        if "urls" not in self.index:
            self.index["urls"] = {}
        self.index["urls"][note.source_url] = note_id
        if note.github_url:
            self.index["urls"][note.github_url] = note_id

        # Register title
        if "titles" not in self.index:
            self.index["titles"] = {}
        self.index["titles"][norm_title] = note_id

        # Register tokens for content similarity
        if "token_sets" not in self.index:
            self.index["token_sets"] = {}
        self.index["token_sets"][note_id] = list(self._tokenize(note))

        # Persist
        self._save_index()

    def _tokenize(self, note: KnowledgeNote) -> set[str]:
        """Extract a set of tokens from a note for similarity comparison."""
        tokens = set()

        # Title words
        tokens.update(normalize_title(note.title).split())

        # Key features (lowered, simplified)
        for feat in note.key_features:
            tokens.update(feat.lower().split())

        if note.deep_analysis:
            tokens.update(note.deep_analysis.lower().split())
        if note.source_material:
            tokens.update(note.source_material.lower().split())

        # Tags
        tokens.update(tag.lower() for tag in note.tags)

        # Related tools
        tokens.update(tool.lower() for tool in note.related_tools)

        # Remove very common words
        stopwords = {"the", "a", "an", "is", "it", "to", "for", "and", "or", "of", "in", "on", "with", "that", "this"}
        tokens -= stopwords

        return tokens

    def _jaccard(self, set_a: set, set_b: set) -> float:
        """Compute Jaccard similarity between two sets."""
        if not set_a or not set_b:
            return 0.0
        intersection = set_a & set(set_b)
        union = set_a | set(set_b)
        return len(intersection) / len(union) if union else 0.0

    def _load_index(self) -> dict:
        """Load the dedup index from disk."""
        if self.index_path.exists():
            try:
                with open(self.index_path) as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                return {"urls": {}, "titles": {}, "token_sets": {}}
        return {"urls": {}, "titles": {}, "token_sets": {}}

    def _save_index(self) -> None:
        """Persist the dedup index to disk."""
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.index_path, "w") as f:
            json.dump(self.index, f, indent=2)
