# SigNal — AI Knowledge Acquisition Agent

## Problem & Background

Tech creators on Instagram gate useful content (GitHub repos, tools, workflows, setup guides) behind engagement funnels — "Comment 'AI' for the link", "DM me for the template". Users waste time navigating these funnels manually. The actual knowledge is scattered, buried under marketing, and never organized.

**SigNal** is an AI browser agent that automates the entire pipeline: discover → extract → analyze → distill → organize. It uses `browser-use` for browser automation and acts as a highly selective technical research assistant, saving clean Markdown notes to a local Obsidian vault.

The agent engine name is **NemoClaw** — the AI reasoning core that drives task planning, content analysis, and knowledge extraction.

---

## Architecture Overview

```mermaid
graph TB
    subgraph "SigNal CLI"
        CLI["signal_cli.py (CLI Entry)"]
        CONFIG["config.yaml"]
    end

    subgraph "NemoClaw Engine"
        ORCH["Orchestrator"]
        DISC["Discovery Agent"]
        EXT["Extraction Agent"]
        ANAL["Analysis Engine"]
    end

    subgraph "browser-use"
        BU["Browser Agent"]
        BROWSER["Chromium (Playwright)"]
    end

    subgraph "Knowledge Store"
        DEDUP["Dedup Engine"]
        VAULT["Obsidian Vault (.md)"]
        INDEX["knowledge_index.json"]
    end

    CLI --> ORCH
    CONFIG --> ORCH
    ORCH --> DISC
    ORCH --> EXT
    DISC --> BU
    EXT --> BU
    BU --> BROWSER
    EXT --> ANAL
    ANAL --> DEDUP
    DEDUP --> VAULT
    DEDUP --> INDEX
```

### Pipeline Flow

1. **Session Start** → User specifies targets (creator handles, topics, or URLs)
2. **Discovery** → browser-use agent browses Instagram profiles/posts, identifies gated content
3. **Engagement** → Agent performs required actions (commenting keywords) when configured
4. **Extraction** → Agent follows DMs/links/bios, retrieves actual resources
5. **Analysis** → LLM distills raw content into structured knowledge (NemoClaw engine)
6. **Dedup** → Checks against existing vault to avoid duplicate notes
7. **Export** → Writes clean Markdown notes to Obsidian vault with proper frontmatter and tags

---

## User Review Required

> [!IMPORTANT]
> **LLM Provider**: The plan uses **Google Gemini** (`gemini-2.5-flash`) via browser-use's built-in `ChatGoogle`. This requires a `GOOGLE_API_KEY`. Gemini Flash is fast and cost-effective for both browser automation and content analysis. Alternatively, we can use `ChatOpenAI` (GPT-5) or `ChatAnthropic` (Claude Sonnet 4). Which LLM provider do you prefer?

> [!WARNING]
> **Instagram Account Risk**: The engagement features (auto-commenting, DM reading) carry account ban risk. The implementation includes two modes:
> - **Safe Mode** (default): Read-only browsing, URL extraction from public content, no engagement actions
> - **Engage Mode**: Enables auto-commenting and DM retrieval (requires explicit opt-in per session)
>
> Which mode do you want enabled by default?

> [!IMPORTANT]
> **Obsidian Vault Path**: No existing Obsidian vault was detected on your system. The app will create a new vault at `~/Desktop/SigNal-Analysis/` unless you specify an existing path. Where should notes be saved?

> [!IMPORTANT]
> **Browser Profile**: browser-use can connect to your real Chrome profile (with saved Instagram login) or use an isolated session (requires manual login each time). Using `Browser.from_system_chrome()` lets the agent use your existing logged-in session. Which approach do you prefer?

---

## Proposed Changes

### Component 1: Project Setup & Configuration

---

#### [NEW] [pyproject.toml](./pyproject.toml)

Project configuration using `uv` (already installed on your system):

```toml
[project]
name = "signal-agent"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
    "browser-use>=0.12.6",
    "python-dotenv>=1.0.0",
    "pyyaml>=6.0",
    "rich>=13.0",
]
```

