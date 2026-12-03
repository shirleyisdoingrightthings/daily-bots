# Daily Bots — Automated AI & Market Daily Briefings

[![CI](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml/badge.svg)](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg)](https://www.python.org/)

🌐 [简体中文](./README.md) | **English**

`daily-bots` is a modular intelligence monorepo of **5 independent bots** orchestrated into **3 chronological daily pipelines**. It fetches, deduplicates, verifies, and publishes structured briefings across **AI Industry News, X Hotspots & AI Builders, GitHub & Hacker News, US Equities & Crypto, and China A-Shares** to **Feishu (Lark) Card 2.0** and **Notion**.

> **Zero LLM Vendor Lock-In**: Every Python script (`*_report.py`) handles only deterministic data fetching, cross-bot deduplication, HTML sanitization, Feishu delivery, and Notion archiving—with **zero hardcoded LLM SDK calls**. All editorial rules live in Markdown (`prompt*.md` and `shared/scheduled-tasks/*/SKILL.md`), allowing you to pair this repository with any AI agent or model (Gemini, Claude, GPT, Codex, etc.).

---

## System Architecture

All scheduled pipelines execute in strict chronological order (`UTC+8`, Asia/Shanghai) with zero overlapping schedules and cross-bot deduplication:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/assets/architecture-en-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="./docs/assets/architecture-en-light.svg">
  <img alt="Daily Bots Horizontal System Architecture" src="./docs/assets/architecture-en-light.svg" width="100%">
</picture>

### Execution Model (`fetch → draft → send` & `prefetch → render`)

- **Single-bot mode**:
  1. **`fetch` (Python)**: Concurrently pulls primary sources, runs cross-bot and multi-day deduplication, and writes a compact snapshot (`<42 KB`) to `logs/last_context.txt`.
  2. **`draft` (AI Agent)**: Reads `logs/last_context.txt` and `prompt*.md`, then writes the formatted report to `logs/report_draft.txt`.
  3. **`send` (Python)**: Verifies draft freshness and bot identity, sanitizes HTML, delivers paginated **Feishu Card 2.0** messages, upserts to **Notion** (or offloads in background with `--async-notion`), updates `daily_topic_ledger.json`, and prints the final `run.log` status line automatically.
- **Multi-bot chained mode (`prefetch` / `render`)**: Run `python3 run.py prefetch <ai-daily|morning-catchup>` once upfront to execute Stage 1 `fetch` and Stages 2–3 network `raw-fetch` (`logs/raw_cache*.json`) concurrently, pass `--async-notion` on earlier `send` calls so Notion block updates never stall downstream drafting, and run `python3 run.py render <bot>` (`<50ms` local assembly against the latest ledger or US close draft) before each downstream stage.

---

## Pipelines Overview

### 1. Morning AI Daily 3-in-1 (`09:00` Daily)

Executes strictly in sequence (`1 → 2 → 3`) inside a single session so downstream bots read the shared daily topic ledger (`daily_topic_ledger.json`) updated by upstream stages and skip duplicate stories:

| Order | Channel | Coverage | Engineering Highlights | Docs |
| :---: | :--- | :--- | :--- | :--- |
| **Stage 1** | 🤖 **AI Industry News** | Global foundation models, compute infrastructure, funding, policy, and robotics | Concurrently fetches TLDR AI + 6 vertical AI RSS feeds with full-text extraction; enforces `≤28`-char self-contained Chinese headlines, non-bold lead sentences, 3-day self-dedup, and seeds the daily cross-bot ledger | [Dir](./AI%20Daily%20News%20Bot/) · [Docs](./AI%20Daily%20News%20Bot/README.md) |
| **Stage 2** | 🔥 **X Hotspots & AI Builder** | Curated X List debates, frontline builder workflows, and technical long-form posts | Powered exclusively by your curated **X List** via `twitterapi.io` (zero browser automation or ban risk); ranks posts by HN-style heat (`likes + replies×12 + retweets×3 + quotes×8`), fetches ad-filtered top replies and X Article / blog bodies, blocks `ICYMI` repeats, and formats prose with a `30秒速览` summary | [Dir](./ai-builder-bot/) · [Docs](./ai-builder-bot/README.md) |
| **Stage 3** | 🐙 **GitHub & HN** | GitHub Daily/Weekly new trending repos + Hacker News Top 8 | Prioritizes brand-new repos first with scene labels inside repo titles, merged single-paragraph explanations + Build takeaways, and repeat winners folded into Notion `heading_3` toggles; merges HN Best & Top with Firebase/Algolia comments distilled into 1–2 prose paragraphs with count-free `<a href="...">HN 讨论</a>` links and `#9–#12` backfill | [Dir](./github-hn-bot/) · [Docs](./github-hn-bot/README.md) |

---

### 2. Financial Market Pipelines (`09:05` Morning + `16:15` Close)

Market coverage is organized around actual trading hours into a **09:05 sequential morning chain** and a **16:15 afternoon close review**, linking US overnight action, A-share premarket planning, and A-share close state:

| Schedule (`UTC+8`) | Channel | Active Days | Coverage | Docs |
| :--- | :--- | :--- | :--- | :--- |
| **09:05 Stage 1** | 🗽 **US Stock & Crypto Close** | Tue–Sat<br>*(auto-skips Mon)* | Buy-side quant US market dashboard (intraday `CLV`/`RVOL`, `US2Y`/`10Y`/`2s10s`, `VIX`/`VIX3M`/`VRP`, 30-stock breadth, `HYG-IEI` credit spread, 220d `MA50`/`MA200`/`HV20`/`Z-score`) + 24h Crypto (`BTC`/`ETH`/`SOL`/`BNB`/`XRP`/`HYPE`, perp funding & OI) + optional stratified watchlist + 4–5 star US headlines + collapsible interactive chart embed (`docs/tv-dashboard.html`) in Notion | [Dir](./us%20stock%20bot/) · [Docs](./us%20stock%20bot/README.md) |
| **09:05 Stage 2** | 🇨🇳 **China A-Share Premarket** | Mon–Fri<br>*(completes before 09:30; skips Sat)* | Synthesizes three inputs before the `09:30` open: yesterday's A-share close memory, overnight domestic policy/sector telegraphs, and the freshly generated US close + live FTSE A50 / USDCNH / gold / crude / index-futures basis, with collapsible interactive A-share chart embed (`docs/cn-dashboard.html`) in Notion | [Dir](./a-share-bot/) · [Docs](./a-share-bot/README.md) |
| **16:15 Standalone** | 🇨🇳 **China A-Share Close Review** | Mon–Fri | Tracks 10 broad/style indices, exchange-level breadth & limit-up/down counts, RMB turnover delta, 255d technicals (`MA20`/`50`/`200`, `HV20`, `CLV`, `RVOL`, `RSI`, `%B`), ETF premium/discount alerts, and 16 institutional themes; embeds the interactive A-share dashboard in Notion and saves state for the next morning's premarket | [Dir](./a-share-bot/) · [Docs](./a-share-bot/README.md) |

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

## Key Engineering Highlights

- **Fast Concurrent Prefetch & Bounded Parallelism**: `run.py prefetch <chain>` overlaps downstream network scraping with Stage 1 drafting, while all 5 bots parallelize RSS/API/article calls with bounded hard timeouts (`parallel_map`), cached proxy probes, and thread-local pooled HTTP sessions—persisting snapshots via atomic `os.replace` writes and short-circuiting holidays immediately after quote checks.
- **Strict Cross-Bot Dedup Without Races**: Atomic file locking (`fcntl.flock` on POSIX / `msvcrt.locking` on Windows) + `os.replace` on `daily_topic_ledger.json` with normalized URL keys (`x.com`/`twitter.com`, HN `?id=`).
- **Freshness & Secret-Redaction Send Gates**: Blocks stale drafts via mtime/date/bot-identity checks and scrubs webhook tokens, proxy credentials, and API keys from error logs and `curl -K -` stdin config before writing.
- **Resilient Feishu Card 2.0 Delivery**: Whitelisted HTML (`<b>`, `<a href>`), optional per-webhook `FEISHU_SECRET` / `FEISHU_SECRET_CN` HMAC-SHA256 signing, balanced auto-pagination under Feishu's ~20KB card limit, rate-limit (`11232`/`9499`) retry backoff, and `pending_messages.json` failed-payload snapshots for recovery.
- **Idempotent Notion Knowledge Base & Non-Blocking Sync**: Upserts in place by `(Date, Source, Type)` with POST retry ambiguity guards, parallelizes rate-limited old-block deletes (`_TokenBucket`), auto-fits 2-column market tables, embeds collapsible interactive charts for US & A-Share pages, folds recurring GitHub repos into H3 toggles, supports background `--async-notion` offloading, and includes `shared/notion_reconcile.py` for offline backfill.
- **Modular Runtime & Anti-Hallucination Exa Verification**: Clean shared facades (`shared/_bot_core/`, `shared/_notion/`, `quant_utils.py`, `env_loader.py`, `bot_registry.py`) backed by **153 offline unit tests** and Python `3.9 / 3.11 / 3.12` + Ruff CI checks; optional Exa verification (`confirmed` / `absent` / `cannot_verify`) guards uncovered stock movers.

---

## Repository Layout

```text
daily-bots/
├── README.md                              # 简体中文主页（默认）
├── README.en.md                           # You are here (English)
├── AGENTS.md                              # Cross-Agent repository engineering & editorial rules
├── SECURITY.md                            # Vulnerability reporting & security boundaries
├── run.py                                 # Unified cross-platform CLI (fetch/prefetch/render/send/health/reconcile)
├── pyproject.toml                         # Python 3.9+ project & Ruff lint configuration
├── CONTRIBUTING.md                        # Architecture rules & PR checklist
├── LICENSE                                # MIT License
├── requirements.txt                       # Unified Python dependencies
├── .env.example                           # Environment configuration template
├── .github/workflows/ci.yml               # Ubuntu (3.9/3.11/3.12) + Windows (3.11/3.12) · Ruff · compileall · 153 offline tests
├── docs/
│   ├── assets/                            # Bilingual horizontal architecture SVGs & screenshots/ captures (28 WebPs)
│   ├── dashboard.css                      # Shared interactive dashboard theme & compact iframe layout
│   ├── dashboard-core.js                  # Shared chart engine (Lightweight Charts, safe DOM, fallbacks)
│   ├── tv-dashboard.html                  # Interactive US & Crypto Notion chart widget
│   ├── cn-dashboard.html                  # Interactive China A-Share Notion chart widget (red-up/green-down)
│   └── launchd-env.plist.example          # Optional macOS LaunchAgent template
├── AI Daily News Bot/                     # 09:00 Stage 1: Global AI Industry News
│   ├── daily_report.py                    # TLDR AI + 6-feed RSS fetcher, body extractor, 3d self-dedup & delivery
│   ├── prompt.md                          # Editorial spec (≤28-char Chinese headlines, non-bold lead sentences)
│   └── README.md                          # Module guide & output showcase
├── ai-builder-bot/                        # 09:00 Stage 2: X Hotspots & AI Builder (Pure X List)
│   ├── builder_report.py                  # twitterapi.io X List fetcher, HN-style ranking, top replies & article extractor
│   ├── prompt.md                          # X hotspot & builder spec (30s overview + prose synthesis)
│   └── README.md                          # Module guide & output showcase
├── github-hn-bot/                         # 09:00 Stage 3: GitHub Trending + Hacker News Top 8
│   ├── github_hn_report.py                # 30d seen_history, 4d cross-bot ledger backfill & dual delivery
│   ├── sources.py                         # GitHub Trending scraper + Firebase/Algolia HN comment extractor
│   ├── prompt.md / prompt_weekly.md       # Mon–Sat daily & Sunday weekly editorial specs
│   └── README.md                          # Module guide & output showcase
├── us stock bot/                          # 09:05 Stage 1: US Equities Close + 24h Crypto
│   ├── stock_report.py                    # Cross-asset quotes, 220d quant, crypto funding/OI, Nasdaq calendar & Exa verify
│   ├── prompt_market.md / prompt_news.md  # Msg 1 (Quant Dashboard) & Msg 2 (4–5★ Headlines) editorial specs
│   ├── watchlist.example.json             # Public stratified AI watchlist template (private watchlist.json is git-ignored)
│   └── README.md                          # Module guide, AI watchlist methodology & output showcase
├── a-share-bot/                           # 09:05 Stage 2 & 16:15: China A-Share Premarket & Close
│   ├── a_share_report.py                  # Dual-session collector, 255d quant, 16 themes & 5d market memory writer
│   ├── prompt_premarket.md / prompt_close.md  # 09:05 premarket & 16:15 close editorial specs
│   └── README.md                          # Module guide & output showcase
└── shared/                                # Modular runtime, agent orchestration specs & offline test suite
    ├── bot_utils.py / _bot_core/          # Core facade & subpackages (network/runtime/ledger/feishu/delivery/exa)
    ├── notion_archive.py / _notion/       # Idempotent Notion engine (client/blocks/rich_text/tables/summary)
    ├── quant_utils.py                     # Shared quant helpers (Wilder RSI(14), Bollinger %B, HV20, K-line, memory)
    ├── bot_registry.py                    # Single source of truth for the 5 bots, aliases, schedules & Notion sources
    ├── env_loader.py                      # Cross-platform .env & optional macOS LaunchAgent plist loader
    ├── notion_reconcile.py                # Offline archive scanner & Notion backfill utility
    ├── scheduled-tasks/                   # 3 pipeline SKILL.md specs (ai-daily / morning-catchup-daily-bots / a-share-close)
    ├── tests/                             # 11 offline unittest modules (153 tests)
    └── README.md                          # Shared runtime architecture & component guide
```

---

## Quickstart (Windows / macOS / Linux)

### 1. Clone & Install

```bash
git clone https://github.com/shirleyisdoingrightthings/daily-bots.git
cd daily-bots
pip install -r requirements.txt
```

### 2. Configure Environment

```bash
cp .env.example .env
# Fill in FEISHU_WEBHOOK (and FEISHU_WEBHOOK_CN — required for a-share-bot, does not fall back to FEISHU_WEBHOOK)
```

> - **Per-bot Feishu webhooks**: Place a `.env` inside any bot folder (e.g., `github-hn-bot/.env`); bot-local `.env` overrides the root `.env`.
> - **Prerequisites note**: `ai-builder` uses [twitterapi.io](https://twitterapi.io/) (a paid third-party X API; all other 4 bots work with free public feeds). If direct access to GitHub/X/US feeds is restricted in your network, set `HTTP_PROXY` / `HTTPS_PROXY` in `.env`.

### 3. Run a Single Bot End-to-End

```bash
# List all 5 bots and schedules
python3 run.py list

# Step 1: Fetch deterministic source context -> logs/last_context.txt
python3 run.py ai-news fetch

# Step 2: Let ANY AI agent / coding CLI / LLM script read `AI Daily News Bot/prompt.md`
#         + `AI Daily News Bot/logs/last_context.txt` and save the draft to
#         `AI Daily News Bot/logs/report_draft.txt`

# Step 3: Validate, deliver to Feishu (with optional HMAC sign), archive to Notion, update ledger
python3 run.py ai-news send
```

#### Works With Any AI Agent or Scheduler

- **Antigravity / `SKILL.md` schedulers**: Point your scheduler directly at [`shared/scheduled-tasks/`](./shared/scheduled-tasks/README.md).
- **Claude Code / Codex / Gemini CLI / Cursor / cron**: Run `python3 run.py <bot> fetch`, let your CLI or a ~15-line LLM script generate `logs/report_draft.txt`, then run `python3 run.py <bot> send`:

```python
# Minimal Step-2 drafting adapter (works with any OpenAI-compatible or Gemini API)
from pathlib import Path
from openai import OpenAI  # or google-genai / anthropic

bot_dir = Path("AI Daily News Bot")
prompt = (bot_dir / "prompt.md").read_text(encoding="utf-8")
context = (bot_dir / "logs/last_context.txt").read_text(encoding="utf-8")
resp = OpenAI().chat.completions.create(
    model="gpt-4.1",
    messages=[{"role": "system", "content": prompt}, {"role": "user", "content": context}],
)
(bot_dir / "logs/report_draft.txt").write_text(resp.choices[0].message.content, encoding="utf-8")
```

---

## Optional: Notion Database Setup (6 Required Properties)

If you enable `NOTION_ARCHIVE_API_KEY` and `NOTION_ARCHIVE_DATABASE_ID`, create a Notion database with these **exact 6 property names and types** (and share the database with your Notion Integration) so first-time archiving succeeds with zero HTTP 400 errors:

| Property Name | Notion Type | Example Value |
| :--- | :--- | :--- |
| `标题` | **Title** | `2026-11-28 AI 产业日报` |
| `日期` | **Date** | `2026-11-28` |
| `周次` | **Select** | `2026-W48` (auto-created by Notion) |
| `信源` | **Select** | `🤖 AI 产业日报` / `🔥 X 热点 & AI Builder` / `🐙 GitHub & HN` / `🗽 美股与加密` / `🇨🇳 A股` |
| `类型` | **Select** | `日报` / `周盘点` / `开盘前瞻` / `收盘复盘` |
| `30秒速览` | **Text** (`rich_text`) | Auto-extracted circled-number executive summary |

---

## Environment Variables Reference

| Variable | Used By | Description |
| :--- | :--- | :--- |
| `FEISHU_WEBHOOK` / `FEISHU_WEBHOOK_CN` | All bots / A-Share | Feishu (Lark) custom bot webhook URL (`FEISHU_WEBHOOK_CN` is required for `a-share-bot`, no fallback) |
| `FEISHU_SECRET` / `FEISHU_SECRET_CN` | Optional (All / A-Share) | Feishu webhook HMAC-SHA256 signing secret (automatically signs `timestamp` + `sign` per webhook) |
| `TWITTERAPI_IO_KEY` | X Hotspots & AI Builder | Paid API key from [twitterapi.io](https://twitterapi.io/) for public X List fetching |
| `X_LIST_ID` | X Hotspots & AI Builder | Numeric X List ID or full `https://x.com/i/lists/<id>` URL |
| `NOTION_ARCHIVE_API_KEY` | Optional (all bots) | Notion Internal Integration token for daily archiving |
| `NOTION_ARCHIVE_DATABASE_ID` | Optional (all bots) | Target Notion database ID (see 6-property schema above) |
| `BOT_ASYNC_NOTION` | Optional (all bots) | Set `1` (or pass `--async-notion` to `run.py <bot> send`) to run Notion sync in background after Feishu delivery |
| `US_STOCK_NOTION_EMBED_URL` | Optional (US Stock) | Hosted `docs/tv-dashboard.html` URL auto-embedded in a collapsed Toggle under US H1 |
| `A_SHARE_NOTION_EMBED_URL` | Optional (A-Share) | Hosted `docs/cn-dashboard.html` URL auto-embedded in a collapsed Toggle under A-Share H1 |
| `WATCHLIST_FILE` | Optional (US Stock) | Custom path to private stratified `watchlist.json` |
| `EXA_API_KEY` / `ENABLE_EXA_ENRICH` | Optional (Stock bots) | Set `ENABLE_EXA_ENRICH=1` to verify uncovered stock catalysts via Exa |
| `EXA_AGENT_EFFORT` | Optional (Exa) | Fixed effort tier: `minimal` / `low` / `medium` (default) / `high` |
| `COINGECKO_API_KEY` / `CMC_API_KEY` | Optional (US Stock) | Optional keys for higher crypto quote / Fear & Greed rate limits |
| `HTTP_PROXY` / `HTTPS_PROXY` | Optional (all bots) | Local proxy URL if direct outbound access is restricted |
| `BOT_PLIST_PREFIX` | Optional (macOS only) | Prefix for `~/Library/LaunchAgents/<prefix>.<bot-id>.plist` |

---

## Testing & Operations

All unit tests run completely offline with zero external network calls:

```bash
# Run full offline unit test suite (153 tests)
python3 -m unittest discover -s shared/tests -v

# Syntax-check all Python modules cleanly (Python 3.9+)
python3 -m compileall -q -x '([/\\]\.git[/\\]|[/\\]logs[/\\]|[/\\]__pycache__[/\\])' .

# Concurrently prefetch all network sources for the 09:00 AI pipeline
python3 run.py prefetch ai-daily

# Re-render downstream context locally (<50ms) after Stage 1 updates the shared ledger
python3 run.py render ai-builder

# Preview locally archived reports missing from Notion (dry-run)
python3 run.py reconcile --dry-run

# Run sequential cross-platform health audit for the 09:00 AI 3-in-1 chain
python3 run.py chain-health
```

---

## Contributing & License

- Contributions are welcome—see [CONTRIBUTING.md](./CONTRIBUTING.md) for architecture rules and PR checks.
- Released under the [MIT License](./LICENSE).
