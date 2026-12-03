# Daily Bots — Automated AI & Market Daily Briefings

[![CI](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml/badge.svg)](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg)](https://www.python.org/)

🌐 **English** | [简体中文](./README.zh-CN.md)

`daily-bots` is a modular intelligence monorepo of **5 independent bots** orchestrated into **3 chronological daily pipelines**, automating source fetching, cross-bot deduplication, verification, and Chinese briefing generation across **AI Industry News, X Hotspots & AI Builders, GitHub & Hacker News, US Equities & Crypto, and China A-Shares** for **Feishu (Lark) Card 2.0** and **Notion**. Built with **zero LLM vendor lock-in**, every Python script (`*_report.py`) handles only deterministic fetching, deduplication, HTML sanitization, delivery, and archiving with no hardcoded LLM SDK calls, while all editorial and analytical rules stay in pure Markdown (`prompt*.md` and `SKILL.md`) compatible with Gemini, Claude, GPT, Codex, or any AI agent.

---

## System Architecture

All scheduled pipelines run sequentially in **`UTC+8` (Asia/Shanghai)** with zero schedule overlap and atomic cross-bot deduplication:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/assets/architecture-en-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="./docs/assets/architecture-en-light.svg">
  <img alt="Daily Bots Horizontal System Architecture" src="./docs/assets/architecture-en-light.svg" width="100%">
</picture>

- **Single-bot mode (`fetch → draft → send`)**: `fetch` pulls primary sources into `logs/last_context.txt`; your AI agent reads `prompt*.md` + context to write `logs/report_draft.txt`; `send` checks freshness, delivers paginated **Feishu Card 2.0** messages, upserts to **Notion**, and updates the shared ledger.
- **Chained mode (`prefetch → render`)**: `python3 run.py prefetch <ai-daily|morning-catchup>` overlaps downstream network scraping with Stage 1 drafting, `--async-notion` offloads Notion writes after Feishu delivery, and `python3 run.py render <bot>` assembles fresh downstream context locally in `<50ms`.

---

## Quickstart

### Option A — Agent-Guided Setup (Recommended)

Paste this repository URL into **Antigravity, Claude Code, Codex, Cursor, or Gemini CLI** and ask it to configure `daily-bots` for you. The agent reads [`.env.example`](./.env.example), [`AGENTS.md`](./AGENTS.md), and [`docs/SETUP.md`](./docs/SETUP.md) to walk you through Feishu webhooks, optional 6-property Notion database setup, [twitterapi.io](https://twitterapi.io/) API key + public X List setup (for `ai-builder`), and scheduler wiring automatically.

### Option B — Manual CLI (Windows / macOS / Linux)

```bash
git clone https://github.com/shirleyisdoingrightthings/daily-bots.git
cd daily-bots
pip install -r requirements.txt
cp .env.example .env            # Add FEISHU_WEBHOOK (and FEISHU_WEBHOOK_CN for a-share-bot)

python3 run.py list             # Inspect all 5 bots and schedules
python3 run.py ai-news fetch    # Step 1: Deterministic fetch -> AI Daily News Bot/logs/last_context.txt
# Step 2: Let your AI agent/LLM draft `AI Daily News Bot/prompt.md` -> logs/report_draft.txt
python3 run.py ai-news send     # Step 3: Validate, deliver to Feishu, archive to Notion
```

> Full environment reference, Notion 6-property schema, custom Python LLM adapter, and operations commands: **[Setup & Operations Guide](./docs/SETUP.md)** · **[Scheduler `SKILL.md` Specs](./shared/scheduled-tasks/README.md)**

---

## Pipelines & Showcase

| Schedule (`UTC+8`) | Channel | Focus | Source |
| :--- | :--- | :--- | :--- |
| **`09:00` Stage 1** | [🤖 **AI Industry News**](./AI%20Daily%20News%20Bot/README.md) | Global foundation models, compute, funding, policy & robotics (TLDR + 6 RSS) | [`AI Daily News Bot/`](./AI%20Daily%20News%20Bot/) |
| **`09:00` Stage 2** | [🔥 **X Hotspots & AI Builder**](./ai-builder-bot/README.md) | Curated public X List debates, top replies & long-form posts (`twitterapi.io`) | [`ai-builder-bot/`](./ai-builder-bot/) |
| **`09:00` Stage 3** | [🐙 **GitHub & HN**](./github-hn-bot/README.md) | GitHub Daily/Weekly new trending repos & Hacker News Top 8 discussions | [`github-hn-bot/`](./github-hn-bot/) |
| **`09:05` Stage 1** *(Tue–Sat)* | [🗽 **US Stock & Crypto Close**](./us%20stock%20bot/README.md) | Quant US market dashboard, 24h crypto, optional AI watchlist & 4–5★ headlines | [`us stock bot/`](./us%20stock%20bot/) |
| **`09:05` Stage 2** *(Mon–Fri)* | [🇨🇳 **China A-Share Premarket**](./a-share-bot/README.md) | Pre-09:30 synthesis of prior A-share close, policy telegraphs & overnight US/A50 | [`a-share-bot/`](./a-share-bot/) |
| **`16:15` Standalone** *(Mon–Fri)* | [🇨🇳 **China A-Share Close**](./a-share-bot/README.md) | 10 indices, 255d quant, exchange breadth, 16 institutional themes & state memory | [`a-share-bot/`](./a-share-bot/) |

<details>
<summary><strong>📸 Output Showcase (Click to Expand · All 5 Bots · Notion Archive & Feishu Card 2.0)</strong></summary>

> High-resolution first-screen previews (tap any image on mobile to zoom); each row compares Notion archiving on the left against Feishu Card 2.0 delivery on the right. Full-length captures are linked below each preview.

#### 1. Morning AI Daily 3-in-1 (`09:00`)

| 🤖 AI Industry News · Notion Archive | 🤖 AI Industry News · Feishu Card 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/ai-news-notion-preview.webp" alt="AI Industry News Notion Archive Preview" width="100%"> | <img src="./docs/assets/screenshots/ai-news-feishu-preview.webp" alt="AI Industry News Feishu Card Preview" width="100%"> |
| [View full capture](./docs/assets/screenshots/ai-news-notion-full.webp) | [View full capture](./docs/assets/screenshots/ai-news-feishu-full.webp) |

| 🔥 X Hotspots & AI Builder · Notion Archive | 🔥 X Hotspots & AI Builder · Feishu Card 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/ai-builder-notion-preview.webp" alt="X Hotspots & AI Builder Notion Archive Preview" width="100%"> | <img src="./docs/assets/screenshots/ai-builder-feishu-preview.webp" alt="X Hotspots & AI Builder Feishu Card Preview" width="100%"> |
| [View full capture](./docs/assets/screenshots/ai-builder-notion-full.webp) | [View full capture](./docs/assets/screenshots/ai-builder-feishu-full.webp) |

| 🐙 GitHub & HN · Notion Archive | 🐙 GitHub & HN · Feishu Card 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/github-hn-notion-preview.webp" alt="GitHub & HN Notion Archive Preview" width="100%"> | <img src="./docs/assets/screenshots/github-hn-feishu-preview.webp" alt="GitHub & HN Feishu Card Preview" width="100%"> |
| [View full capture](./docs/assets/screenshots/github-hn-notion-full.webp) | [View full capture](./docs/assets/screenshots/github-hn-feishu-full.webp) |

#### 2. Financial Market Pipelines (`09:05` & `16:15`)

| 🗽 US Stock & Crypto Close (Interactive Chart & 29-Ticker AI Watchlist) · Notion | 🗽 US Stock & Crypto Close (29-Ticker AI Watchlist) · Feishu Card 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/us-stock-notion-preview.webp" alt="US Stock & Crypto Close Notion Archive Preview" width="100%"> | <img src="./docs/assets/screenshots/us-stock-feishu-preview.webp" alt="US Stock & Crypto Close Feishu Card Preview" width="100%"> |
| [View full capture](./docs/assets/screenshots/us-stock-notion-full.webp) | [View full capture](./docs/assets/screenshots/us-stock-feishu-full.webp) |

| 📋 US Market Headlines (4–5★) · Notion Archive | 📋 US Market Headlines (4–5★) · Feishu Card 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/us-news-notion-preview.webp" alt="US Market Headlines Notion Archive Preview" width="100%"> | <img src="./docs/assets/screenshots/us-news-feishu-preview.webp" alt="US Market Headlines Feishu Card Preview" width="100%"> |
| [View full capture](./docs/assets/screenshots/us-news-notion-full.webp) | [View full capture](./docs/assets/screenshots/us-news-feishu-full.webp) |

| 🌅 🇨🇳 China A-Share Premarket (`09:05`) · Notion Archive | 🌅 🇨🇳 China A-Share Premarket (`09:05`) · Feishu Card 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/a-share-premarket-notion-preview.webp" alt="China A-Share Premarket Notion Archive Preview" width="100%"> | <img src="./docs/assets/screenshots/a-share-premarket-feishu-preview.webp" alt="China A-Share Premarket Feishu Card Preview" width="100%"> |
| [View full capture](./docs/assets/screenshots/a-share-premarket-notion-full.webp) | [View full capture](./docs/assets/screenshots/a-share-premarket-feishu-full.webp) |

| 🇨🇳 China A-Share Close Review (`16:15`) · Notion Archive | 🇨🇳 China A-Share Close Review (`16:15`) · Feishu Card 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/a-share-close-notion-preview.webp" alt="China A-Share Close Notion Archive Preview" width="100%"> | <img src="./docs/assets/screenshots/a-share-close-feishu-preview.webp" alt="China A-Share Close Feishu Card Preview" width="100%"> |
| [View full capture](./docs/assets/screenshots/a-share-close-notion-full.webp) | [View full capture](./docs/assets/screenshots/a-share-close-feishu-full.webp) |

</details>

---

## Engineering & Reference Docs

- **Core Engineering Highlights & Shared Runtime** → [`shared/README.md#key-engineering-highlights`](./shared/README.md#key-engineering-highlights) *(concurrent prefetch, atomic cross-bot ledger locking, freshness & secret-redaction gates, Feishu Card 2.0 pagination/HMAC, idempotent Notion sync, Exa 3-state verification)*
- **Setup, Env Vars & Notion Schema** → [`docs/SETUP.md`](./docs/SETUP.md) · [`.env.example`](./.env.example) *(agent-guided checklist, Feishu webhooks, `twitterapi.io` + X List, 6-property Notion DB, custom LLM adapter)*
- **Testing & Daily Operations** → [`docs/SETUP.md#testing-and-operations`](./docs/SETUP.md#testing-and-operations) *(154 offline unit tests, `compileall`, `prefetch`/`render`, `reconcile`, `chain-health`)*
- **Agent Scheduling (`SKILL.md`) & Interactive Dashboards** → [`shared/scheduled-tasks/README.md`](./shared/scheduled-tasks/README.md) · [`docs/tv-dashboard.html`](./docs/tv-dashboard.html) · [`docs/cn-dashboard.html`](./docs/cn-dashboard.html)
- **Cross-Agent Engineering Rules** → [`AGENTS.md`](./AGENTS.md)

---

## Repository Layout

```text
daily-bots/
├── run.py                  # Unified cross-platform CLI (fetch/prefetch/render/send/health/reconcile)
├── .env.example            # Environment variable template (Feishu, X List, Notion, Exa, Proxy)
├── AI Daily News Bot/      # 09:00 Stage 1: Global AI Industry News
├── ai-builder-bot/         # 09:00 Stage 2: X Hotspots & AI Builder (Public X List)
├── github-hn-bot/          # 09:00 Stage 3: GitHub Trending + Hacker News Top 8
├── us stock bot/           # 09:05 Stage 1: US Equities Close + 24h Crypto + Watchlist
├── a-share-bot/            # 09:05 Stage 2 & 16:15: China A-Share Premarket & Close
├── shared/                 # Modular runtime (_bot_core, _notion, quant_utils, SKILL.md, 154 tests)
└── docs/                   # Setup guide (SETUP.md), architecture SVGs, showcase captures & chart widgets
```

---

## Contributing, Security & License

- **Contributing**: See [`CONTRIBUTING.md`](./CONTRIBUTING.md) for architecture rules and PR verification steps.
- **Security**: See [`SECURITY.md`](./SECURITY.md) for private vulnerability reporting boundaries.
- **License**: Released under the [`MIT License`](./LICENSE).