Key dependencies:
- `browser-use` — Browser automation framework (includes Playwright, LLM integrations)
- `python-dotenv` — Environment variable management for API keys
- `pyyaml` — Configuration file parsing
- `rich` — Beautiful CLI output with progress bars, tables, panels

---

#### [NEW] [.env.example](./.env.example)

Template for API keys:
```
GOOGLE_API_KEY=your-google-api-key
# OPENAI_API_KEY=your-openai-api-key
# ANTHROPIC_API_KEY=your-anthropic-api-key
```

---

#### [NEW] [config.example.yaml](./config.example.yaml)

Default configuration:
```yaml
llm:
  provider: google           # google | openai | anthropic
  model: gemini-2.5-flash    # Model name for browser-use
  analysis_model: gemini-2.5-flash  # Model for content analysis

browser:
  headless: false             # Show browser window during sessions
  use_real_profile: true      # Use existing Chrome profile with saved logins
  window_size:
    width: 1280
    height: 900

vault:
  path: ~/Desktop/SigNal-Analysis   # Obsidian vault output directory
  note_template: default      # Note template to use
  auto_tag: true              # Auto-generate tags from content

agent:
  mode: safe                  # safe | engage
  max_posts_per_session: 20   # Max posts to process per run
  rate_limit_seconds: 3       # Delay between actions (anti-detection)
  quality_threshold: 0.6      # Min quality score to save (0.0-1.0)

targets:                      # Default creator targets
  instagram: []
  urls: []
```

---

### Component 2: CLI Entry Point & Orchestrator

---

#### [NEW] [signal_cli.py](./signal_cli.py)

Main CLI entry point. Provides three commands:

```
python signal_cli.py discover --creators @techcreator1 @techcreator2
python signal_cli.py extract --url https://instagram.com/p/xyz
python signal_cli.py session --config config.yaml
```

- `discover` — Browse specific creators, identify valuable posts
- `extract` — Process a single URL and extract knowledge
- `session` — Run a full research session with configured targets

Uses `rich` for beautiful CLI output with live progress, panels, and formatted tables.

---

#### [NEW] [nemoclaw/__init__.py](./nemoclaw/__init__.py)

Package init. Exports core classes.

---

#### [NEW] [nemoclaw/orchestrator.py](./nemoclaw/orchestrator.py)

The **NemoClaw Orchestrator** — central coordinator for the entire pipeline.

```python
class NemoClawOrchestrator:
    """Core NemoClaw engine that orchestrates the knowledge acquisition pipeline."""

    async def run_session(self, targets: list[str], mode: str) -> SessionReport:
        """Execute a full research session."""
        # 1. Initialize browser-use agent
        # 2. For each target: discover → extract → analyze → dedup → export
        # 3. Generate session report

    async def extract_single(self, url: str) -> KnowledgeNote | None:
        """Extract knowledge from a single URL."""

    async def discover_creator(self, handle: str) -> list[DiscoveredPost]:
        """Browse a creator's profile and identify valuable posts."""
```

Responsibilities:
- Initializes `browser-use` `Browser` and `Agent` instances
- Manages the pipeline flow: discovery → extraction → analysis → dedup → export
- Handles rate limiting between actions
- Generates session summary reports
- Error recovery and retry logic

---

### Component 3: Browser Automation Agents

---

#### [NEW] [nemoclaw/agents/discovery.py](./nemoclaw/agents/discovery.py)

The **Discovery Agent** uses `browser-use` to browse Instagram and identify valuable posts.

```python
class DiscoveryAgent:
    """Browser-use agent that discovers valuable tech content on Instagram."""

    async def browse_creator(self, handle: str) -> list[DiscoveredPost]:
        """Navigate to a creator's profile, scan recent posts,
        identify ones containing tools/repos/workflows."""

    async def scan_post(self, post_url: str) -> PostAnalysis:
        """Analyze a single post: caption, engagement pattern, gated content detection."""
```

