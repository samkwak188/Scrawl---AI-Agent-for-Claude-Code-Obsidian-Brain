# SigNal / NemoClaw — Changelog & architecture (as of current tree)

This document records **what changed** in the codebase (focused on recent engineering work), confirms **what was not changed** for Instagram Reels, and describes **end-to-end workflows** as implemented today.

**Microsoft Agent Lightning:** summary in **§5** below; full specification in **[docs/agent-lightning.md](./docs/agent-lightning.md)** (use this path on case-insensitive filesystems where `changelog.md` and `CHANGELOG.md` are the same file).

---

## 1. Instagram Reels workflow — verification

### 1.1 Files that implement the web (Playwright) Reels pipeline

| File | Role |
|------|------|
| `nemoclaw/agents/reels.py` | Caption extraction, gated-pattern detection, ghost login, profile-first follow, comment keyword, DM polling, guide-link study, `ReelsAgent.extract()` |
| `nemoclaw/instagram_patterns.py` | Caption regexes / keyword mining helpers used by Reels |
| `nemoclaw/orchestrator.py` | `_extract_reel()` → constructs `ReelsAgent`, then `analysis_engine.analyze()` → `vault.save_note()` |

### 1.2 Was the Reels pipeline changed?

**No — not in the same body of work that added GitHub repo study, vault channels, and `plans.md`.**

- **`nemoclaw/agents/reels.py`** — not modified for those features.
- **`nemoclaw/agents/instagram_native.py`** — not modified for those features.
- **`nemoclaw/instagram_patterns.py`** — not modified for those features.

### 1.3 Indirect touchpoints (behavior outside Reels code, but visible in hybrid/native runs)

These files **were** updated for GitHub/vault/analysis plumbing. They affect **only** paths that call into them, not the core Reels Playwright state machine:

| File | Effect on Reels |
|------|------------------|
| `nemoclaw/orchestrator.py` | **`_extract_reel()`** — unchanged. **`extract_instagram_native()`** Phase 3 (link study): GitHub links now call `extract_github_repo(..., config=self.config)` (README + optional `repo_study` zip/AST/graph/CodeQL). YouTube still uses `extract_youtube`; other links use `ExtractionAgent.extract_from_url`. |
| `nemoclaw/analysis.py` | Added a dedicated branch for `source_type == "github_repo"` (larger context window). Instagram reel / DM types still use **`REELS_ANALYSIS_PROMPT`** and the same quality override as before. |
| `nemoclaw/agents/extraction.py` | GitHub URLs: try `extract_github_repo(..., config=self.config)` before browser. Used by generic extract and native link study — **not** by `ReelsAgent`’s internal engage loop unless something later routes through `ExtractionAgent` for the same URL. |
| `nemoclaw/vault.py` | All notes save under **pipeline folders** (`github/`, `youtube/`, …) via `note_pipeline_folder()`. Reel notes typically land in **`others/`** unless `source_type`/URLs map to youtube/notion/pdf/github. |

**Conclusion:** The **Instagram Reels workflow logic** (caption → gated detect → engage → DM → guide links inside `reels.py`) is **the same as before** those changes. **Hybrid native** runs gain richer **post-DM GitHub** enrichment when the follow-up URL is GitHub; that is orchestrator-level, not a rewrite of `hybrid_native_browser_reel_session` in `instagram_native.py`.

---

## 2. Code changes recorded (recent engineering)

### 2.1 GitHub extraction (no browser for default repo URLs)

- **`nemoclaw/agents/github_repo.py`**  
  - `fetch_github_repo_raw_sync`: README + metadata via GitHub API / CDN.  
  - `extract_github_repo(url, creator, config=None)`: optional **repo study** append when `config` is passed and `repo_study.enabled`.

### 2.2 Ephemeral local repo study (`repo_study`)

- **`nemoclaw/repo_study/github_local.py`**  
  - Zipball download → `TemporaryDirectory` → bounded file inlining → optional `ripgrep` file list → **directory always deleted**.

- **`nemoclaw/repo_study/github_enrichment.py`**  
  - **Python AST** summary (stdlib `ast`) over `.py` files — default on via config.  
  - **code-review-graph** (optional): `code-review-graph build` + SQLite `graph.db` table row counts + CLI log excerpt.  
  - **CodeQL** (optional): `codeql database create` (`--build-mode=none` for python/javascript heuristics); optional `database analyze` if `codeql_query_suite` is set.

