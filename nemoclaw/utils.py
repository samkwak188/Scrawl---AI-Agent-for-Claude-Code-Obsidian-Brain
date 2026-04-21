"""
NemoClaw Utilities

Shared helper functions used across the pipeline.
"""

from __future__ import annotations

import re
import string
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import yaml


def load_config(path: str | Path = "config.yaml") -> dict:
    """Load and validate the YAML configuration file."""
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    with open(config_path) as f:
        config = yaml.safe_load(f)

    # Apply defaults for missing keys
    defaults = {
        "inference": {"provider": "google", "model": "gemini-2.5-flash", "analysis_model": "gemini-2.5-flash"},
        "browser": {"headless": False, "use_real_profile": True, "window_size": {"width": 1280, "height": 900}},
        "vault": {"path": "~/Desktop/SigNal-Analysis", "auto_tag": True, "auto_crosslink": True},
        "agent": {
            "mode": "safe",
            "max_posts_per_session": 20,
            "rate_limit_seconds": 3,
            "quality_threshold": 0.6,
        },
        "instagram_native": {
            "enabled": False,
            "strategy": "android_appium",
            "use_emulator": True,
            "avd_name": "Pixel_8_API_34",
            "android_sdk_root": "~/Library/Android/sdk",
            "adb_path": "",
            "emulator_path": "",
            "appium_path": "",
            "appium_server_url": "http://127.0.0.1:4723",
            "package_name": "com.instagram.android",
            "app_activity": "com.instagram.mainactivity.InstagramMainActivity",
            "default_keyword": "GUIDE",
            "attempt_follow": True,
            "attempt_comment": True,
            "dm_wait_interval_seconds": 20,
            "quick_reply_passes": 2,
            "thread_scroll_rounds": 3,
            "ui_settle_timeout_seconds": 8,
            "follow_native_links": True,
            "exit_native_after_clipboard_url": True,
            "post_quick_reply_handoff_timeout_seconds": 22,
            "dm_latest_turn_slop_px": 64,
            "max_link_studies": 8,
            "post_open_wait_seconds": 8,
            "boot_timeout_seconds": 240,
            "emulator_launch_args": [],
        },
        "targets": {"instagram": [], "urls": []},
        "extraction": {
            "select_all_first": True,
            "select_all_settle_seconds": 10,
            "select_all_min_chars": 200,
            "select_all_min_chunk_chars": 12,
            "select_all_max_chars": 400_000,
            "try_google_doc_export": True,
            "google_doc_export_first": True,
            "google_doc_export_min_chars": 400,
            "enrich_page_youtube": True,
            "enrich_page_youtube_max": 5,
            "notion_scroll_rounds": 12,
            "notion_min_chars": 80,
        },
        "repo_study": {
            "enabled": True,
            "max_files": 120,
            "max_total_chars": 280_000,
            "max_file_chars": 20_000,
            "archive_timeout_seconds": 120,
            "ripgrep_timeout_seconds": 45,
            "python_ast_summary": True,
            "code_review_graph": False,
            "code_review_graph_timeout_seconds": 300,
            "codeql_enabled": False,
            "codeql_cli": "codeql",
            "codeql_timeout_seconds": 600,
            "codeql_query_suite": "",
        },
    }

    for section, section_defaults in defaults.items():
        if section not in config:
            config[section] = section_defaults
        elif isinstance(section_defaults, dict):
            for key, value in section_defaults.items():
                if key not in config[section]:
                    config[section][key] = value

    # Backward compat: if 'llm' key exists but 'inference' doesn't, copy it
    if "llm" in config and "inference" not in config:
        config["inference"] = config["llm"]

    return config


def sanitize_filename(title: str) -> str:
    """
    Convert a title into a safe, readable filename.

    Examples:
        'Browser Use: AI Agent Framework!' -> 'Browser Use - AI Agent Framework'
        'cursor/ai-tools' -> 'cursor-ai-tools'
    """
    # Replace characters that are illegal in filenames
    cleaned = re.sub(r'[<>:"/\\|?*]', '-', title)
    # Collapse whitespace
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    # Remove leading/trailing dashes and dots
    cleaned = cleaned.strip('-. ')
    # Limit length
    if len(cleaned) > 100:
        cleaned = cleaned[:100].rsplit(' ', 1)[0]
    return cleaned or "untitled"