The agent's task prompt instructs browser-use to:
1. Navigate to `instagram.com/{handle}`
2. Scroll through recent posts
3. For each post, extract: caption text, engagement signals, link indicators
4. Identify "gated" patterns (e.g., "Comment X for Y", "DM me for", "Link in bio")
5. Return structured results via `extract_structured_data`

Uses custom `Tools` with `@tools.action` decorators for:
- `save_discovered_post` — Record a discovered post with metadata
- `detect_engagement_pattern` — Classify the type of engagement funnel

---

#### [NEW] [nemoclaw/agents/extraction.py](./nemoclaw/agents/extraction.py)

The **Extraction Agent** follows links and retrieves the actual content behind gated posts.

```python
class ExtractionAgent:
    """Browser-use agent that extracts actual content from links, DMs, and landing pages."""

    async def extract_from_url(self, url: str) -> RawContent:
        """Navigate to a URL and extract all useful content."""

    async def extract_from_bio_link(self, handle: str) -> list[RawContent]:
        """Navigate to a creator's bio link (Linktree, etc) and extract resources."""

    async def extract_from_dm(self, handle: str, keyword: str) -> RawContent | None:
        """(Engage mode only) Comment keyword, wait for DM, extract content."""
```

Custom tools:
- `save_extracted_content` — Save raw extracted text/links
- `follow_redirect` — Follow shortened URLs to final destinations
- `extract_github_info` — Special handler for GitHub repo pages (extracts README, stars, language, etc.)

---

#### [NEW] [nemoclaw/agents/prompts.py](./nemoclaw/agents/prompts.py)

All agent system prompts and task templates, centralized for maintainability.

Contains:
- `DISCOVERY_SYSTEM_PROMPT` — Instructions for the browser-use Discovery Agent
- `EXTRACTION_SYSTEM_PROMPT` — Instructions for the browser-use Extraction Agent
- `ANALYSIS_SYSTEM_PROMPT` — Instructions for the NemoClaw content analysis LLM
- `QUALITY_SCORING_PROMPT` — Prompt for scoring content quality (0.0-1.0)
- Task template formatters that inject dynamic variables (handle, URL, etc.)

Key principles embedded in prompts:
- "You are a highly selective technical research assistant"
- "Prioritize: high-signal content, novelty, practical usefulness, technical relevance"
- "Reject: marketing fluff, recycled tool lists, affiliate promotions, beginner content dressed as advanced"
- "Extract: tool names, GitHub URLs, what it does, what problem it solves, setup difficulty"

---

### Component 4: Knowledge Analysis & Processing

---

#### [NEW] [nemoclaw/analysis.py](./nemoclaw/analysis.py)

The **NemoClaw Analysis Engine** — uses the LLM to distill raw extracted content into structured knowledge.

```python
class AnalysisEngine:
    """LLM-powered content analysis: distills raw content into structured knowledge notes."""

    async def analyze(self, raw_content: RawContent) -> KnowledgeNote:
        """Analyze raw content and produce a structured knowledge note."""

    async def score_quality(self, content: str) -> float:
        """Score content quality from 0.0 to 1.0."""

    async def classify_category(self, content: str) -> str:
        """Classify content into a category (AI Tool, GitHub Repo, Workflow, etc)."""

    async def extract_entities(self, content: str) -> list[Entity]:
        """Extract named entities: tool names, repo URLs, platform names."""
```

This uses the LLM directly (not browser-use) via `langchain` / native API calls. It:
- Takes raw scraped text as input
- Strips marketing language, hype, and filler
- Extracts structured fields (title, category, what it is, features, etc.)
- Assigns a quality score
- Returns a `KnowledgeNote` dataclass

---

#### [NEW] [nemoclaw/models.py](./nemoclaw/models.py)

Pydantic models / dataclasses for all data structures:

