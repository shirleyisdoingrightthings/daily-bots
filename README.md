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

### How Each Bot Uses the `fetch → draft → send` Pattern

1. **`fetch` (Python)**: Deterministically pulls raw data, runs cross-bot & multi-day deduplication, and writes a clean snapshot to `logs/last_context.txt`.
2. **`draft` (Your AI Agent)**: Reads `logs/last_context.txt` + `prompt*.md` and writes a clean briefing to `logs/report_draft.txt`.
3. **`send` (Python)**: Verifies draft freshness/identity, sanitizes HTML, delivers paginated **Feishu Card 2.0** messages, upserts to **Notion**, and updates the locked daily dedup ledger (`shared/logs/daily_topic_ledger.json`).

---

## What Each Pipeline Covers

### 1. Morning AI Daily 3-in-1 (`09:00` Daily)

Runs strictly in sequence inside a single session so later stages read the shared daily topic ledger and never repeat earlier stories:

1. **🤖 AI Industry News** ([`AI Daily News Bot/`](./AI%20Daily%20News%20Bot/) · [Docs](./AI%20Daily%20News%20Bot/README.md))
   - Pulls TLDR AI + 6 vertical AI media RSS feeds with full-text extraction and 3-day self-deduplication.
   - Outputs up to 12 concise Chinese-headlined briefs with bold-lead core facts, seeding the daily cross-bot ledger.
2. **🔥 X Hotspots & AI Builder** ([`ai-builder-bot/`](./ai-builder-bot/) · [Docs](./ai-builder-bot/README.md))
   - Powered exclusively by your curated **X List** via `twitterapi.io` (zero browser login or account-ban risk).
   - Ranks posts using a Hacker News–style discussion score (`likes + replies×12 + retweets×3 + quotes×8`), concurrently fetches ad-filtered high-signal replies (author self-replies capped at 1) plus X Article / external blog full text, and filters out `ICYMI` repeats—covering X debates, builder workflows, and long-form posts in one digest.
3. **🐙 GitHub Trending & Hacker News** ([`github-hn-bot/`](./github-hn-bot/) · [Docs](./github-hn-bot/README.md))
   - **GitHub**: Scans the full Trending page to surface brand-new repos first (with Python/TypeScript fallback) explained in plain builder language, while folding repeat winners into a compact Notion Toggle.
   - **Hacker News**: Merges Best & Top stories with top engineer comments, automatically backfilling from candidates `#9–#12` whenever a story was already covered by Stages 1–2.

### 2. Financial Market Pipelines (`09:05` Morning + `16:15` Close)

Two dedicated market bots chained around actual trading hours:

1. **🗽 US Stock & Crypto Close** ([`us stock bot/`](./us%20stock%20bot/) · [Docs](./us%20stock%20bot/README.md)) — *Tue–Sat `09:05` (auto-skips Mon)*
   - Buy-side quant US market dashboard (intraday CLV/RVOL, US2Y/10Y/2s10s, VIX/VIX3M/VRP, balanced 30-stock breadth, HYG-IEI credit spread, 220d MA50/MA200/HV20/Z-score) + 24h Crypto (BTC/ETH/SOL/BNB/XRP/HYPE, perp funding & OI) + custom stratified watchlist + high-signal US news & optional Exa catalyst verification + collapsible TradingView embed in Notion.
2. **🇨🇳 China A-Share Premarket & Close** ([`a-share-bot/`](./a-share-bot/) · [Docs](./a-share-bot/README.md)) — *Mon–Fri `09:05–09:24` & `16:15`*
   - **Morning Premarket (`09:05`, right after US Close)**: Automatically synthesizes three inputs before the `09:30` open—yesterday's A-share close memory, overnight domestic policy/sector telegraphs, and the freshly generated US close + live FTSE A50 / USDCNH / gold / crude / index-futures basis.
   - **Afternoon Close Review (`16:15`)**: Quantifies 10 broad/style indices, exchange-level breadth & limit-up/down counts, RMB turnover delta & 20d avg ratio, 255d technicals (`MA20/50/200`, `HV20`, `CLV`, `RVOL`, `RSI`, `%B`), ETF premium/discount alerts, and 16 institutional themes—saving state for the next morning's premarket.

---

## Key Engineering Highlights