def normalize_title(title: str) -> str:
    """
    Normalize a title for deduplication comparison.

    Lowercase, strip punctuation, collapse whitespace.
    """
    lowered = title.lower()
    # Remove punctuation
    lowered = lowered.translate(str.maketrans('', '', string.punctuation))
    # Collapse whitespace
    return re.sub(r'\s+', ' ', lowered).strip()


def extract_domain(url: str) -> str:
    """Extract the domain from a URL."""
    try:
        parsed = urlparse(url)
        return parsed.netloc or ""
    except Exception:
        return ""


def is_github_url(url: str) -> bool:
    """Check if a URL is a GitHub repository."""
    return "github.com" in extract_domain(url)


_GOOGLE_DOC_PATH_RE = re.compile(r"(/document/d/[a-zA-Z0-9_-]+)(?:/[^/]*)*", re.I)


def is_google_docs_document_url(url: str) -> bool:
    """True for https://docs.google.com/document/d/{id}/..."""
    try:
        p = urlparse((url or "").strip())
        host = (p.netloc or "").lower()
        return "docs.google.com" in host and "/document/d/" in (p.path or "").lower()
    except Exception:
        return False


def is_notion_public_page_url(url: str) -> bool:
    """
    True for public Notion Site / Notion web pages (not the API).

    Published guides use ``*.notion.site`` or ``notion.so`` hostnames; select-all
    often fails because content lives in nested scrollers and virtualized blocks.
    """
    try:
        host = (urlparse((url or "").strip()).netloc or "").lower().strip(".")
    except Exception:
        return False
    if not host:
        return False
    if host == "notion.so" or host.endswith(".notion.so"):
        return True
    if host.endswith(".notion.site"):
        return True
    if host == "notion.site":
        return True
    return False


def normalize_google_docs_url(url: str) -> str:
    """
    Canonical desktop /edit URL for reliable select-all and rendering.
    Strips mobilebasic, /pub, etc. Drops query/fragment (tracking-safe).
    """
    raw = (url or "").strip()
    if not raw:
        return raw
    try:
        p = urlparse(raw)
        if "docs.google.com" not in (p.netloc or "").lower():
            return raw
        m = _GOOGLE_DOC_PATH_RE.search(p.path or "")
        if not m:
            return raw
        new_path = m.group(1).rstrip("/") + "/edit"
        scheme = p.scheme if p.scheme in ("http", "https") else "https"
        return f"{scheme}://{p.netloc}{new_path}"
    except Exception:
        return raw


def normalize_github_repo_url(url: str) -> str:
    """Normalize mobile / .git / trailing slash to a canonical https://github.com/owner/repo URL."""
    raw = (url or "").strip()
    if not raw:
        return raw
    try:
        parsed = urlparse(raw)
        host = (parsed.netloc or "").lower()
        if "github.com" not in host:
            return raw
        path = (parsed.path or "").strip("/")
        parts = [p for p in path.split("/") if p]
        if len(parts) < 2:
            return raw
        owner, repo = parts[0], parts[1]
        repo = repo.removesuffix(".git")
        return f"https://github.com/{owner}/{repo}"
    except Exception:
        return raw


def _github_repo_root_page_url(url: str) -> bool:
    """True for https://github.com/owner/repo (not blob/raw/wiki paths)."""
    if not is_github_url(url):
        return False
    try:
        path = urlparse(url).path.strip("/")
        if not path:
            return False
        low = path.lower()
        if any(seg in low for seg in ("/blob/", "/raw/", "/blame/", "/commits/", "/issues/", "/pull/", "/actions/", "/settings")):
            return False
        parts = path.split("/")
        return len(parts) >= 2 and bool(parts[0]) and bool(parts[1])
    except Exception:
        return False


def prioritize_native_followup_links(urls: list[str]) -> list[str]:
    """
    Order URLs for desktop browser follow-up after Instagram native capture.

    GitHub in-app pages often scrape README install commands (e.g. apt.llvm.org/llvm.sh)
    into `links`; the real destination is the address bar / Copy link (repo root).
    When a GitHub repo root is present, drop obvious installer-script noise.
    """
    normalized: list[str] = []
    for u in urls or []:
        s = (u or "").strip()
        if not s.startswith("http"):
            continue
        normalized.append(normalize_github_repo_url(s) if is_github_url(s) else s)

    has_repo_root = any(_github_repo_root_page_url(u) for u in normalized)

    def is_noise(u: str) -> bool:
        if not has_repo_root:
            return False
        low = u.lower()
        if "apt.llvm.org" in low:
            return True
        if low.split("?", 1)[0].rstrip("/").endswith(".sh"):
            return True
        if "raw.githubusercontent.com" in low:
            return True
        return False

    seen: set[str] = set()
    out: list[str] = []

    def add(x: str) -> None:
        if x and x not in seen:
            seen.add(x)
            out.append(x)

    for u in normalized:
        if _github_repo_root_page_url(u) and not is_noise(u):
            add(normalize_github_repo_url(u))

    for u in normalized:
        if is_noise(u):
            continue
        add(u if not is_github_url(u) else normalize_github_repo_url(u))

    if not out:
        for u in normalized:
            add(u)

    return out