```python
@dataclass
class DiscoveredPost:
    url: str
    creator: str
    caption: str
    engagement_pattern: str | None  # "comment_keyword", "dm_request", "bio_link", None
    keyword: str | None             # The keyword to comment, if applicable
    detected_topics: list[str]
    timestamp: str

@dataclass
class RawContent:
    source_url: str
    source_type: str          # "instagram_post", "github_repo", "landing_page", "dm"
    title: str | None
    text: str
    links: list[str]
    creator: str

@dataclass
class KnowledgeNote:
    title: str
    category: str             # "AI Tool", "GitHub Repo", "Workflow", "Platform", "Guide"
    what_it_is: str
    problem_it_solves: str
    why_it_matters: str
    key_features: list[str]
    ideal_user: str
    setup_difficulty: str     # "Easy", "Medium", "Advanced"
    limitations: list[str]
    source_url: str
    github_url: str | None
    related_tools: list[str]
    tags: list[str]
    quality_score: float
    discovered_from: str      # Creator handle or URL
    discovered_at: str        # ISO timestamp

@dataclass
class SessionReport:
    started_at: str
    ended_at: str
    targets_scanned: int
    posts_discovered: int
    notes_created: int
    notes_skipped_duplicate: int
    notes_skipped_quality: int
    notes: list[KnowledgeNote]
```

---

### Component 5: Knowledge Store & Obsidian Export

---

#### [NEW] [nemoclaw/vault.py](./nemoclaw/vault.py)

The **Vault Manager** — handles Obsidian vault operations.

```python
class VaultManager:
    """Manages the Obsidian vault: writes notes, checks duplicates, maintains index."""

    def __init__(self, vault_path: str):
        self.vault_path = Path(vault_path).expanduser()
        self.index = self._load_index()

    def save_note(self, note: KnowledgeNote) -> Path:
        """Write a KnowledgeNote as a Markdown file with YAML frontmatter."""

    def is_duplicate(self, note: KnowledgeNote) -> bool:
        """Check if a similar note already exists (by title, URL, or content similarity)."""

    def get_all_notes(self) -> list[dict]:
        """List all notes in the vault with metadata."""

    def _load_index(self) -> dict:
        """Load the knowledge index (URL→note mapping for fast dedup)."""
```

Vault structure created:
```
~/Desktop/SigNal-Analysis/
├── .obsidian/                    # Obsidian config (auto-created)
├── github/                       # GitHub and repo-driven notes
├── youtube/                      # YouTube-derived notes
├── notion/                       # Notion-derived notes
├── pdf/                          # PDF-derived notes
├── others/                       # All remaining notes
├── _sessions/                    # Session reports
│   └── 2026-04-07-session.md
└── knowledge_index.json          # URL→note dedup index
```

Each note is written as:
```markdown
---
title: "Tool Name"
category: "AI Tool"
quality_score: 0.85
source_url: "https://..."
github_url: "https://github.com/..."
discovered_from: "@creator_handle"
discovered_at: "2026-04-07T22:00:00"
tags: [ai, automation, workflow]
---

# Tool Name

## What It Is
...

## Problem It Solves
...

## Why It Matters
...

## Key Features
- Feature 1
- Feature 2

## Ideal User
...

## Setup Difficulty
Easy / Medium / Advanced

## Limitations
- Limitation 1

## Links
- Source: [link]
- GitHub: [link]

## Related Tools
- [[Related Tool 1]]
- [[Related Tool 2]]
```

---

#### [NEW] [nemoclaw/dedup.py](./nemoclaw/dedup.py)

Deduplication engine:
- **URL-based dedup**: Exact match on source URL and GitHub URL
- **Title-based dedup**: Normalized string matching (lowercase, strip punctuation)
- **Content similarity**: Simple Jaccard similarity on extracted entities/features
- Maintains `knowledge_index.json` for fast lookups across sessions

---

### Component 6: Utilities

---

#### [NEW] [nemoclaw/llm.py](./nemoclaw/llm.py)