- **`nemoclaw/repo_study/__init__.py`** — package exports.

### 2.3 Orchestrator

- **`nemoclaw/orchestrator.py`**  
  - Native link study: **YouTube** → `extract_youtube`; **GitHub** → `extract_github_repo(..., config=self.config)`; else **`ExtractionAgent.extract_from_url`**.

### 2.4 Extraction agent

- **`nemoclaw/agents/extraction.py`**  
  - After normalizing GitHub URL: **`extract_github_repo(..., self.config)`** before PDF/browser path.

### 2.5 Analysis engine

- **`nemoclaw/analysis.py`**  
  - **`github_repo`**: analysis input up to **120 000** characters.  
  - Other types unchanged (YouTube 12k, reels 10k, default 8k caps on prompt `content`).

### 2.6 Configuration defaults

- **`nemoclaw/utils.py` — `load_config` defaults**  
  - `repo_study`: `enabled`, limits, `python_ast_summary`, `code_review_graph`, `codeql_*`, timeouts.  
  - **`note_pipeline_folder()`** — maps notes to `github` / `youtube` / `notion` / `pdf` / `others`.  
  - **`ensure_vault_structure()`** — creates those folders + `_sessions` + `.obsidian` (removed old category folders like `GitHub Repos`, `AI Tools`, …).

### 2.7 Vault

- **`nemoclaw/vault.py`**  
  - **`_build_note_path`** uses **`note_pipeline_folder(...)`** instead of **`category_to_folder`**.  
  - **`get_stats`** skips `._*` dirs when scanning.

- **User vault path** (`~/Desktop/SigNal-Analysis`) was **reset** (test files removed, new folder layout created). **`knowledge_index.json`** was removed with that reset (fresh dedup index on next save).

### 2.8 Project docs

- **`plans.md`** — rationale for GitHub analysis depth, what is implemented, what to install (code-review-graph, CodeQL), operational notes.  
- **`CHANGELOG.md`** — this file (architecture + history).  
- **`docs/agent-lightning.md`** — Microsoft **Agent Lightning** integration (telemetry, training entrypoint, env vars, file tables).  
- **`config.yaml`** — `repo_study` block extended with enrichment toggles; optional **`agent_lightning`** block (see `docs/agent-lightning.md`).

### 2.9 Legacy / unchanged mapping

- **`category_to_folder`** and **`CATEGORY_FOLDERS`** remain in **`nemoclaw/utils.py`** for backward compatibility / display but **vault file placement** no longer uses them.

### 2.10 Instagram native & hybrid DM → desktop Phase 3 (April 2026)

End-to-end work to make **⋮ → Copy link / in-app browser URLs** drive **desktop browser study** reliably, exit the **emulator** promptly, and avoid false handoffs / empty rounds in DM progression.

#### `nemoclaw/models.py`

- **`RawContent.instagram_native_clipboard_urls`** — `list[str]`, default empty. Populated by the native agent with URLs intended for **Phase 3 only** (deduped, order preserved). Distinct from **`links`**, which may still carry thread/WebView context for analysis text.

#### `nemoclaw/orchestrator.py` — `extract_instagram_native`

- For **`raw.source_type == "instagram_dm_native"`**, Phase 3 **`native_links`** come **only** from **`raw.instagram_native_clipboard_urls`** (capped by **`max_link_studies`**).
- **Removed** the fallback that repopulated Phase 3 from all `http(s)` entries in **`raw.links`** when a host filter removed everything (that caused wrong URLs to open).
- If **`follow_native_links`** is on but the clipboard list is empty: Phase 3 is **skipped** with a clear console message (no scraped-link substitute).
- Logs each Phase 3 URL on its own line before opening the desktop browser.

#### `nemoclaw/agents/instagram_native.py`

