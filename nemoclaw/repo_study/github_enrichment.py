"""
Optional GitHub repo enrichments inside the ephemeral study tree:

- Python stdlib AST summaries (no install).
- code-review-graph CLI + SQLite graph.db table counts (pip install).
- CodeQL database create (+ optional analyze if a .qls suite path is set).
"""

from __future__ import annotations

import ast
import os
import shutil
import sqlite3
import subprocess
import textwrap
from collections import Counter
from pathlib import Path


def _count_by_suffix(root: Path, limit_walk: int = 8000) -> Counter[str]:
    c: Counter[str] = Counter()
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "venv", ".venv", "dist", "build")]
        for fn in filenames:
            n += 1
            if n > limit_walk:
                return c
            suf = Path(fn).suffix.lower() or "(no ext)"
            c[suf] += 1
    return c


def python_ast_summary(root: Path, max_files: int = 80, max_lines_per_file: int = 2200) -> str | None:
    """Summarize Python modules using stdlib ast (no dependencies)."""
    py_paths: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("node_modules", "venv", ".venv", "__pycache__")]
        for fn in filenames:
            if fn.endswith(".py"):
                py_paths.append(Path(dirpath) / fn)
    if not py_paths:
        return None
    py_paths.sort(key=lambda p: len(str(p)))
    py_paths = py_paths[:max_files]

    imports: Counter[str] = Counter()
    defs = 0
    async_defs = 0
    classes = 0
    parse_errors = 0
    for p in py_paths:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        lines = text.count("\n") + 1
        if lines > max_lines_per_file:
            text = "\n".join(text.splitlines()[:max_lines_per_file])
        try:
            tree = ast.parse(text, filename=str(p))
        except SyntaxError:
            parse_errors += 1
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = (alias.name or "").split(".")[0]
                    if root_mod:
                        imports[root_mod] += 1
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    root_mod = node.module.split(".")[0]
                    if root_mod:
                        imports[root_mod] += 1
            elif isinstance(node, ast.FunctionDef):
                defs += 1
            elif isinstance(node, ast.AsyncFunctionDef):
                async_defs += 1
            elif isinstance(node, ast.ClassDef):
                classes += 1

    top_imp = imports.most_common(25)
    imp_lines = "\n".join(f"- `{m}`: {n}" for m, n in top_imp) if top_imp else "_none extracted_"
    return textwrap.dedent(
        f"""
        ### Python AST summary (stdlib)

        - **Files parsed:** {len(py_paths) - parse_errors} / {len(py_paths)} (syntax errors skipped: {parse_errors})
        - **Functions / async / classes (walked, approximate):** {defs} / {async_defs} / {classes}
        - **Top import roots (approximate):**
        {imp_lines}
        """
    ).strip()


def code_review_graph_section(root: Path, timeout: int) -> str | None:
    exe = shutil.which("code-review-graph")
    if not exe:
        py = shutil.which("python3") or shutil.which("python")
        if not py:
            return None
        cmd = [py, "-m", "code_review_graph", "build"]
    else:
        cmd = [exe, "build"]

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
    except (subprocess.TimeoutExpired, OSError):
        return None

    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    log = "\n".join(x for x in (out, err) if x)
    log = log[:6000] + ("\n… [truncated]\n" if len(log) > 6000 else "")

    db = root / ".code-review-graph" / "graph.db"
    stats_lines: list[str] = []
    if db.is_file():
        try:
            con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
            try:
                tables = [
                    r[0]
                    for r in con.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                    ).fetchall()
                    if r[0] and not r[0].startswith("sqlite_")
                ]
                stats_lines.append(f"- **graph.db tables:** {', '.join(tables[:40])}")
                for t in tables[:12]:
                    try:
                        n = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                        stats_lines.append(f"  - `{t}` rows: {n}")
                    except sqlite3.Error:
                        continue
            finally:
                con.close()
        except sqlite3.Error:
            stats_lines.append("- _Could not read graph.db (locked or schema mismatch)._")

    body = ["### code-review-graph (Tree-sitter graph)", ""]
    body.append(f"- **exit code:** {proc.returncode}")
    if stats_lines:
        body.extend(stats_lines)
    body.extend(["", "**CLI log (excerpt):**", "```", log or "_empty_", "```"])
    return "\n".join(body)


def codeql_section(root: Path, rc: dict) -> str | None:
    if not rc.get("codeql_enabled"):
        return None
    codeql = rc.get("codeql_cli") or "codeql"
    if not shutil.which(codeql):
        return None

    counts = _count_by_suffix(root)
    py_n = counts.get(".py", 0)
    js_n = counts.get(".js", 0) + counts.get(".ts", 0) + counts.get(".tsx", 0)
    lang = None
    if py_n >= 2 and py_n >= js_n:
        lang = "python"
    elif js_n >= 3:
        lang = "javascript"
    else:
        return "### CodeQL\n\n_Skipped — not enough `.py` / `.js` / `.ts` files to pick a language._"

    db_dir = root / "_nemoclaw_codeql_db"
    if db_dir.exists():
        shutil.rmtree(db_dir, ignore_errors=True)

    timeout = int(rc.get("codeql_timeout_seconds", 600))
    create_cmd = [
        codeql,
        "database",
        "create",
        str(db_dir),
        f"--language={lang}",
        "--build-mode=none",
        "--source-root=.",
        "--overwrite",
    ]
    try:
        cproc = subprocess.run(
            create_cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (subprocess.TimeoutExpired, OSError) as e:
        return f"### CodeQL\n\n_Database create failed: {e}_"

    clog = ((cproc.stdout or "") + "\n" + (cproc.stderr or "")).strip()[:8000]
    lines = [
        "### CodeQL",
        "",
        f"- **language:** `{lang}`",
        f"- **database create exit:** {cproc.returncode}",
        "",
        "**create log (excerpt):**",
        "```",
        clog or "_empty_",
        "```",
    ]

    suite = (rc.get("codeql_query_suite") or "").strip()
    if cproc.returncode != 0 or not suite:
        if not suite:
            lines.append(
                "\n_Set `repo_study.codeql_query_suite` to a `.qls` path to run `codeql database analyze`._"
            )
        return "\n".join(lines)

    out_txt = root / "_nemoclaw_codeql_analyze.txt"
    aproc = subprocess.run(
        [
            codeql,
            "database",
            "analyze",
            str(db_dir),
            suite,
            "--threads=2",
            "--format=table",
            f"--output={out_txt}",
        ],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    table = ""
    if out_txt.is_file():
        try:
            table = out_txt.read_text(encoding="utf-8", errors="replace")
        except OSError:
            table = ""
    table = table[:50_000] + ("\n… [truncated]\n" if len(table) > 50_000 else "")
    lines.extend(
        [
            "",
            f"- **analyze exit:** {aproc.returncode}",
            "",
            "**analyze table (truncated):**",
            "```",
            table or ((aproc.stdout or "") + "\n" + (aproc.stderr or ""))[:50_000] or "_empty_",
            "```",
        ]
    )
    return "\n".join(lines)


def build_enrichment_sections(root: Path, rc: dict) -> str:
    """Return markdown sections to append (may be empty)."""
    parts: list[str] = []

    if rc.get("python_ast_summary", True):
        ast_block = python_ast_summary(root)
        if ast_block:
            parts.append(ast_block)

    if rc.get("code_review_graph", False):
        crg = code_review_graph_section(root, int(rc.get("code_review_graph_timeout_seconds", 300)))
        if crg:
            parts.append(crg)

    cql = codeql_section(root, rc)
    if cql:
        parts.append(cql)

    if not parts:
        return ""
    return "\n\n".join(parts)