LLM client wrapper. Provides a unified interface for content analysis (separate from browser-use's LLM usage):

```python
class NemoClawLLM:
    """NemoClaw's LLM interface for content analysis and reasoning."""

    def __init__(self, provider: str, model: str):
        # Initializes the appropriate ChatGoogle / ChatOpenAI / ChatAnthropic

    async def analyze(self, prompt: str) -> str:
        """Send an analysis prompt and return the response."""

    async def structured_analyze(self, prompt: str, schema: dict) -> dict:
        """Send a prompt and parse the response as structured JSON."""
```

---

#### [NEW] [nemoclaw/utils.py](./nemoclaw/utils.py)

Utility functions:
- `sanitize_filename(title)` — Clean title for use as filename
- `resolve_short_url(url)` — Follow redirects to get final URL
- `extract_domain(url)` — Get domain from URL
- `normalize_title(title)` — Lowercase, strip special chars for dedup
- `format_timestamp()` — ISO format timestamp
- `load_config(path)` — Load and validate config.yaml

---

## File Structure Summary

```
signal-agent/
├── signal_cli.py                  [NEW]  CLI entry point
├── config.example.yaml            [NEW]  Example configuration template
├── pyproject.toml                 [NEW]  Python project + dependencies
├── .env.example                   [NEW]  API key template
├── .env                           [NEW]  Actual API keys (gitignored)
├── .gitignore                     [NEW]  Standard Python gitignore
│
├── nemoclaw/                      [NEW]  NemoClaw engine package
│   ├── __init__.py                [NEW]  Package exports
│   ├── orchestrator.py            [NEW]  Pipeline orchestrator
│   ├── models.py                  [NEW]  Data models (dataclasses)
│   ├── analysis.py                [NEW]  LLM-powered content analysis
│   ├── dedup.py                   [NEW]  Deduplication engine
│   ├── vault.py                   [NEW]  Obsidian vault manager
│   ├── llm.py                     [NEW]  LLM client wrapper
│   ├── utils.py                   [NEW]  Utility functions
│   │
│   └── agents/                    [NEW]  browser-use agents
│       ├── __init__.py            [NEW]  Agent exports
│       ├── discovery.py           [NEW]  Instagram discovery agent
│       ├── extraction.py          [NEW]  Content extraction agent
│       └── prompts.py             [NEW]  All agent prompts/templates
│
└── ~/Desktop/SigNal-Analysis/     [NEW]  Obsidian vault (output)
    ├── .obsidian/
    ├── github/
    ├── _sessions/
    └── knowledge_index.json
```

**Total: 15 new files** (no modifications to existing code)

---

## Open Questions

> [!IMPORTANT]
> 1. **LLM Provider**: Which API key do you have available? `GOOGLE_API_KEY` (Gemini), `OPENAI_API_KEY`, or `ANTHROPIC_API_KEY`? This determines which `Chat*` class browser-use uses.

> [!IMPORTANT]
> 2. **Obsidian Vault Location**: Where should the vault be created? Default is `~/Desktop/SigNal-Analysis/`. If you have an existing Obsidian vault, provide the path and notes will be added under the current pipeline folders.

> [!IMPORTANT]
> 3. **Chrome Profile**: Should the agent use your real Chrome profile (instant Instagram access if already logged in) or an isolated browser (requires manual login on first run)?

---

## Verification Plan

### Automated Tests
1. **Smoke test**: `python signal_cli.py extract --url https://github.com/browser-use/browser-use` → Should create a knowledge note about browser-use
2. **Vault test**: Verify note is written to vault with correct frontmatter, all fields populated
3. **Dedup test**: Run the same URL twice → Second run should skip as duplicate
4. **Config test**: Load config.yaml, verify all fields parsed correctly

### Manual Verification
1. Run `python signal_cli.py discover --creators @some_tech_creator` → Watch browser navigate Instagram, identify posts
2. Run `python signal_cli.py session` → Full pipeline with configured targets
3. Open Obsidian → Verify vault structure, note formatting, tags, and wikilinks work correctly
4. Run two sessions back-to-back → Verify dedup prevents duplicate notes

### Browser Recording
- First run will record a demo of the discovery + extraction flow via the built-in browser window