def is_youtube_url(url: str) -> bool:
    """Check if a URL is a YouTube video."""
    domain = extract_domain(url)
    return "youtube.com" in domain or "youtu.be" in domain


def extract_youtube_urls_from_text(text: str, *, max_urls: int = 5) -> list[str]:
    """Collect distinct YouTube watch / embed / shorts / youtu.be URLs from free-form text."""
    if not text or max_urls <= 0:
        return []
    pattern = re.compile(
        r"https?://(?:www\.)?(?:youtube\.com/(?:watch\?v=[\w-]{6,}|embed/[\w-]{6,}|shorts/[\w-]{6,})"
        r"|youtu\.be/[\w-]{6,})[^\s\"'<>)]*",
        re.I,
    )
    seen: set[str] = set()
    out: list[str] = []
    for m in pattern.finditer(text):
        u = m.group(0).rstrip(".,);\"'")
        if u not in seen:
            seen.add(u)
            out.append(u)
        if len(out) >= max_urls:
            break
    return out


def is_instagram_reel(url: str) -> bool:
    """Check if a URL is an Instagram Reel or post."""
    import re
    return bool(re.search(r'instagram\.com/(reels?|p)/', url))


def format_timestamp() -> str:
    """Return the current UTC timestamp in ISO format."""
    return datetime.now(timezone.utc).isoformat()


def format_date_for_filename() -> str:
    """Return a date string suitable for filenames (YYYY-MM-DD)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def resolve_vault_path(path: str) -> Path:
    """Expand ~ and environment variables in a vault path."""
    return Path(path).expanduser().resolve()


def ensure_vault_structure(vault_path: Path) -> None:
    """
    Create the SigNal Analysis folder structure.

    Notes are grouped by **pipeline channel** (not LLM category):
    github, youtube, notion, pdf, others — plus _sessions and .obsidian.
    """
    directories = [
        vault_path / ".obsidian",
        vault_path / "github",
        vault_path / "youtube",
        vault_path / "notion",
        vault_path / "pdf",
        vault_path / "others",
        vault_path / "_sessions",
    ]

    for directory in directories:
        directory.mkdir(parents=True, exist_ok=True)

    # Create minimal Obsidian config if not present
    obsidian_config = vault_path / ".obsidian" / "app.json"
    if not obsidian_config.exists():
        obsidian_config.write_text(
            '{\n'
            '  "alwaysUpdateLinks": true,\n'
            '  "useMarkdownLinks": false\n'
            '}\n'
        )


# ─── Vault folder by pipeline (not LLM category) ─────────

def note_pipeline_folder(
    *,
    source_type: str = "",
    source_url: str = "",
    github_url: str | None = None,
    notion_url: str | None = None,
    category: str = "",
) -> str:
    """
    Map a saved note to one of: github, youtube, notion, pdf, others.

    Used for vault layout so DM/reel pipelines land in predictable buckets.
    """
    st = (source_type or "").strip().lower()
    su = (source_url or "").strip().lower()
    gu = (github_url or "").strip() if github_url else ""
    cat = (category or "").strip()

    if st == "github_repo" or gu:
        return "github"
    if st == "youtube_video" or cat == "YouTube":
        return "youtube"
    if notion_url or "notion.so" in su:
        return "notion"
    base = su.split("?", 1)[0]
    if base.endswith(".pdf"):
        return "pdf"
    return "others"


# ─── Category Mapping (legacy / display) ────────────────

CATEGORY_FOLDERS: dict[str, str] = {
    "AI Tool": "AI Tools",
    "GitHub Repo": "GitHub Repos",
    "Workflow": "Workflows",
    "Platform": "Platforms",
    "Guide": "Guides",
    "Tutorial": "Tutorials",
    "Resource": "Resources",
    "YouTube": "YouTube",
    "Instagram Reel": "Instagram Reels",
}


def category_to_folder(category: str) -> str:
    """Map a note category to its vault folder name."""
    return CATEGORY_FOLDERS.get(category, "000 Inbox")