- **`AndroidInstagramController.send_thread_message(text)`** — Focuses the DM composer (`row_thread_composer_edittext` / fallbacks), types the string, taps **Send** or sends Enter (ADB/Appium). Used when the bot asks for a **keyword** but there is no CTA chip.
- **`leave_in_app_browser_for_phase_handoff`** — After a URL is captured, closes the in-app WebView (close button + back) and optionally returns to the creator DM so the native leg does not idle in the browser chrome.
- **`detect_external_handoff`** — Returns **`None`** when still on **`is_direct_thread_surface()`** or **`is_message_request_surface()`** inside Instagram, so DM chrome is not mistaken for an external handoff.
- **`copy_in_app_browser_link`** — Tries ⋮ → **Copy link** + clipboard parse first; on failure uses the **address bar** URL read via **`read_browser_url()`** before giving up. Returns **`(url, bool)`** where the URL is whatever was recovered (clipboard or bar).
- **`wait_for_cta_handoff`** — When only a **domain** subtitle exists, fills **`snapshot["url"]`** from the address bar or infers **`https://{domain}`** so handoffs are not URL-empty.
- **DM progression loop (rewritten)** — Per round: message request → follow-from-thread (once) → refresh payload → **CTA tap** → **quick-reply** → **`send_thread_message(engage_keyword)`** once if no buttons. Stops further rounds as soon as **`dm_clipboard_verbatim`** is non-empty.
- **`_tap_cta_and_capture`** — After CTA + **`wait_for_cta_handoff`**, **`_record_handoff`** runs; if still no URL, merges candidates from **`_collect_thread_external_url_candidates(thread_payload)`** and, if found, appends to **`dm_clipboard_verbatim`** and **returns immediately** (no second wait on system browser / no “return to DM and keep looping” when a URL was the goal). Force-restart Instagram is a **last resort** (once per config).
- **`_record_handoff`** — Any handoff **`url`** that passes **`_looks_like_url`** is appended to **`dm_clipboard_verbatim`** (no longer gated on a clipboard-only flag).
- **Post-loop** — Clipboard recovery still runs if the list is empty; if **`dm_clipboard_verbatim`** is non-empty, **`leave_in_app_browser_for_phase_handoff`** runs and the **final native screenshot** is skipped to shorten the native tail.
- **Defaults / pacing** — **`thread_progression_rounds`** default lowered (**4 → 3** in code); **`nemoclaw/utils.py`** defaults: **`dm_wait_interval_seconds`** 30→20, **`quick_reply_passes`** 3→2, **`thread_scroll_rounds`** 4→3.

#### `nemoclaw/agents/extraction.py`

- **`ExtractionAgent.extract_from_url`** — Passes **`initial_actions=[{"navigate": {"url": url, "new_tab": False}}]`** and **`directly_open_url=False`** so browser-use always performs an explicit first navigation. Avoids the case where **`EXTRACTION_NATIVE_DEEP_TASK`** mentions multiple URL-like strings and auto-open is skipped, leaving the agent on a blank or wrong page.

#### `nemoclaw/agents/prompts.py`

- **`EXTRACTION_TASK_TEMPLATE`** / **`EXTRACTION_NATIVE_DEEP_TASK`** — Open with “browser is already opening (or open on) this exact URL”; instruct to stay on the destination and not wander. YouTube bullet rephrased to avoid embedding literal **`youtube.com` / `youtu.be`** substrings that confused URL extraction in the task text.

#### Behavioral summary

- **Phase 3** opens **only** URLs carried in **`instagram_native_clipboard_urls`** for **`instagram_dm_native`** (plus existing GitHub/YouTube branches inside the loop).
- **Native leg** tries to **leave the in-app browser** and **close drivers** in **`finally`** before orchestrator starts Phase 3; desktop navigation uses **`navigate`** (same effect as paste + go).

---

## 3. End-to-end workflows (current behavior)

### 3.1 Entry points

| Command | Handler | Purpose |
|---------|---------|---------|
| `signal_cli.py discover --creators ...` | `cmd_discover` → `NemoClawOrchestrator.run_session` | Session over IG creators from args + config `targets.instagram` |
| `signal_cli.py session` | `cmd_session` | Same, optional `--creators` / `--urls` overrides |
| `signal_cli.py extract --url URL` | `cmd_extract` → `extract_single` | Single URL routing |
| `signal_cli.py instagram-native --url REEL_URL` | `cmd_instagram_native` → `extract_instagram_native` | Hybrid/native pipeline |
| `signal_cli.py stats` | Vault stats | Counts notes per top-level folder |
| `signal_gui.py` | GUI (separate) | Not detailed here |

Config: **`nemoclaw.utils.load_config`** merges defaults with **`config.yaml`**.

---

