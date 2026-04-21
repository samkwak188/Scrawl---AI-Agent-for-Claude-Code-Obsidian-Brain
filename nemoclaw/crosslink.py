"""
NemoClaw Cross-Linking Engine

After each new note is saved, scans ALL analysis files and creates
[[wikilinks]] between notes that share related concepts, tools, or topics.

Designed for Obsidian compatibility — uses [[Note Title]] wikilink syntax.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml


def crosslink_vault(vault_path: Path) -> int:
    """
    Scan all MD notes in the analysis folder and inject [[wikilinks]]
    between related notes.

    Returns the number of notes updated with new links.
    """
    notes = _scan_all_notes(vault_path)
    if len(notes) < 2:
        return 0

    # Build a lookup of concepts → note titles
    concept_map = _build_concept_map(notes)

    updated_count = 0

    for note in notes:
        new_links = _find_related_notes(note, notes, concept_map)
        if new_links:
            changed = _inject_links(note, new_links)
            if changed:
                updated_count += 1

    # Regenerate the index file
    _write_index(vault_path, notes)

    return updated_count


def _scan_all_notes(vault_path: Path) -> list[dict]:
    """Read all MD files and extract their metadata + content."""
    notes = []

    for folder in vault_path.iterdir():
        if not folder.is_dir() or folder.name.startswith((".", "_")):
            continue
        for md_file in folder.glob("*.md"):
            try:
                text = md_file.read_text(encoding="utf-8")
                meta = _parse_frontmatter(text)
                if not meta:
                    continue

                notes.append({
                    "path": md_file,
                    "title": meta.get("title", md_file.stem),
                    "category": meta.get("category", ""),
                    "tags": meta.get("tags", []),
                    "quality_score": float(meta.get("quality_score", 0)),
                    "source_url": meta.get("source_url", ""),
                    "source_type": meta.get("source_type", ""),
                    "discovered_from": meta.get("discovered_from", ""),
                    "text": text,
                    "body": _extract_body(text),
                })
            except Exception:
                pass

    return notes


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


def _extract_body(text: str) -> str:
    """Extract the markdown body (everything after frontmatter)."""
    if not text.startswith("---"):
        return text
    try:
        end = text.index("---", 3)
        return text[end + 3:].strip()
    except ValueError:
        return text


def _build_concept_map(notes: list[dict]) -> dict[str, list[str]]:
    """
    Build a map of concept/keyword → list of note titles that mention it.
    Concepts are extracted from: tags, tools mentioned in body, category.
    """
    concept_map: dict[str, list[str]] = {}

    for note in notes:
        title = note["title"]

        # Tags (YAML may store null; never iterate None)
        for tag in note.get("tags") or []:
            tag_lower = tag.lower().strip()
            if tag_lower:
                concept_map.setdefault(tag_lower, []).append(title)

        # Extract tool names from "## Tools Mentioned" section
        tools = _extract_section_items(note["body"], "Tools Mentioned")
        for tool in tools:
            tool_lower = tool.lower().strip("- ").strip()
            if tool_lower:
                concept_map.setdefault(tool_lower, []).append(title)

        # Category as a concept
        cat = note.get("category", "").lower()
        if cat:
            concept_map.setdefault(cat, []).append(title)

        # Extract related tools from "## Related Tools" section
        related = _extract_section_items(note["body"], "Related Tools")
        for tool in related:
            # Strip wikilink syntax if already present
            tool_clean = tool.strip("- ").strip().strip("[]").strip()
            if tool_clean:
                concept_map.setdefault(tool_clean.lower(), []).append(title)

    return concept_map


def _extract_section_items(body: str, section_name: str) -> list[str]:
    """Extract bullet items from a named section in the markdown body."""
    pattern = rf"## {re.escape(section_name)}\s*\n((?:- .+\n?)*)"
    match = re.search(pattern, body)
    if not match:
        return []
    items_text = match.group(1)
    return [line.strip("- ").strip() for line in items_text.strip().split("\n") if line.strip()]


def _find_related_notes(
    note: dict,
    all_notes: list[dict],
    concept_map: dict[str, list[str]],
) -> list[str]:
    """Find notes related to the given note via shared concepts."""
    my_title = note["title"]
    related_titles: dict[str, int] = {}  # title → relevance score

    # Check shared tags
    for tag in note.get("tags") or []:
        tag_lower = tag.lower().strip()
        for other_title in concept_map.get(tag_lower, []):
            if other_title != my_title:
                related_titles[other_title] = related_titles.get(other_title, 0) + 2

    # Check shared tools
    tools = _extract_section_items(note["body"], "Tools Mentioned")
    for tool in tools:
        tool_lower = tool.lower().strip("- ").strip()
        for other_title in concept_map.get(tool_lower, []):
            if other_title != my_title:
                related_titles[other_title] = related_titles.get(other_title, 0) + 3

    # Check shared category
    cat = note.get("category", "").lower()
    for other_title in concept_map.get(cat, []):
        if other_title != my_title:
            related_titles[other_title] = related_titles.get(other_title, 0) + 1

    # Check shared related tools
    related = _extract_section_items(note["body"], "Related Tools")
    for tool in related:
        tool_clean = tool.strip("- ").strip("[]").strip().lower()
        for other_title in concept_map.get(tool_clean, []):
            if other_title != my_title:
                related_titles[other_title] = related_titles.get(other_title, 0) + 2

    # Check if the note title is mentioned in another note's body
    for other in all_notes:
        if other["title"] != my_title:
            if my_title.lower() in other["body"].lower():
                related_titles[other["title"]] = related_titles.get(other["title"], 0) + 5

    # Sort by relevance, return top related notes
    sorted_related = sorted(related_titles.items(), key=lambda x: x[1], reverse=True)
    return [title for title, score in sorted_related if score >= 2][:10]


def _inject_links(note: dict, related_titles: list[str]) -> bool:
    """
    Update the note's MD file with a ## Connected Notes section
    containing [[wikilinks]] to related notes.

    Returns True if the file was modified.
    """
    text = note["text"]
    filepath: Path = note["path"]

    # Build the connected notes section
    links_section = "\n## Connected Notes\n"
    for title in related_titles:
        links_section += f"- [[{title}]]\n"

    # Check if section already exists
    if "## Connected Notes" in text:
        # Replace existing section
        pattern = r"\n## Connected Notes\n(?:- \[\[.+\]\]\n?)*"
        new_text = re.sub(pattern, links_section, text)
    else:
        # Insert before the trailing newline or at the end
        new_text = text.rstrip("\n") + "\n" + links_section

    if new_text != text:
        filepath.write_text(new_text, encoding="utf-8")
        return True
    return False


def _write_index(vault_path: Path, notes: list[dict]) -> None:
    """
    Write an _index.md file at the vault root that serves as
    a master index of all notes with their connections.
    """
    lines = [
        "# SigNal Analysis Index",
        "",
        f"> Auto-generated index of {len(notes)} analysis notes.",
        "> Open this folder as an Obsidian vault for full [[wikilink]] navigation.",
        "",
    ]

    # Group by category
    by_category: dict[str, list[dict]] = {}
    for note in notes:
        cat = note.get("category", "Uncategorized")
        by_category.setdefault(cat, []).append(note)

    for category in sorted(by_category.keys()):
        cat_notes = sorted(by_category[category], key=lambda n: n.get("quality_score", 0), reverse=True)
        lines.append(f"## {category}")
        lines.append("")
        for note in cat_notes:
            score = note.get("quality_score", 0)
            lines.append(f"- [[{note['title']}]] — quality: {score:.2f}")
        lines.append("")

    index_path = vault_path / "_index.md"
    index_path.write_text("\n".join(lines), encoding="utf-8")