- **Strict Cross-Bot Dedup Without Races**: `fcntl.flock` + `os.replace` atomic updates on `daily_topic_ledger.json` with normalized URL keys (`x.com`/`twitter.com`, HN `?id=`, Reddit IDs).
- **Freshness & Secret-Redaction Send Gates**: Blocks stale drafts by mtime/date/bot-identity check and scrubs webhook tokens from error logs before writing.
- **Resilient Feishu Card 2.0 Delivery**: Whitelisted HTML (`<b>`, `<a href>`), balanced auto-pagination under Feishu's ~20KB card limit, and `pending_messages.json` partial-send recovery.
- **Idempotent Notion Knowledge Base**: Upserts in place by `(Date, Source, Type)` (preserving URLs and comments), auto-fits 2-column market tables, folds recurring GitHub repos into Toggles, and includes `shared/notion_reconcile.py` for offline backfill.
- **Anti-Hallucination Exa Verification (Optional, Stock Bots Only)**: Verifies uncovered stock movers with a strict 3-state schema (`confirmed` / `absent` / `cannot_verify`)—only `confirmed` catalysts enter the draft.

---

## Repository Layout

```text
daily-bots/
├── README.md                      # You are here (English)
├── README.zh-CN.md                # 简体中文主页
├── LICENSE                        # MIT License
├── CONTRIBUTING.md                # Architecture rules & PR checklist
├── requirements.txt               # Unified Python dependencies
├── .env.example                   # Environment configuration template
├── .github/workflows/ci.yml       # Automated syntax + offline unit test CI
├── docs/
│   ├── tv-dashboard.html          # Interactive TradingView Notion widget
│   └── launchd-env.plist.example  # Optional macOS LaunchAgent template
├── AI Daily News Bot/             # 09:00 Stage 1: Global AI Industry News
├── ai-builder-bot/                # 09:00 Stage 2: X Hotspots & AI Builder (Pure X List)
├── github-hn-bot/                 # 09:00 Stage 3: GitHub Trending + Hacker News Top 8
├── us stock bot/                  # 09:05 Stage 1: US Equities Close + 24h Crypto
├── a-share-bot/                   # 09:05 Stage 2 & 16:15: China A-Share Premarket & Close
└── shared/                        # Core runtime, Notion archive, shell bases, SKILL.md & tests
```

---

## Quickstart (5 Minutes)

### 1. Clone & Install

```bash
git clone https://github.com/shirleyisdoingrightthings/daily-bots.git
cd daily-bots
pip install -r requirements.txt
```

### 2. Configure Environment

```bash
cp .env.example .env
# Fill in at least FEISHU_WEBHOOK (and FEISHU_WEBHOOK_CN for a-share-bot if using a separate chat)
```

> Need separate Feishu group webhooks per bot? Place a `.env` inside any bot folder (e.g., `github-hn-bot/.env`); bot-local `.env` overrides the root `.env`.

### 3. Run a Single Bot End-to-End

```bash
# Step 1: Fetch deterministic source context -> logs/last_context.txt
bash "AI Daily News Bot/claude_report.sh" fetch

# Step 2: Let your AI agent draft against `AI Daily News Bot/prompt.md`
#         and save to `AI Daily News Bot/logs/report_draft.txt`

# Step 3: Validate, deliver to Feishu, archive to Notion, update dedup state
bash "AI Daily News Bot/claude_report.sh" send
```

For automated scheduling, point your AI agent scheduler to [`shared/scheduled-tasks/`](./shared/scheduled-tasks/README.md).

---

## Environment Variables Reference

| Variable | Used By | Description |
| :--- | :--- | :--- |
| `FEISHU_WEBHOOK` / `FEISHU_WEBHOOK_CN` | All bots / A-Share | Feishu (Lark) custom bot webhook URL |
| `FEISHU_SECRET` | Optional (all bots) | Feishu webhook HMAC signing secret |
| `TWITTERAPI_IO_KEY` | X Hotspots & AI Builder | API key from [twitterapi.io](https://twitterapi.io/) for public X List fetching |
| `X_LIST_ID` | X Hotspots & AI Builder | Numeric X List ID or full `https://x.com/i/lists/<id>` URL |
| `NOTION_ARCHIVE_API_KEY` | Optional (all bots) | Notion Internal Integration token for daily archiving |
| `NOTION_ARCHIVE_DATABASE_ID` | Optional (all bots) | Target Notion database ID |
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
# Run full offline unit test suite
python3 -m unittest discover -s shared/tests -v

# Preview locally archived reports missing from Notion (dry-run)
python3 shared/notion_reconcile.py --dry-run

# Run sequential health audit for the 09:00 AI 3-in-1 chain
bash shared/ai_chain_health.sh
```

---

## Contributing & License

- Contributions are welcome—see [CONTRIBUTING.md](./CONTRIBUTING.md) for architecture rules and PR checks.
- Released under the [MIT License](./LICENSE).