### 3.2 `run_session` (discovery + URLs)

1. Merge **Instagram handles** and **URL targets** from CLI + `config.targets`.
2. Open one **browser-use** browser + LLM for discovery/extraction.
3. **Per creator** (`DiscoveryAgent.browse_creator`): browser agent saves **`DiscoveredPost`** entries via tool.
4. **Per post** (`_process_discovered_post`):  
   - `ExtractionAgent.extract_from_instagram_post(post.url)`  
   - Optionally follow up to **3** links with `extract_from_url` if they yield richer text  
   - `AnalysisEngine.analyze` → `VaultManager.save_note`
5. **Per direct URL** (`_process_url`):  
   - YouTube → `_extract_youtube`  
   - Instagram reel URL → `_extract_reel` (same as §3.4)  
   - Else → `extract_from_url` → analyze → vault

Session ends with **`save_session_report`** under vault **`_sessions/`**.

---

### 3.3 `extract_single` (one URL)

1. **YouTube** → `_extract_youtube` (transcript/metadata agents) → analyze → vault.  
2. **Instagram Reel** (`is_instagram_reel`) → **`_extract_reel`** (§3.4).  
3. **Else** → `ExtractionAgent.extract_from_url` (GitHub fast path, PDF sniff, or browser-use agent) → analyze → vault.

---

### 3.4 Web Instagram Reels — `ReelsAgent.extract` (`reels.py`)

High-level sequence:

1. **Caption** — `_direct_extract_caption` (Playwright); fallback **`_llm_extract_caption`** (browser-use) if needed.  
2. **Gating** — `detect_gated_pattern(caption)` from **`instagram_patterns`**.  
3. **Engage eligibility** — `agent.mode == engage` and **`instagram_ghost`** username/password; optional **`always_engage`**.  
4. If gated + can engage → **`_engage_full_pipeline`** (login ghost, profile follow + display name, return to reel, comment keyword, DM thread harvest, link resolution, optional content study). Uses **single long-lived Playwright session** where designed.  
5. If pattern is **bio_link** → **`_direct_extract_bio_link`**.  
6. If still caption-only → try **guide link** from collected links (`_find_guide_link` + `_scrape_page_content` in extra browser).  
7. Build **`RawContent`** (`source_type="instagram_reel"`, `gated_type`, `engage_keyword`, links).  
8. Orchestrator runs **`AnalysisEngine.analyze`** → **`VaultManager.save_note`**.

**Saving folder:** Typically **`others/`** unless frontmatter routing hits youtube/notion/pdf/github via `note_pipeline_folder` rules on `source_type` / URLs / `github_url` / `notion_url`.

---

### 3.5 Instagram native + hybrid (`extract_instagram_native`)

1. **`InstagramNativeAgent.extract(reel_url)`**  
   - If **`hybrid_browser_engage`** and ghost credentials: **`hybrid_native_browser_reel_session`** from **`reels.py`** (browser comment/follow first), then Android/Appium path for DMs/CTAs.  
   - Else: emulator-only native flow (same module, large file).  
   - Produces **`RawContent`** with **`source_type="instagram_dm_native"`**, **`instagram_native_clipboard_urls`** (Phase 3 targets), **`links`** (often aligned with clipboard URLs when captured; may include thread-derived URLs for context), DM/caption text, trace, screenshots as implemented.

2. **Orchestrator Phase 3** — For **`instagram_dm_native`**, **`native_links`** = **`raw.instagram_native_clipboard_urls`** only (deduped, capped by **`max_link_studies`**). If empty, Phase 3 is skipped (no fallback to all `http` links in **`raw.links`**). For other source types that ever hit this path with different `source_type`, **`native_links`** still use **`_is_native_followup_link`** + **`prioritize_native_followup_links`** on **`raw.links`**.

3. **Link study** (up to **`max_link_studies`**):  
   - **YouTube** → `extract_youtube`  
   - **GitHub** → `extract_github_repo(link, creator, config=self.config)` — includes README + **`repo_study`** (zip, AST, optional graph/CodeQL)  
   - **Else** → `ExtractionAgent.extract_from_url` (explicit initial **`navigate`** to the URL, then browser-use extraction; PDF/GitHub fast paths unchanged)

4. Concatenate enriched text into **`raw.text`**, merge links.

