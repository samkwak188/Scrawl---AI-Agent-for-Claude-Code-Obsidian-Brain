"""
Download a GitHub repo archive to a temp directory, scan key source files,
optionally list paths via ripgrep, then delete the tree.

All unpacked data lives under tempfile.TemporaryDirectory — removed on exit.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from nemoclaw.utils import is_github_url

# Deferred import of github_repo helpers avoids import cycles at package load.

SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {
        "node_modules",
        "dist",
        "build",
        "target",
        ".next",
        "venv",
        ".venv",
        "__pycache__",
        ".gradle",
        "Pods",
        "DerivedData",
        "htmlcov",
        ".tox",
        ".mypy_cache",
        ".ruff_cache",
        ".git",
    }
)

TEXT_SUFFIXES: frozenset[str] = frozenset(
    {
        ".md",
        ".txt",
        ".py",
        ".rs",
        ".go",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".tsx",
        ".jsx",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".xml",
        ".html",
        ".css",
        ".scss",
        ".sh",
        ".bash",
        ".zsh",
        ".cs",
        ".java",
        ".kt",
        ".swift",
        ".rb",
        ".php",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".zig",
        ".scala",
        ".vue",
        ".svelte",
        ".ex",
        ".exs",
        ".fs",
        ".fsx",
        ".clj",
    }
)

# Filenames with no extension (common in minimal repos / GitHub templates)
PLAIN_TEXT_NAMES: frozenset[str] = frozenset(
    {
        "README",
        "LICENSE",
        "COPYING",
        "CONTRIBUTING",
        "CHANGELOG",
        "CODE_OF_CONDUCT",
    }
)

MANIFEST_NAMES: frozenset[str] = frozenset(
    {
        "package.json",
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "requirements.txt",
        "Cargo.toml",
        "go.mod",
        "go.sum",
        "Makefile",
        "Dockerfile",
        "compose.yaml",
        "docker-compose.yml",
        "docker-compose.yaml",
        "tsconfig.json",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "Gemfile",
        "mix.exs",
        "README.md",
        "Readme.md",
        "readme.md",
    }
)


def _repo_study_config(config: dict | None) -> dict:
    if not config:
        return {}
    return config.get("repo_study") or {}


def repo_study_enabled(config: dict | None) -> bool:
    return bool(_repo_study_config(config).get("enabled", True))


def _archive_url(owner: str, repo: str, branch: str) -> str:
    return f"https://codeload.github.com/{quote(owner)}/{quote(repo)}/zip/refs/heads/{quote(branch)}"


def _download_zip(url: str, timeout: int) -> bytes | None:
    headers = {"User-Agent": "NemoClaw/1.0 (repo archive)"}
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = Request(url, headers=headers)
    try:
        with urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except (HTTPError, URLError, TimeoutError, OSError):
        return None


def _extract_zip_root(workdir: Path, data: bytes) -> Path | None:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        zf.extractall(workdir)
    except (zipfile.BadZipFile, OSError):
        return None
    subs = [p for p in workdir.iterdir() if p.is_dir()]
    if len(subs) == 1:
        return subs[0]
    return workdir if workdir.exists() else None


def _should_skip_dir(name: str) -> bool:
    if name in SKIP_DIR_NAMES:
        return True
    if name.startswith(".") and name not in (".github",):
        return True
    return False


def _rg_file_list(root: Path, timeout: int) -> list[Path] | None:
    rg = shutil.which("rg")
    if not rg:
        return None
    try:
        proc = subprocess.run(
            [
                rg,
                "--files",
                "--glob",
                "!**/node_modules/**",
                "--glob",
                "!**/.git/**",
                "--glob",
                "!**/dist/**",
                "--glob",
                "!**/build/**",
                "--glob",
                "!**/target/**",
            ],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode not in (0, 1):
        return None
    paths: list[Path] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        p = root / line
        if p.is_file():
            paths.append(p)
    return paths


def _walk_collect_paths(root: Path, max_paths: int) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        dirnames[:] = [d for d in dirnames if not _should_skip_dir(d)]
        for fn in filenames:
            if len(out) >= max_paths:
                return out
            p = Path(dirpath) / fn
            if (
                p.suffix.lower() in TEXT_SUFFIXES
                or p.name in MANIFEST_NAMES
                or p.name in PLAIN_TEXT_NAMES
            ):
                out.append(p)
    return out


def _read_snippet(path: Path, max_chars: int) -> str:
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    if b"\x00" in raw[:8000]:
        return ""
    try:
        text = raw.decode("utf-8", errors="replace")
    except Exception:
        return ""
    text = text.strip()
    if len(text) > max_chars:
        text = text[: max_chars - 20] + "\n… [truncated]\n"
    return text


def study_github_repo_local_sync(url: str, config: dict | None) -> str | None:
    """
    Clone-less study: download zipball into a temp dir, scan files, delete dir.

    Returns markdown to append to RawContent, or None if skipped/failed.
    """
    if not repo_study_enabled(config):
        return None
    if not is_github_url(url):
        return None

    from nemoclaw.agents.github_repo import _fetch_repo_json, _parse_owner_repo

    rc = _repo_study_config(config)
    max_files = int(rc.get("max_files", 120))
    max_total_chars = int(rc.get("max_total_chars", 280_000))
    max_file_chars = int(rc.get("max_file_chars", 20_000))
    archive_timeout = int(rc.get("archive_timeout_seconds", 120))
    rg_timeout = int(rc.get("ripgrep_timeout_seconds", 45))

    parsed = _parse_owner_repo(url)
    if not parsed:
        return None
    owner, repo = parsed
    meta = _fetch_repo_json(owner, repo)
    branches: list[str] = []
    if meta and meta.get("default_branch"):
        branches.append(str(meta["default_branch"]))
    for b in ("main", "master"):
        if b not in branches:
            branches.append(b)

    data: bytes | None = None
    used_branch = ""
    for br in branches:
        data = _download_zip(_archive_url(owner, repo, br), archive_timeout)
        if data:
            used_branch = br
            break
    if not data:
        return None

    header: list[str] = [
        "## Local repository study (ephemeral)",
        "",
        f"Downloaded GitHub archive (`{used_branch}`) into a temporary directory, scanned source files, "
        f"then **deleted** the tree. No local copy remains.",
        "",
    ]

    with tempfile.TemporaryDirectory(prefix="nemoclaw-repo-study-") as tmp:
        work = Path(tmp)
        root = _extract_zip_root(work, data)
        if not root or not root.is_dir():
            return None

        from nemoclaw.repo_study.github_enrichment import build_enrichment_sections

        enrichment = build_enrichment_sections(root, rc).strip()

        paths = _rg_file_list(root, rg_timeout)
        if paths is None:
            paths = _walk_collect_paths(root, max_paths=max(500, max_files * 4))

        def sort_key(p: Path) -> tuple[int, int, str]:
            try:
                rel = p.relative_to(root)
                depth = len(rel.parts)
                key = str(rel).lower()
            except ValueError:
                depth = 999
                key = p.name.lower()
            pri = 0 if p.name in MANIFEST_NAMES or p.name in PLAIN_TEXT_NAMES else 1
            return (pri, depth, key)

        paths = sorted(set(paths), key=sort_key)

        file_parts: list[str] = []
        total_chars = 0
        used = 0
        for p in paths:
            if used >= max_files:
                break
            if not p.is_file():
                continue
            suf = p.suffix.lower()
            if (
                suf not in TEXT_SUFFIXES
                and p.name not in MANIFEST_NAMES
                and p.name not in PLAIN_TEXT_NAMES
            ):
                continue
            try:
                rel_s = p.relative_to(root).as_posix()
            except ValueError:
                rel_s = p.name
            snippet = _read_snippet(p, max_file_chars)
            if not snippet:
                continue
            block = f"### `{rel_s}`\n\n```\n{snippet}\n```\n"
            if total_chars + len(block) > max_total_chars:
                file_parts.append(
                    f"_Stopped after {used} files ({total_chars} chars) — `repo_study.max_total_chars` cap._\n"
                )
                break
            file_parts.append(block)
            total_chars += len(block)
            used += 1

        if used == 0 and not enrichment:
            return None

        stats_line = f"**Files inlined:** {used} · **Approx. corpus chars:** {total_chars}\n"
        out = list(header)
        # Enrichment sections (AST, CodeQL, code-review-graph) come FIRST so that
        # analysis-prompt truncation always preserves the structured findings and
        # only sacrifices raw file listings at the tail.
        if enrichment:
            out.extend([enrichment, ""])
        out.extend(["---", stats_line, ""])
        # File listings come last — these are the first to be cut if the total
        # text exceeds the analysis content limit in analysis.py.
        out.extend(file_parts)

    return "\n".join(out)
