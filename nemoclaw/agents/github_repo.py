"""
Fetch GitHub repository README and metadata via HTTP — no browser-use.

Avoids long LLM-driven browser loops when a DM or native follow-up link is a
normal repo URL; falls back to browser extraction only when this returns None.
"""

from __future__ import annotations

import asyncio
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from nemoclaw.models import RawContent
from nemoclaw.utils import is_github_url, normalize_github_repo_url


def _github_headers(accept: str) -> dict[str, str]:
    h = {
        "User-Agent": "NemoClaw/1.0 (github README fetch)",
        "Accept": accept,
    }
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _parse_owner_repo(url: str) -> tuple[str, str] | None:
    u = normalize_github_repo_url(url)
    path = urlparse(u).path.strip("/")
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        return None
    owner, repo = parts[0], parts[1]
    repo = repo.removesuffix(".git")
    if not owner or not repo:
        return None
    return owner, repo


def _http_get(url: str, headers: dict[str, str], timeout: int = 45) -> bytes:
    req = Request(url, headers=headers)
    with urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _fetch_repo_json(owner: str, repo: str) -> dict | None:
    api = f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}"
    try:
        data = _http_get(api, _github_headers("application/vnd.github+json"))
        return json.loads(data.decode())
    except (HTTPError, URLError, json.JSONDecodeError, UnicodeDecodeError, TimeoutError, OSError):
        return None


def _fetch_readme_via_api(owner: str, repo: str) -> str | None:
    api = f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}/readme"
    try:
        data = _http_get(api, _github_headers("application/vnd.github.raw"))
        text = data.decode("utf-8", errors="replace").strip()
        return text if text else None
    except HTTPError:
        return None
    except (URLError, UnicodeDecodeError, TimeoutError, OSError):
        return None


def _fetch_readme_raw_cdn(owner: str, repo: str) -> str | None:
    for name in ("README.md", "Readme.md", "readme.md"):
        for branch in ("HEAD", "main", "master"):
            raw = f"https://raw.githubusercontent.com/{quote(owner)}/{quote(repo)}/{branch}/{name}"
            try:
                data = _http_get(raw, {"User-Agent": "NemoClaw/1.0"}, timeout=30)
                text = data.decode("utf-8", errors="replace").strip()
                if text:
                    return text
            except HTTPError:
                continue
            except (URLError, UnicodeDecodeError, TimeoutError, OSError):
                continue
    return None


def fetch_github_repo_raw_sync(url: str, creator: str = "") -> RawContent | None:
    """
    Return RawContent with README body plus repo metadata, or None if unreadable.
    """
    if not is_github_url(url):
        return None
    parsed = _parse_owner_repo(url)
    if not parsed:
        return None
    owner, repo = parsed
    canonical = f"https://github.com/{owner}/{repo}"

    readme = _fetch_readme_via_api(owner, repo) or _fetch_readme_raw_cdn(owner, repo)
    if not readme:
        return None

    meta = _fetch_repo_json(owner, repo)
    title = f"{owner}/{repo}"
    desc = ""
    stars = ""
    lang = ""
    if meta:
        title = meta.get("full_name") or title
        desc = (meta.get("description") or "").strip()
        if meta.get("stargazers_count") is not None:
            stars = str(meta["stargazers_count"])
        lang = (meta.get("language") or "").strip()

    header_lines = [f"# {title}", f"Source: {canonical}"]
    if desc:
        header_lines.append(f"Description: {desc}")
    if stars:
        header_lines.append(f"Stars: {stars}")
    if lang:
        header_lines.append(f"Language: {lang}")
    header_lines.extend(["", "## README", ""])
    body = "\n".join(header_lines) + readme

    links = [canonical]
    if meta and meta.get("homepage"):
        hp = (meta["homepage"] or "").strip()
        if hp.startswith("http"):
            links.append(hp)

    return RawContent(
        source_url=canonical,
        source_type="github_repo",
        title=title,
        text=body,
        links=list(dict.fromkeys(links)),
        creator=creator,
    )


async def extract_github_repo(
    url: str, creator: str = "", config: dict | None = None
) -> RawContent | None:
    raw = await asyncio.to_thread(fetch_github_repo_raw_sync, url, creator)
    if not raw:
        return None
    if config:
        from nemoclaw.repo_study.github_local import repo_study_enabled, study_github_repo_local_sync

        if repo_study_enabled(config):
            extra = await asyncio.to_thread(study_github_repo_local_sync, raw.source_url, config)
            if extra:
                raw.text = f"{raw.text}\n\n{extra}"
    return raw
