# Daily Bots — Automated AI & Market Daily Briefings

[![CI](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml/badge.svg)](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg)](https://www.python.org/)

🌐 **English** | [简体中文](./README.zh-CN.md)

**Stop doomscrolling 30 tabs every morning.** `daily-bots` is a production-tested monorepo of **5 modular intelligence bots** orchestrated into **3 chronological daily pipelines** that automatically fetch, deduplicate, verify, and publish crisp briefings across **AI Industry News, X Hotspots & AI Builders, GitHub & Hacker News, US Equities & Crypto, and China A-Shares** directly to **Feishu (Lark) Card 2.0** and **Notion**.

> **Zero LLM Vendor Lock-In**: Every Python script (`*_report.py`) only handles deterministic data fetching, cross-bot deduplication, HTML sanitization, Feishu delivery, and Notion archiving—with **zero hardcoded LLM SDK calls**. All editorial rules live in plain Markdown (`prompt*.md` and `shared/scheduled-tasks/*/SKILL.md`), so you can pair this repo with any AI agent or model you prefer (Gemini, Claude, GPT, Codex, etc.).

---

## System Architecture (Chronological Flow)

Everything runs in strict chronological order (Asia/Shanghai `UTC+8`) with zero overlapping schedules:

```mermaid
flowchart LR
    subgraph S1["09:00 Daily · AI Daily 3-in-1 (Sequential Dedup)"]
        direction LR
        A1["1. AI Industry News<br/>TLDR + 6 AI Media RSS"] --> A2["2. X Hotspots &amp; AI Builder<br/>Curated X List · Top Replies"] --> A3["3. GitHub &amp; HN<br/>Fresh Repos + HN Top 8"]
    end

    subgraph S2["09:05 Mon-Sat · Morning Market Pipeline (Before 09:30 Open)"]
        direction LR
        M1["1. US Stock &amp; Crypto Close<br/>Tue-Sat (Auto-skip Mon)"] --> M2["2. China A-Share Premarket<br/>Mon-Fri (Chains US Close + News)"]
    end

    subgraph S3["16:15 Mon-Fri · China A-Share Close Review"]
        direction LR
        C1["A-Share Quant Close Review<br/>Saves Memory for Next Premarket"]
    end

    OUT["Unified Delivery &amp; Archive<br/>Feishu Card 2.0 + Notion Database"]

    S1 --> OUT
    S2 --> OUT
    S3 --> OUT
```

### How Each Bot Works (`fetch → draft → send` & Fast `prefetch → render` Pipeline)

- **Single-bot mode**:
  1. **`fetch` (Python)**: Deterministically pulls raw data in parallel, runs cross-bot & multi-day deduplication, and writes a compact snapshot (`<42 KB`) to `logs/last_context.txt`.
  2. **`draft` (Your AI Agent)**: Reads `logs/last_context.txt` + `prompt*.md` and writes a clean briefing to `logs/report_draft.txt`.
  3. **`send` (Python)**: Verifies draft freshness/identity, sanitizes HTML, delivers paginated **Feishu Card 2.0** messages, upserts to **Notion** (or spawns background sync with `--async-notion`), updates `daily_topic_ledger.json`, and prints the final `run.log` status line automatically.
- **Multi-bot chained mode (`prefetch` / `render`)**: Run `python3 run.py prefetch <ai-daily|morning-catchup>` once upfront to execute Stage 1 `fetch` and Stages 2–3 network `raw-fetch` (`logs/raw_cache*.json`) concurrently, use `--async-notion` on earlier `send` calls so Notion block upserts never stall downstream drafting, then call `python3 run.py render <bot>` (<50ms local assembly against the freshly updated ledger or US close draft) before each downstream stage.

---

## What Each Pipeline Covers

### 1. Morning AI Daily 3-in-1 (`09:00` Daily)

Runs strictly in sequence inside a single session so later stages read the shared daily topic ledger and never repeat earlier stories:

1. **🤖 AI Industry News** ([`AI Daily News Bot/`](./AI%20Daily%20News%20Bot/) · [Docs](./AI%20Daily%20News%20Bot/README.md))
   - Concurrently pulls TLDR AI + 6 vertical AI media RSS feeds with full-text extraction and 3-day self-deduplication.
   - Outputs up to 12 concise `≤28`-char self-contained Chinese-headlined briefs (never relying on vague `"后续："` prefixes; plain-weight lead facts), seeding the daily cross-bot ledger.
2. **🔥 X Hotspots & AI Builder** ([`ai-builder-bot/`](./ai-builder-bot/) · [Docs](./ai-builder-bot/README.md))
   - Powered exclusively by your curated **X List** via `twitterapi.io` (zero browser login or account-ban risk).
   - Ranks posts using a Hacker News–style discussion score (`likes + replies×12 + retweets×3 + quotes×8`), concurrently fetches ad-filtered high-signal replies (author self-replies capped at 1) plus X Article / external blog full text, filters out `ICYMI` repeats, and formats takeaways as direct natural prose paragraphs with a fluff-free `30秒速览` summary.
3. **🐙 GitHub Trending & Hacker News** ([`github-hn-bot/`](./github-hn-bot/) · [Docs](./github-hn-bot/README.md))
   - **GitHub**: Scans the full Trending page to surface brand-new repos first (with Python/TypeScript fallback), placing concise scene tags directly in repo titles and blending mechanism + indie Build takeaways into clean single paragraphs while folding repeat winners into a compact Notion `heading_3` toggle (`is_toggleable: true`).
   - **Hacker News**: Merges Best & Top stories with Firebase/Algolia top engineer comments distilled directly into 1–2 prose paragraphs with a count-free `<a href="...">HN 讨论</a>` link (zero `"see comments"` filler), automatically backfilling from candidates `#9–#12` whenever a story was already covered by Stages 1–2.

### 2. Financial Market Pipelines (`09:05` Morning + `16:15` Close)

Two dedicated market bots chained around actual trading hours:

1. **🗽 US Stock & Crypto Close** ([`us stock bot/`](./us%20stock%20bot/) · [Docs](./us%20stock%20bot/README.md)) — *Tue–Sat `09:05` (auto-skips Mon)*
   - Buy-side quant US market dashboard (intraday CLV/RVOL, US2Y/10Y/2s10s, VIX/VIX3M/VRP, balanced 30-stock breadth, HYG-IEI credit spread, 220d MA50/MA200/HV20/Z-score) + 24h Crypto (BTC/ETH/SOL/BNB/XRP/HYPE, perp funding & OI) + custom stratified watchlist + high-signal US news & optional Exa catalyst verification + collapsible interactive chart embed (`docs/tv-dashboard.html`) in Notion.
2. **🇨🇳 China A-Share Premarket & Close** ([`a-share-bot/`](./a-share-bot/) · [Docs](./a-share-bot/README.md)) — *Mon–Fri `09:05–09:24` & `16:15`*
   - **Morning Premarket (`09:05`, right after US Close)**: Automatically synthesizes three inputs before the `09:30` open—yesterday's A-share close memory, overnight domestic policy/sector telegraphs, and the freshly generated US close + live FTSE A50 / USDCNH / gold / crude / index-futures basis.
   - **Afternoon Close Review (`16:15`)**: Quantifies 10 broad/style indices, exchange-level breadth & limit-up/down counts, RMB turnover delta & 20d avg ratio, 255d technicals (`MA20/50/200`, `HV20`, `CLV`, `RVOL`, `RSI`, `%B`), ETF premium/discount alerts, and 16 institutional themes—plus a collapsible red-up/green-down interactive A-share dashboard (`docs/cn-dashboard.html`) in Notion, saving state for the next morning's premarket.

---

## Key Engineering Highlights

- **Fast Concurrent Prefetch & Bounded Parallelism**: `run.py prefetch <chain>` overlaps downstream network scraping with Stage 1 drafting, while all 5 bots parallelize RSS/API/article calls with bounded hard timeouts (`parallel_map`), cached proxy probes, and thread-local pooled HTTP sessions—saving contexts cleanly via atomic `os.replace` writes and short-circuiting holidays right after quote checks.
- **Strict Cross-Bot Dedup Without Races**: Atomic file locking (`fcntl.flock` on POSIX / `msvcrt.locking` on Windows) + `os.replace` on `daily_topic_ledger.json` with normalized URL keys (`x.com`/`twitter.com`, HN `?id=`).
- **Freshness & Secret-Redaction Send Gates**: Blocks stale drafts by mtime/date/bot-identity check and scrubs webhook tokens, proxy credentials, and API keys from error logs and curl stdin config before writing.
- **Resilient Feishu Card 2.0 Delivery**: Whitelisted HTML (`<b>`, `<a href>`), optional `FEISHU_SECRET` / `FEISHU_SECRET_CN` HMAC-SHA256 signing, balanced auto-pagination under Feishu's ~20KB card limit, rate-limit (`11232`/`9499`) retry backoff, and `pending_messages.json` failed-payload snapshots for manual inspection/recovery.
- **Idempotent Notion Knowledge Base & Non-Blocking Sync**: Upserts in place by `(Date, Source, Type)` with POST retry ambiguity guards, parallelizes rate-limited old-block deletes (`_TokenBucket`), auto-fits 2-column market tables, embeds collapsible interactive market charts for both US & A-Share pages, folds recurring GitHub repos into H3 Toggles, supports background `--async-notion` offloading, and includes `shared/notion_reconcile.py` for offline backfill.
- **Modular Runtime & Anti-Hallucination Exa Verification**: Clean shared facades (`shared/_bot_core/`, `shared/_notion/`, `quant_utils.py`, `env_loader.py`, `bot_registry.py`) backed by **153 offline unit tests** and Python `3.9 / 3.11 / 3.12` + Ruff CI checks; optional Exa verification (`confirmed` / `absent` / `cannot_verify`) guards uncovered stock movers.

---

## Repository Layout

```text
daily-bots/
├── README.md                      # You are here (English)
├── README.zh-CN.md                # 简体中文主页
├── run.py                         # Unified cross-platform CLI (fetch/prefetch/render/send/health/reconcile)
├── pyproject.toml                 # Python 3.9+ project & Ruff lint configuration
├── LICENSE                        # MIT License
├── CONTRIBUTING.md                # Architecture rules & PR checklist
├── requirements.txt               # Unified Python dependencies
├── .env.example                   # Environment configuration template
├── .github/workflows/ci.yml       # Ubuntu (3.9/3.11/3.12) + Windows (3.11/3.12) · Ruff · compileall · 153 offline tests
├── docs/
│   ├── dashboard.css              # Shared interactive dashboard theme & compact iframe layout
│   ├── dashboard-core.js          # Shared chart engine (Lightweight Charts, safe DOM, fallbacks)
│   ├── tv-dashboard.html          # Interactive US & Crypto Notion chart widget
│   ├── cn-dashboard.html          # Interactive China A-Share Notion chart widget (red-up/green-down)
│   └── launchd-env.plist.example  # Optional macOS LaunchAgent template
├── AI Daily News Bot/             # 09:00 Stage 1: Global AI Industry News
├── ai-builder-bot/                # 09:00 Stage 2: X Hotspots & AI Builder (Pure X List)
├── github-hn-bot/                 # 09:00 Stage 3: GitHub Trending + Hacker News Top 8
├── us stock bot/                  # 09:05 Stage 1: US Equities Close + 24h Crypto
├── a-share-bot/                   # 09:05 Stage 2 & 16:15: China A-Share Premarket & Close
└── shared/                        # Modular core (`_bot_core/`, `_notion/`, `quant_utils`, `env_loader`, `bot_registry`), SKILL.md specs & 153 tests
```

---

## Quickstart (5 Minutes · Windows / macOS / Linux)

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

#### Works With Any AI Agent or Scheduler (No Antigravity Required)

- **Antigravity / SKILL.md schedulers**: Point your scheduler directly at [`shared/scheduled-tasks/`](./shared/scheduled-tasks/README.md).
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
