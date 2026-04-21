# SigNal / NemoClaw — GitHub analysis & vault layout

## Why README + raw snippets are not enough

A GitHub repo is not a document; it is a **system of modules** connected by imports, calls, data flow, and build config. A README is marketing and onboarding; it often lags the code. To produce a **precise, detailed** markdown report, the analysis model needs:

1. **Structural truth** — What languages, entrypoints, packages, and major symbols exist (not guessed from prose).
2. **Relationship signal** — How pieces depend on each other (import/call graph), so the LLM can describe architecture instead of listing files.
3. **Quality / risk signal (optional)** — Static checks (e.g. CodeQL) that flag patterns worth mentioning in “limitations / security / maintainability.”

Large-language-model passes alone, even with long context, **hallucinate structure** unless grounded in **parsed or queried** facts. The pattern is: **deterministic extraction → compact structured summary → LLM synthesis into the final note.**

---

## What was implemented (current codebase)

### 1. README + API metadata (`nemoclaw/agents/github_repo.py`)

- Resolves `owner/repo`, fetches README (GitHub API + CDN fallback) and optional repo JSON (description, stars, language, homepage).
- Produces `RawContent` with `source_type="github_repo"`.

### 2. Ephemeral local study (`nemoclaw/repo_study/github_local.py`)

- Downloads a **zipball** from `codeload.github.com` into a **`tempfile.TemporaryDirectory`** (prefix `nemoclaw-repo-study-`).
- Inlines bounded text from source-like files (extensions + manifests + extensionless `README`, `LICENSE`, …).
- Optionally uses **`ripgrep`** (`rg --files`) when available for a cleaner file list.
- **Always deletes** the tree when the `TemporaryDirectory` context exits — nothing remains on disk.
- Respects `repo_study.*` limits in `config.yaml` / `load_config` defaults (`max_files`, `max_total_chars`, …).
- Optional `GITHUB_TOKEN` / `GH_TOKEN` for archive/API access.

### 3. Orchestrator routing (`nemoclaw/orchestrator.py`)

- Native DM link study: **YouTube** → transcript path; **GitHub** → `extract_github_repo(..., config=...)`; **else** → browser/PDF extraction.

### 4. Analysis budget (`nemoclaw/analysis.py`)

- For `source_type == "github_repo"`, analysis prompt includes up to **120 000** characters so the extra corpus can influence the note.

### 5. Vault layout by **pipeline channel** (`nemoclaw/utils.py` + `nemoclaw/vault.py`)

- Notes are stored under the vault root in: **`github/`**, **`youtube/`**, **`notion/`**, **`pdf/`**, **`others/`** (plus **`_sessions/`**, **`.obsidian/`**).
- Mapping uses `source_type`, `github_url`, `notion_url`, and URL heuristics — not only LLM “category.”

---

## What was added in this iteration (graph / AST / CodeQL)

### A. Python AST summary (stdlib, on by default)

- Walks a capped set of `.py` files under the temp tree, parses with **`ast`**, aggregates:
  - file count, top-level defs/classes/async, import module roots (sampled).
- Appends a **“Python AST summary”** section to the GitHub study corpus. **No extra install.**

### B. code-review-graph (optional tool, not a VS Code extension)

- **Product:** CLI + local graph DB under `.code-review-graph/graph.db` (SQLite), built from Tree-sitter.
- **Install:** `pip install code-review-graph` (and optional extras per their docs); CLI `code-review-graph` on `PATH`.
- **NemoClaw:** If `repo_study.code_review_graph: true`, runs `code-review-graph build` in the temp repo root (timeout configurable). On success, reads **SQLite table row counts** from `graph.db` for a compact **structural index** line in the corpus.
- **Why it helps:** Gives real **multi-language graph** grounding vs README-only.
- **Not** an “extension” — it is a **Python package + CLI** you install in the environment that runs Nemoclaw.

### C. CodeQL (optional CLI, heavy)

- **Product:** GitHub CodeQL **CLI** + **query packs** (downloaded or vendored). Used in CI for security/quality queries.
- **Install:** Install CodeQL CLI; run `codeql pack download` / set up search path per [CodeQL docs](https://docs.github.com/en/code-security/codeql-cli).
- **NemoClaw:** If `repo_study.codeql_enabled: true` and `codeql` is on `PATH`, runs `codeql database create` with `--build-mode=none` for **Python** or **javascript** when file counts suggest that language. If `repo_study.codeql_query_suite` is set (path to a `.qls` suite), runs **`codeql database analyze`** and inlines a **truncated table** into the corpus.
- **Why it helps:** Adds **query-backed** findings (security/quality) the LLM can cite — when the DB build and packs succeed.
- **Caveats:** Large, slow, may fail without a correct language/build mode; not suitable for every DM link on a phone-tethered run unless timeouts are generous.

---

## What you should do after pulling this code

1. **Config** — Edit `config.yaml` `repo_study` block:
   - Set `code_review_graph: true` after `pip install code-review-graph`.
   - Set `codeql_enabled: true` only when CodeQL CLI + packs are installed; set `codeql_query_suite` to a real suite path if you want analyze output (not just DB create).

2. **Operational** — First runs on big repos will be **slower**; tune `*_timeout_seconds` and `max_*` caps.

3. **Vault** — Open `~/Desktop/SigNal-Analysis` in Obsidian; notes land under **`github/`**, **`youtube/`**, **`notion/`**, **`pdf/`**, **`others/`** (plus **`_sessions/`**). A one-time reset removed prior test notes and the old category folders (`GitHub Repos`, `AI Tools`, …). **`knowledge_index.json`** was removed with that reset; dedup starts fresh on the next save.

4. **Future improvements** (not implemented here)

   - Tree-sitter summaries for **non-Python** languages (Rust/Go/TS) without full code-review-graph.
   - Per-link-type prompts (Notion/blog) with dedicated extractors instead of generic browser extraction.
   - Incremental cache of graph/CodeQL results keyed by `owner/repo@sha` (privacy + speed tradeoff).

---

## Summary table

| Layer              | Install                    | Role                                      |
|-------------------|----------------------------|-------------------------------------------|
| README + zip scan | None (HTTP + stdlib)       | Baseline text corpus                      |
| Python `ast`      | None                       | Cheap structural ground truth for Python  |
| code-review-graph | `pip install …` + CLI      | Multi-lang graph index (SQLite stats)     |
| CodeQL            | CodeQL CLI + query packs   | Deep static queries when configured       |
| Final MD note     | Existing LLM (any provider)| Synthesis into vault note                 |

The **final markdown quality** still depends on the **analysis model**, but the **inputs** are now much closer to “what the repo actually is.”
