# Daily Bots — Automated AI & Market Daily Briefings

[![CI](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml/badge.svg)](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg)](https://www.python.org/)

🌐 **English** | [简体中文](./README.zh-CN.md)

`daily-bots` is a **Chinese-language AI & cross-market daily briefing engine** (with English engineering documentation) structured as a modular monorepo of **5 independent bots** orchestrated into **3 chronological daily pipelines** across **AI News, X Hotspots & AI Builders, GitHub & Hacker News, US Equities & Crypto, and China A-Shares**. Built with zero LLM vendor lock-in, Python scripts (`*_report.py`) handle deterministic fetching, deduplication, and delivery while editorial rules live in pure Markdown (`prompt*.md`), output either to the **`dbot` Terminal CLI** or automated **Feishu Card 2.0 + Notion** pipelines (all generated briefings, CLI diagnostics, and Notion schema properties are in Chinese).

> **Jump to**: [System Architecture](#system-architecture) · [Pipelines](#pipelines) · [Repository Layout](#repository-layout) · [Quickstart & Showcase](#quickstart) · [Engineering Docs](#engineering--reference-docs)

---

## System Architecture

All scheduled pipelines run sequentially in **`BOT_TZ`** (default **`Asia/Shanghai` / `UTC+8`**, safe on UTC Linux servers) with zero schedule overlap and atomic cross-bot deduplication:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/assets/architecture-en-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="./docs/assets/architecture-en-light.svg">
  <img alt="Daily Bots Horizontal System Architecture" src="./docs/assets/architecture-en-light.svg" width="100%">
</picture>

- **Single-bot mode (`fetch → draft → send`)**: `fetch` pulls primary sources into `logs/last_context.txt`; your AI agent (or `python3 run.py <bot> draft`) reads `prompt*.md` + context to write `logs/report_draft.txt`; `send` checks freshness, delivers paginated Feishu Card 2.0 messages, upserts to Notion, and updates the shared ledger.
- **Chained & headless mode (`prefetch → render` / `run.py auto`)**: `python3 run.py prefetch <ai-daily|morning-catchup>` overlaps downstream network scraping with Stage 1 drafting, `--async-notion` offloads Notion writes after Feishu delivery, `python3 run.py render <bot>` assembles fresh downstream context locally in `<50ms`, and `python3 run.py auto <bot|ai-daily|morning-catchup>` runs the full pipeline headlessly for standard `crontab` deployments.

---

## Pipelines

| Schedule (`UTC+8`) | Channel | CLI | Focus | Source |
| :--- | :--- | :--- | :--- | :--- |
| **`09:00` Stage 1** | [🤖 **AI Industry News**](./AI%20Daily%20News%20Bot/README.md) | `dbot ai` | Global foundation models, compute, funding, policy & robotics (TLDR + 6 RSS) | [`AI Daily News Bot/`](./AI%20Daily%20News%20Bot/) |
| **`09:00` Stage 2** | [🔥 **X Hotspots & AI Builder**](./ai-builder-bot/README.md) | `dbot x` | Curated public X List debates, top replies & long-form posts (`twitterapi.io`) | [`ai-builder-bot/`](./ai-builder-bot/) |
| **`09:00` Stage 3** | [🐙 **GitHub & HN**](./github-hn-bot/README.md) | `dbot gh-hn` | GitHub Daily/Weekly new trending repos & Hacker News Top 8 discussions | [`github-hn-bot/`](./github-hn-bot/) |
| **`09:05` Stage 1** *(Tue–Sat)* | [🗽 **US Stock & Crypto Close**](./us%20stock%20bot/README.md) | `dbot us` / `dbot us-news` | Quant US market dashboard, 24h crypto, optional AI watchlist & 4–5★ headlines | [`us stock bot/`](./us%20stock%20bot/) |
| **`09:05` Stage 2** *(Mon–Fri)* | [🇨🇳 **China A-Share Premarket**](./a-share-bot/README.md) | `dbot cn -pre` | Pre-09:30 synthesis of prior A-share close, policy telegraphs & overnight US/A50 | [`a-share-bot/`](./a-share-bot/) |
| **`16:15` Standalone** *(Mon–Fri)* | [🇨🇳 **China A-Share Close**](./a-share-bot/README.md) | `dbot cn -close` | 10 indices, 255d quant, exchange breadth, 16 institutional themes & state memory | [`a-share-bot/`](./a-share-bot/) |

---

## Repository Layout

```text
daily-bots/
├── run.py                  # Unified cross-platform CLI & `dbot` entrypoint (demo/views/doctor/fetch/prefetch/render/draft/auto/send)
├── .env.example            # Environment variable template (Feishu, X List, Notion, Exa, Proxy)
├── AI Daily News Bot/      # 09:00 Stage 1: Global AI Industry News
├── ai-builder-bot/         # 09:00 Stage 2: X Hotspots & AI Builder (Public X List)
├── github-hn-bot/          # 09:00 Stage 3: GitHub Trending + Hacker News Top 8
├── us stock bot/           # 09:05 Stage 1: US Close + 24h Crypto (`us_catalog` / `us_sources` / `us_context` / `market_events`)
├── a-share-bot/            # 09:05 Stage 2 & 16:15: A-Share Premarket & Close (`cn_catalog` / `cn_sources` / `market_context_cn`)
├── shared/                 # Modular runtime (_bot_core, _notion, quant_utils, samples, SKILL.md, 271 Python + 5 JS tests)
└── docs/                   # Setup guide (SETUP.md), architecture SVGs, showcase captures & chart widgets
```

---

## Quickstart

Pick the workflow that fits your setup:

| Setup | Best For | Output Channel | Extra API / LLM Needs | Setup Time |
| :--- | :--- | :--- | :--- | :--- |
| **Option 1 · Terminal CLI (`dbot`)** | Reading Chinese briefings directly in your terminal with zero Feishu / Notion setup | Terminal (ANSI + OSC 8 links / `--plain` / `--json`) | `0` keys for `dbot demo` & local archives; `BOT_AGENT_CMD` or `BOT_LLM_API_KEY` for `--fresh` drafts | ~30s |
| **Option 2 · Scheduled Automation (Agent or Cron)** | Automated daily delivery to Feishu groups & a Notion archive database | Feishu Card 2.0 + Notion 6-property database | Feishu webhook (`+` optional Notion / `twitterapi.io` / `EXA_API_KEY`) driven by `SKILL.md` Agent or `run.py auto` cron | ~5 min |

### Option 1 — Terminal CLI (`dbot`, No Feishu / Notion Required)

1. **Install once** (permanently registers `dbot` across terminal sessions; remove permanently with `python3 -m pip uninstall -y daily-bots`):
   ```bash
   git clone https://github.com/shirleyisdoingrightthings/daily-bots.git
   cd daily-bots
   python3 -m pip install -e .
   dbot demo          # Zero-config preview of ANSI + OSC 8 Chinese terminal briefings
   dbot doctor        # Check Python, BOT_TZ, holiday coverage & tiered config
   ```
   > `pip install -e .` is intentionally editable/source-tree-only because bots resolve sibling directories relative to the repository root (non-editable wheel installs are unsupported). Don't want to install? Run `python3 run.py <cmd>` inside the repo, or see [`docs/SETUP.md#terminal-cli-setup`](./docs/SETUP.md#terminal-cli-setup) for zero-install permanent aliases and multi-Python / PEP 668 setup.

2. **Commands**:

| Command | Channel / Default Sections | Notes |
| :--- | :--- | :--- |
| `dbot us` | US Stock & Crypto Close (core KPIs + market thesis + top 3 gainers/losers) | Pass `--full` for status ruler, movers & watchlist |
| `dbot us-news` | US Market Headlines (30-sec brief + 4–5★ news) | Standalone news briefing |
| `dbot cn` / `cn-pre` / `cn-close` | China A-Share Premarket / Close (`cn` auto-picks by time; `-pre` / `-close` overrides) | Shows all sections except status ruler (`--full` to expand) |
| `dbot ai` | AI Industry Daily (30-sec brief + tiered news) | Global AI models, compute & robotics |
| `dbot x` | X Hotspots & AI Builder (30-sec brief + 5–7 threads + quick radar) | Needs `TWITTERAPI_IO_KEY` + `X_LIST_ID` |
| `dbot gh` / `dbot hn` / `dbot gh-hn` | GitHub New Rising (`--all` adds repeat stars) / HN Top 8 / Combined | Separate views or combined edition |
| `dbot ai-daily` / `dbot market` / `dbot today` | AI 3-in-1 (`ai` + `x` + `gh-hn`) / Market Chain / All 5 Channels | Composite batch terminal views |
| `dbot demo [channel]` | Zero-config offline preview of built-in Chinese sample briefings (default `ai`) | Try `dbot demo us --full`, `dbot demo cn-close`, `dbot demo today` |
| `dbot status` / `dbot doctor` | 5-Bot daily run & archive table / tiered config check (`--online`) | Checks `BOT_TZ`, holiday coverage & prints built-in cheat sheet; never prints secrets |

3. **Two Running Modes** *(replace `<cmd>` with `us`, `cn`, `ai`, `x`, `gh-hn`, `ai-daily`, etc.)*:
   - **`dbot <cmd>` (Default — Instant Local Briefing)**: zero network, zero LLM; reads today's newest local briefing in milliseconds (compares today's Option 2 archive vs. any newer `--fresh` draft by file `mtime`, and falls back to the latest historical archive if none exists today).
   - **`dbot <cmd> --fresh` (On-Demand Fetch + Live Chinese Briefing)**: skips old archives, scrapes fresh data, and writes a complete Chinese briefing directly in your terminal (overwrites the local draft only — does not push to Feishu, archive to Notion, or write cross-bot/cross-day state; automatically skips US/A-share market holidays with zero network or token spend). Configure **either** backend in `.env`:
     - **Reuse a local CLI subscription (no extra API fee)**: set `BOT_AGENT_CMD` — e.g. `"claude -p --output-format json"`, `"codex exec"`, `'gemini -p "Follow the instructions from stdin" --output-format json'`, or `"agy --disable-slash-commands --output-format json -p {prompt}"` (optional `BOT_AGENT_CMD_COMPOSITE` routes `ai-daily` / `market` / `today` to a stronger orchestrator while single channels stay fast; `--output-format json` surfaces exact tokens);
     - **Direct LLM REST (no CLI required)**: set `BOT_LLM_API_KEY` (+ optional `BOT_LLM_MODEL` / `BOT_LLM_MODEL_COMPOSITE` / `BOT_LLM_BASE_URL` / `BOT_LLM_PROVIDER`; reports exact API token usage).
   - *Optional modifiers*: `--full` (expand status ruler & watchlist), `--date YYYY-MM-DD`, `--plain` (plain text with visible URLs), `--json`.

<details>
<summary><strong>📸 Terminal CLI Showcase (Click to Expand · Zero Feishu / Notion · doctor + All 6 Channels)</strong></summary>

> **`--fresh` 3-step copy-paste run** (renders live Chinese briefings on demand with stage timings & token usage):
> ```bash
> # 1. Set either BOT_AGENT_CMD (e.g. "agy --disable-slash-commands --output-format json -p {prompt}") or BOT_LLM_API_KEY in .env
> dbot doctor        # 2. Confirm [2] Drafting layer shows [OK]
> dbot ai --fresh    # 3. Fetch live AI news in your terminal
> ```
> All cyan titles and inline links emit standard OSC 8 clickable hyperlinks (`⌘+Click` / `Ctrl+Click` in modern terminals such as iTerm2, Warp, Ghostty, VS Code, or Windows Terminal; pass `--plain` for visible plain URLs).

#### 🩺 Environment Check & Built-In Command Cheat Sheet (`dbot doctor`)

<p align="center">
  <img src="./docs/assets/screenshots/terminal-doctor-preview.webp" alt="Terminal CLI dbot doctor Environment Check & Cheat Sheet" width="88%">
  <br/>
  <a href="./docs/assets/screenshots/terminal-doctor-full.webp">View full capture (<code>dbot doctor</code>)</a>
</p>

#### All 6 Channels (Chronological Pipeline Order)

| 🤖 AI Industry News (`dbot ai --fresh`) | 🔥 X Hotspots & AI Builder (`dbot x --fresh`) |
| :---: | :---: |
| <img src="./docs/assets/screenshots/terminal-ai-news-preview.webp" alt="Terminal CLI dbot ai --fresh Preview" width="100%"> | <img src="./docs/assets/screenshots/terminal-ai-builder-preview.webp" alt="Terminal CLI dbot x --fresh Preview" width="100%"> |
| [View full capture](./docs/assets/screenshots/terminal-ai-news-full.webp) | [View full capture](./docs/assets/screenshots/terminal-ai-builder-full.webp) |

| 🐙 GitHub & HN (`dbot gh-hn --fresh`) | 🗽 US Stock & Crypto (`dbot us` & `--full`) |
| :---: | :---: |
| <img src="./docs/assets/screenshots/terminal-github-hn-preview.webp" alt="Terminal CLI dbot gh-hn --fresh Preview" width="100%"> | <img src="./docs/assets/screenshots/terminal-us-stock-preview.webp" alt="Terminal CLI dbot us Preview" width="100%"> |
| [View full capture](./docs/assets/screenshots/terminal-github-hn-full.webp) | [View full capture (`dbot us` + `--full`)](./docs/assets/screenshots/terminal-us-stock-full.webp) |

| 📋 US Market Headlines (`dbot us-news --fresh`) | 🇨🇳 China A-Share Close (`dbot cn -close --fresh` & `--full`) |
| :---: | :---: |
| <img src="./docs/assets/screenshots/terminal-us-news-preview.webp" alt="Terminal CLI dbot us-news --fresh Preview" width="100%"> | <img src="./docs/assets/screenshots/terminal-a-share-close-preview.webp" alt="Terminal CLI dbot cn -close --fresh Preview" width="100%"> |
| [View full capture](./docs/assets/screenshots/terminal-us-news-full.webp) | [View full capture (`--fresh` + `--full`)](./docs/assets/screenshots/terminal-a-share-close-full.webp) |

</details>

### Option 2 — Scheduled Automation (Feishu + Notion · Agent `SKILL.md` or Headless Cron)

Wire unattended `Asia/Shanghai` (`BOT_TZ`) pipelines into your team's Feishu groups and Notion knowledge base:

1. Prepare at least one Feishu custom bot webhook (`FEISHU_WEBHOOK` and/or `FEISHU_WEBHOOK_CN` for A-shares), plus optional Notion 6-property database / `TWITTERAPI_IO_KEY`.
2. Paste this prompt along with the repository URL into **Antigravity, Claude Code, Codex, Cursor, or Gemini CLI**:
   ```text
   Clone https://github.com/shirleyisdoingrightthings/daily-bots.git, read AGENTS.md, .env.example, and docs/SETUP.md, install requirements, run `python3 run.py doctor`, guide me through filling Feishu webhooks (plus optional Notion 6-property DB / twitterapi.io X List / proxy), verify with `python3 run.py doctor --online`, and wire the scheduled tasks in shared/scheduled-tasks/.
   ```
3. Verify connectivity with `python3 run.py doctor --online` and activate the `SKILL.md` schedules under `shared/scheduled-tasks/` — or run headlessly via standard `crontab` using `python3 run.py auto <ai-daily|morning-catchup|a-share close>` (see [`docs/SETUP.md#headless-cron-deployment`](./docs/SETUP.md#headless-cron-deployment)).

<details>
<summary><strong>📸 Feishu &amp; Notion Showcase (Click to Expand · All 5 Bots · Notion Archive vs. Feishu Card 2.0)</strong></summary>

> Each row compares Notion archiving on the left against Feishu Card 2.0 delivery on the right. Full-length captures are linked below each preview.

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

### Tiered API Requirements

| Layer | Zero-Key / Free Path | Optional Keys & Paid Sources |
| :--- | :--- | :--- |
| **Fetch Layer** | `ai-news`, `gh`/`hn`, `us-stock`, `a-share` (`4/5` bots use 100% free public feeds/APIs) | `TWITTERAPI_IO_KEY` + `X_LIST_ID` (only `ai-builder` / `dbot x`); optional `EXA_API_KEY` + `ENABLE_EXA_ENRICH=1` for US/A-share uncovered mover verification |
| **Drafting Layer** | Existing archives require `0` LLM keys; `BOT_AGENT_CMD` reuses local CLI subscriptions (`claude -p` / `codex exec` / `gemini -p "..."` / `agy -p {prompt}`) for `--fresh` | `BOT_LLM_API_KEY` (+ optional `BOT_LLM_MODEL` / `BOT_LLM_BASE_URL` / `BOT_LLM_PROVIDER`) via pure `requests` REST |
| **Delivery Layer** | `run.py <bot> send --local-only` skips Feishu & Notion cleanly | `FEISHU_WEBHOOK` / `FEISHU_WEBHOOK_CN` (+ optional HMAC secrets), `NOTION_ARCHIVE_API_KEY` + `NOTION_ARCHIVE_DATABASE_ID` |

> Full environment reference, Notion 6-property schema, custom LLM adapter, and operations commands: **[Setup & Operations Guide](./docs/SETUP.md)** · **[Scheduler `SKILL.md` Specs](./shared/scheduled-tasks/README.md)**

---

## Engineering & Reference Docs

- **Core Engineering Highlights & Shared Runtime** → [`shared/README.md#key-engineering-highlights`](./shared/README.md#key-engineering-highlights) *(concurrent prefetch, atomic cross-bot ledger locking, freshness & secret-redaction gates, Feishu Card 2.0 pagination/HMAC, idempotent Notion sync, Exa 3-state verification)*
- **Setup, Env Vars & Notion Schema** → [`docs/SETUP.md`](./docs/SETUP.md) · [`.env.example`](./.env.example) *(agent-guided checklist, Feishu webhooks, `twitterapi.io` + X List, 6-property Notion DB, custom LLM adapter)*
- **Testing & Daily Operations** → [`docs/SETUP.md#testing-and-operations`](./docs/SETUP.md#testing-and-operations) *(271 offline Python unit tests + 5 Node dashboard tests, `compileall`, `check_repo_hygiene.py`, `demo`, `doctor`, `prefetch`/`render`, `draft`/`auto`, `reconcile`, `chain-health`)*
- **Agent Scheduling (`SKILL.md`) & Interactive Dashboards** → [`shared/scheduled-tasks/README.md`](./shared/scheduled-tasks/README.md) · [`docs/tv-dashboard.html`](./docs/tv-dashboard.html) · [`docs/cn-dashboard.html`](./docs/cn-dashboard.html)
- **Cross-Agent Engineering Rules** → [`AGENTS.md`](./AGENTS.md)

---

## Contributing, Security & License

- **Contributing**: See [`CONTRIBUTING.md`](./CONTRIBUTING.md) for architecture rules and PR verification steps.
- **Security**: See [`SECURITY.md`](./SECURITY.md) for private vulnerability reporting boundaries.
- **License**: Released under the [`MIT License`](./LICENSE).
