# SigNal — User Guide

> **Turn scattered social-media tech content into a permanent, organized, searchable Obsidian vault.**

SigNal is an AI agent that browses Instagram (and other URLs), finds hidden technical knowledge buried behind engagement funnels ("comment AI for the guide!"), extracts the real substance, and saves clean, structured notes to your local Obsidian vault — automatically.

---

## Table of Contents

1. [Prerequisites](#1-prerequisites)
2. [Installation](#2-installation)
3. [Configuration](#3-configuration)
4. [Your First Run](#4-your-first-run)
5. [Commands Reference](#5-commands-reference)
6. [Pipeline: What Happens Under the Hood](#6-pipeline-what-happens-under-the-hood)
7. [Working with Your Vault](#7-working-with-your-vault)
8. [Switching LLM Providers](#8-switching-llm-providers)
9. [Tips & Best Practices](#9-tips--best-practices)

---

## 1. Prerequisites

| Requirement | Details |
|-------------|---------|
| **Python** | 3.11 or newer |
| **uv** | Python package manager ([install](https://docs.astral.sh/uv/getting-started/installation/)) |
| **Chrome** | Google Chrome installed (for browser automation) |
| **NVIDIA API Key** | Free — get one at [build.nvidia.com](https://build.nvidia.com) |
| **Obsidian** | Optional but recommended — to view and search the vault |

> **Why NVIDIA?** One API key powers *everything* — the browser agent's brain and the content analysis engine. Free tier gives 1000 requests/day, which is roughly 50-100 pages of content extraction per session.

---

## 2. Installation

### Step 1: Clone and enter the project

```bash
cd "/path/to/project"
```

### Step 2: Create the virtual environment and install dependencies

```bash
uv sync
```

This installs:
- `browser-use` — browser automation framework
- `langchain-nvidia-ai-endpoints` — NVIDIA LLM integration
- `langchain-openai` — OpenAI-compatible provider support
- `rich` — pretty terminal output
- `pyyaml`, `python-dotenv` — config and env management

### Step 3: Set your API key

```bash
cp .env.example .env
cp config.example.yaml config.yaml
```

Open `.env` and paste your NVIDIA API key, then open `config.yaml` and adjust any local paths or optional automation settings:

```env
NVIDIA_API_KEY=nvapi-your-actual-key-here
```

### Step 4: Verify everything is working

```bash
python signal_cli.py providers
```

You should see NVIDIA listed as `● Active` with a green dot:

```
┏━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━┓
┃ Provider   ┃  Status   ┃ API Key Env    ┃ Models         ┃
┡━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━┩
│ nvidia     │ ● Active  │ NVIDIA_API_KEY │ nvidia/nemotr… │
│ ...        │           │                │                │
└────────────┴───────────┴────────────────┴────────────────┘
```

---

## 3. Configuration

All settings live in `config.yaml`. The defaults work out of the box, but here's what you can tweak:

```yaml
inference:
  provider: nvidia                                    # Which LLM to use
  model: nvidia/nemotron-3-super-120b-a12b            # Browser agent brain
  analysis_model: nvidia/nemotron-3-super-120b-a12b   # Content analysis brain

browser:
  headless: false           # true = runs invisibly, false = you watch it work
  use_real_profile: true    # true = uses your Chrome login sessions (Instagram, GitHub)

vault:
  path: ~/Desktop/SigNal-Analysis   # Where notes get saved

agent:
  mode: safe                # safe = read-only browsing (no commenting/DMing)
  quality_threshold: 0.6    # 0.0–1.0 — higher = more selective
  rate_limit_seconds: 3     # Delay between actions (be nice to servers)
```

### Key setting: `quality_threshold`

| Value | Behavior |
|-------|----------|
| `0.3` | Saves almost everything — lots of notes, some noise |
| `0.6` | **Default** — balanced, only saves genuinely useful content |
| `0.8` | Very selective — only saves deeply technical, highly actionable content |

---

## 4. Your First Run

### Option A: Extract from a single URL

The simplest way to test. Give it any URL — GitHub repo, blog post, landing page:

```bash
python signal_cli.py extract --url https://github.com/browser-use/browser-use
```

**What happens:**
1. Chrome opens and navigates to the URL
2. The browser agent reads the page content (README, features, code structure)
3. The NemoClaw analysis engine scores the content for quality
4. If it passes the threshold, a clean Markdown note is saved to your vault
5. Chrome closes

**Output you'll see:**
```
╭─ NemoClaw Extract ─────────────────────────────────╮
│ URL: https://github.com/browser-use/browser-use    │
│ Provider: nvidia / nvidia/nemotron-3-super-120b     │
╰────────────────────────────────────────────────────╯
Extracting content...
Analyzing content...
✓ Note saved: ~/Desktop/SigNal-Analysis/github/Browser Use - AI Agent Framework.md

╭─ Extracted Note ──────────────────╮
│ Browser Use - AI Agent Framework  │
│ Category: GitHub Repo             │
│ Quality: 0.82                     │
│ Tags: browser-automation, ai, ...  │
╰───────────────────────────────────╯
```

### Option B: Discover content from Instagram creators

Browse an Instagram creator's profile and automatically find valuable tech posts:

```bash
python signal_cli.py discover --creators @techcreator1 @anothercreator
```

**What happens:**
1. Chrome opens Instagram (using your logged-in Chrome profile)
2. The browser agent scrolls through each creator's posts
3. It identifies posts with tech content or engagement funnels ("comment AI for the link!")
4. For each valuable post, it follows links and extracts the real content
5. Each piece of content is analyzed, scored, and saved (if quality passes)
6. A session report is saved to `~/Desktop/SigNal-Analysis/_sessions/`

> **Important:** Make sure you're logged into Instagram in Chrome first. SigNal uses your existing Chrome profile — it doesn't store or need your Instagram credentials.

### Option C: Run a full research session

Combine creators and URLs in one session:

```bash
python signal_cli.py session --creators @creator1 @creator2 --urls https://github.com/some/repo https://some-tool.dev
```

Or define your targets in `config.yaml` and just run:

```yaml
# config.yaml
targets:
  instagram:
    - "@techcreator1"
    - "@aicreator2"
  urls:
    - "https://github.com/browser-use/browser-use"
    - "https://cursor.com"
```

```bash
python signal_cli.py session
```

---

## 5. Commands Reference

| Command | What It Does |
|---------|-------------|
| `python signal_cli.py extract --url <URL>` | Extract and analyze a single URL |
| `python signal_cli.py discover --creators @handle1 @handle2` | Browse Instagram profiles, discover and extract tech content |
| `python signal_cli.py session` | Run a full session using targets from `config.yaml` |
| `python signal_cli.py session --creators @x --urls https://y` | Session with additional targets |
| `python signal_cli.py providers` | Show all LLM providers and which is active |
| `python signal_cli.py stats` | Show vault statistics (note count, categories) |
| `python signal_cli.py --help` | Show all available commands |

All commands accept `--config path/to/config.yaml` to use a custom config file.

---

## 6. Pipeline: What Happens Under the Hood

When you run any command, SigNal executes this pipeline:

```
┌──────────────┐    ┌──────────────┐    ┌──────────────┐    ┌──────────┐    ┌──────────────┐
│  1. DISCOVER │───▶│  2. EXTRACT  │───▶│  3. ANALYZE  │───▶│ 4. DEDUP │───▶│  5. EXPORT   │
│              │    │              │    │              │    │          │    │              │
│ Browse IG    │    │ Follow links │    │ Score quality│    │ Check if │    │ Write .md    │
│ profiles,    │    │ read GitHub, │    │ distill into │    │ already  │    │ to Obsidian  │
│ find posts   │    │ landing      │    │ structured   │    │ in vault │    │ vault with   │
│ with signal  │    │ pages, bios  │    │ note         │    │          │    │ frontmatter  │
└──────────────┘    └──────────────┘    └──────────────┘    └──────────┘    └──────────────┘
      ▲                    ▲                   ▲
      │                    │                   │
  browser-use          browser-use        NVIDIA LLM
  (Chrome agent)       (Chrome agent)     (Nemotron 120B)
```

### Stage 1: Discovery (Instagram only)
The browser agent opens Chrome, navigates to the creator's profile, and scrolls through posts. It identifies posts with valuable tech content by detecting:
- Engagement patterns ("comment X and I'll DM you")
- Technical keywords (GitHub, API, workflow, setup)
- Links in captions

### Stage 2: Extraction
For each discovered post (or direct URL), the browser agent:
- Navigates to the URL
- Reads the full page content (README, article body, etc.)
- Follows nested links (e.g., Linktree → GitHub → README)
- Collects raw text, titles, and links

### Stage 3: Analysis
The **NemoClaw analysis engine** (powered by NVIDIA Nemotron 120B) processes the raw text:

1. **Quality scoring** — rates content on 4 criteria (each 0.25 weight):
   - **Novelty**: Is this genuinely new or useful?
   - **Depth**: Real technical detail vs surface-level?
   - **Actionability**: Can someone USE this?
   - **Signal-to-noise**: Substance vs marketing/filler?

2. **Content distillation** — if quality passes threshold, the LLM extracts:
   - Title, category, what it is, problem it solves
   - Key features, ideal user, setup difficulty
   - Limitations, related tools, tags

### Stage 4: Dedup
Before saving, the dedup engine checks three layers:
- **URL match** — exact source URL already in vault?
- **Title match** — normalized title already exists?
- **Token similarity** — Jaccard similarity >0.8 with existing notes?

### Stage 5: Export
A Markdown file is written to your configured vault path (default: `~/Desktop/SigNal-Analysis/`) with:
- YAML frontmatter (title, category, tags, quality score, source URL)
- Structured body sections (What It Is, Problem It Solves, Key Features, etc.)
- Obsidian wiki-links to related tools (`[[Tool Name]]`)

---

## 7. Working with Your Vault

### Vault Structure

After running SigNal, your vault looks like this:

```
~/Desktop/SigNal-Analysis/
├── .obsidian/                 ← Obsidian config
├── github/                    ← GitHub and repo-driven notes
├── youtube/                   ← YouTube-derived notes
├── notion/                    ← Notion-derived notes
├── pdf/                       ← PDF-derived notes
├── others/                    ← Everything else
├── _sessions/                 ← Session reports (auto-generated)
│   └── 2026-04-06-session.md
```

### Opening in Obsidian

1. Open Obsidian
2. Click "Open folder as vault"
3. Select `~/Desktop/SigNal-Analysis`
4. Your notes are indexed and searchable immediately

### Example Note Output

Here's what a saved note looks like:

```markdown
---
title: Browser Use
category: GitHub Repo
quality_score: 0.82
source_url: https://github.com/browser-use/browser-use
github_url: https://github.com/browser-use/browser-use
discovered_from: "@techcreator1"
discovered_at: 2026-04-06T23:15:00+00:00
tags:
  - browser-automation
  - ai-agent
  - web-scraping
setup_difficulty: Medium
---

# Browser Use

## What It Is
An open-source Python framework for controlling web browsers
with AI agents. Enables LLMs to interact with web pages...

## Problem It Solves
Eliminates the need to manually write browser automation
scripts for each website...

## Why It Matters
First truly production-ready framework that lets AI agents
browse the web naturally...

## Key Features
- Multi-tab browsing with visual understanding
- Works with any LangChain-compatible LLM
- XPath and CSS selector extraction
- Built-in retry and error handling

## Ideal User
Developers building AI agents that need web interaction...

## Setup Difficulty
Medium

## Limitations
- Requires Chrome/Chromium
- Rate limiting on some sites

## Links
- **Source**: [https://github.com/browser-use/browser-use](...)
- **GitHub**: [https://github.com/browser-use/browser-use](...)

## Related Tools
- [[Playwright]]
- [[Selenium]]
```

---

## 8. Switching LLM Providers

SigNal supports 6 LLM providers (inspired by NVIDIA NemoClaw's inference routing). To switch, update two things:

### In `.env`:
```env
# Comment out NVIDIA, uncomment your preferred provider:
# NVIDIA_API_KEY=nvapi-...
GEMINI_API_KEY=your-gemini-key
```

### In `config.yaml`:
```yaml
inference:
  provider: google
  model: gemini-2.5-flash
  analysis_model: gemini-2.5-flash
```

### Available Providers

| Provider | Key Variable | Best For |
|----------|-------------|----------|
| `nvidia` | `NVIDIA_API_KEY` | **Recommended** — single key for everything, free tier |
| `google` | `GEMINI_API_KEY` | Cheapest per token, fastest, 1M context window |
| `openai` | `OPENAI_API_KEY` | Broadest compatibility |
| `anthropic` | `ANTHROPIC_API_KEY` | Best reasoning and analysis quality |
| `ollama` | _(none needed)_ | Fully offline, run `ollama serve` first |
| `compatible` | `COMPATIBLE_API_KEY` | Any OpenAI-compatible endpoint (OpenRouter, etc.) |

Run `python signal_cli.py providers` anytime to check which provider is active.

---

## 9. Tips & Best Practices

### 🔐 Login to Chrome first
SigNal uses your real Chrome profile. **Before running**, make sure you're logged into:
- Instagram (for `discover` mode)
- GitHub (for private repos, if needed)

### 🎯 Start with `extract`, then scale to `discover`
Test with a single URL first to confirm everything works before running full Instagram sessions.

### ⚡ Use `headless: false` during development
Watch the browser work to understand what it's doing. Switch to `headless: true` once you trust the pipeline.

### 📊 Tune `quality_threshold` over time
Check your first few sessions. If too many junk notes → raise to 0.7+. If too few notes → lower to 0.4.

### 🕐 Respect rate limits
The default `rate_limit_seconds: 3` adds a 3-second pause between browser actions. This keeps you safe from being rate-limited or flagged by Instagram.

### 📁 Add the vault to your daily Obsidian
Point your daily Obsidian vault's search to include `~/Desktop/SigNal-Analysis` or symlink folders into your existing vault.

### 🔄 Run sessions regularly
Set up a weekly research session with your favorite creators:
```yaml
targets:
  instagram:
    - "@techcreator1"
    - "@aicreator2"
    - "@devtools_guy"
```
Then just run `python signal_cli.py session` weekly. Dedup ensures no duplicate notes.