5. **`AnalysisEngine.analyze`** → **`save_note`**.

---

### 3.6 Generic / GitHub / PDF / browser extraction (`ExtractionAgent.extract_from_url`)

1. Normalize GitHub repo URL.  
2. **`extract_github_repo`** (README + optional local study). If text returned → **done** (no browser-use for that URL).  
3. Else **PDF** fetch by `Content-Type` / extension (`_try_fetch_pdf_sync`).  
4. Else **browser-use `Agent`** with `nemoclaw_record_page` tool and task template (GitHub-specific prompt if still GitHub after failed fast path — rare).

---

### 3.7 YouTube (`nemoclaw/agents/youtube.py` — referenced, not line-by-line here)

- Fetches transcript / metadata → **`RawContent`** (`youtube_video`) → analyze → vault.  
- **`note_pipeline_folder`**: **`youtube/`** when `source_type` / category matches.

---

### 3.8 Analysis (`nemoclaw/analysis.py`)

1. **`score_quality`** on truncated content (first **4000** chars of `raw.text` for scoring prompt).  
2. Reel/DM native types: quality floor **0.6**.  
3. Prompt selection:  
   - `youtube_video` → **`VIDEO_ANALYSIS_PROMPT`**  
   - `instagram_reel`, `instagram_dm`, `instagram_dm_native`, `guide_link` → **`REELS_ANALYSIS_PROMPT`**  
   - **`github_repo`** → **`ANALYSIS_PROMPT`** with **120k** content slice  
   - default → **`ANALYSIS_PROMPT`** with **8k** slice  
4. **`structured_analyze`** → **`KnowledgeNote`** fields.  
5. Dedup via **`VaultManager`** / **`DedupEngine`**.

---

### 3.9 Vault write path (`nemoclaw/vault.py`)

1. **`save_note`**: optional replace if same `source_url` and older note looks placeholder/incomplete.  
2. **`DedupEngine.is_duplicate`** (URL, title, fuzzy).  
3. Path: **`{vault}/{note_pipeline_folder(...)}/{sanitize_filename(title)}.md`**.  
4. Optional **`crosslink_vault`** (wikilinks across all notes in channel folders).

---

### 3.10 Supporting systems

| Module | Role |
|--------|------|
| `nemoclaw/llm.py` | `InferenceRouter`, provider registry, `create_browser_llm` |
| `nemoclaw/dedup.py` | `knowledge_index.json` at vault root |
| `nemoclaw/crosslink.py` | Scans non-`_` / non-`.` top-level folders for `*.md`, injects `[[wikilinks]]` |
| `nemoclaw/models.py` | `RawContent`, `KnowledgeNote`, `DiscoveredPost`, `SessionReport` |
| `nemoclaw/agents/prompts.py` | LLM templates |
| `tests/` | `test_reels_pattern_detection`, `test_instagram_native_*`, `test_prioritize_native_links`, … |

---

## 4. Operational follow-ups (from implementation)

1. **`repo_study.code_review_graph: true`** only after `pip install code-review-graph` and CLI on PATH.  
2. **`repo_study.codeql_enabled: true`** only with CodeQL CLI + packs; set **`codeql_query_suite`** to a real `.qls` for analyze output.  
3. **Vault**: Re-run pipelines to repopulate notes; dedup index rebuilds on save.  
4. **Secrets**: `config.yaml` may contain credentials — do not commit; prefer env overrides where supported.


---

## 5. Microsoft Agent Lightning (April 2026)

- **Telemetry:** `config.yaml` → `agent_lightning.telemetry` drives `emit_reward` on extraction (`nemoclaw/agents/extraction.py`) and analysis (`nemoclaw/analysis.py`) when `agentlightning` is installed (`uv pip install agentlightning`).
- **Training dev loop:** `python -m nemoclaw.training.run_dev` — JSONL URL tasks, `Trainer.dev`, `DummyTracer`, `@llm_rollout` in `nemoclaw/training/signal_rollout.py`.
- **Not in `pyproject.toml`:** `uv lock` conflicts (`browser-use` / `psutil` vs `agentops`).

Full file list, env vars, task schema, and heuristic rewards: **[docs/agent-lightning.md](./docs/agent-lightning.md)**.

---

*Generated to reflect the repository state at the time this file was written. For design rationale on GitHub depth, see `plans.md`.*