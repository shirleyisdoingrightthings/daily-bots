# 🗽 US Stock & Crypto Close Bot

> [← Back to Daily Bots Root README](../README.md)

**Runs Tue–Sat at `09:05 CST` (Stage 1/2 of the Morning Market Chain, following each US market close; auto-skips Monday).** Generates a unified two-message briefing:
1. **Message 1 — US Close & 24h Crypto Dashboard**: Cross-asset core indices (4 major US indices + `US2Y`/`US10Y`/`2s10s`, `US10YTIP` real yield & `BEI` breakeven inflation, `.MOVE` bond volatility, `VIX`/`VIX3M`/`VRP`, `DXY`, 24h `USD/JPY` (`JPY=`), Gold `XAU=`, Brent Crude `@LCO.1`, BTC), market breadth (11 GICS sectors, balanced 30-stock breadth, `RSP` & `RSP-SPX` spread, `SOXX`, `HYG-IEI` credit spread), 220d technical trend & volatility-regime diagnostics (`.SPX`, `.IXIC`, `.RUT (IWM)` with `MA20`/`MA50`/`MA200`, `HV20`/`HV60` + `HV20/HV60` ratio/`VRP`, `CLV`/`RVOL`, Wilder `RSI(14)`, Bollinger Bands `%B(20,2)`), consolidated 24h crypto metrics (`Fear & Greed`, total cap, BTC dominance, `BTC/ETH/BNB/SOL/XRP/HYPE`, perp funding & OI, plus direct crypto catalysts), upcoming 5-day **Financial Events** (major earnings + US macro calendar), optional **Custom Stratified Watchlist**, top 3 gaining/losing sectors & leaders (with hard credit CDS & after-hours disclosure layering), and a deterministic `🚦` status ruler with `T+1`/`T+5` signal calibration.
2. **Message 2 — US Market Headlines**: Priority-ranked (`4–5 star` only, 5–8 items) news briefing mirroring the AI Daily News format.

---

## Workflow Architecture

```mermaid
flowchart TD
    A["Trigger: Tue-Sat 09:05 CST<br/>(Stage 1/2 · Tracks last closed US session)"] --> B["python3 run.py us-stock fetch<br/>stock_report.py --mode fetch"]
    B --> C["Fetch Quotes &amp; Session Gate<br/>CNBC API (Indices, US2Y/10Y/10YTIP, MOVE, VIX/VIX3M, DXY/JPY=/Gold/Brent, SOXX/HYG/IEI, 11 GICS, 30-stock breadth, RSP + optional watchlist.json)"]
    C --> D{"New US trading<br/>session vs .last_session?"}
    D -- "Weekend / Holiday" --> Y["Emit === SKIP_NO_NEW_SESSION ==="]
    D -- "New Session" --> E["Parallel Data Enrichment<br/>1. 220d Daily K-line (.SPX/.IXIC/.RUT IWM: MA20/50/200, HV20/HV60/VRP, CLV/RVOL, RSI14, %B)<br/>2. CoinGecko 24h Crypto + Perp Funding/OI + Fear &amp; Greed fallback<br/>3. Nasdaq Calendar API (5-day Earnings + US Macro Events)<br/>4. 6 Financial RSS Feeds (CNBC x3, WSJ x2, Fed; 48h + full text)<br/>5. Optional Exa: paywall summaries + Exa Agent (up to 6 movers)"]
    E --> F["Inject 5-day view of 60-day logs/market_memory.json + regime hint<br/>Write logs/last_context.txt<br/>Emit === FETCH_OK ==="]
    F --> G["AI Agent Drafts 2 Files<br/>prompt_market.md -&gt; logs/report_market.txt<br/>prompt_news.md -&gt; logs/report_news.txt"]
    G --> H["python3 run.py us-stock send<br/>stock_report.py --mode send"]
    H --> I["Freshness Gate + HTML Sanitize + Sequential Feishu Push<br/>(snapshots failed payloads to pending_messages.json)"]
    I --> J["Combined Notion Archive (🗽 美股与加密)<br/>+ Update .last_session, sent_urls &amp; market_memory.json"]
```

---

## Custom Watchlist Feature & Selection Methodology

This bot supports an optional, local, **stratified custom watchlist** that automatically merges into CNBC batch quote fetching, prioritizes upcoming earnings alerts (`★`), appends a 1-line summary to the top KPI table, and renders a dedicated grouped breakdown table right below it.

### Quick Setup (Private & Git-Ignored)
1. Copy [`watchlist.example.json`](./watchlist.example.json) to `watchlist.json` (or point `WATCHLIST_FILE` to any custom JSON path).
2. `watchlist.json` is listed in `.gitignore` so your personal holdings/watchlist never get committed to GitHub.
3. If `watchlist.json` is absent, the bot runs normally without watchlist sections.

### Example Methodology: Jensen Huang's "AI 5-Layer Cake"
> **Note**: The bundled `watchlist.example.json` illustrates one structured way to organize a thematic watchlist—it is **a methodology reference, not a prescriptive or sole recommendation**. You can freely replace the groups and tickers with any theme (e.g., Dividend Aristocrats, Healthcare, Semiconductors, Consumer, Energy).

Drawing from NVIDIA CEO Jensen Huang's [*AI Is a Five-Layer Cake*](https://blogs.nvidia.cn/blog/ai-5-layer-cake/), a vertical AI stack can be decomposed into five mutually reinforcing layers:
1. **⚡ Energy (能源层)** — Baseload power (nuclear, gas, grid electrification) that sets the physical ceiling on real-time token generation.
2. **🔌 Chips (芯片层)** — GPUs, custom ASICs, leading-edge foundry, lithography, and HBM memory converting electricity into compute.
3. **🏗️ Infrastructure (基础设施层)** — "AI Factories": liquid cooling, power distribution, high-speed switching, data center REITs, and GPU neoclouds.
4. **🧠 Models (模型层)** — Frontier foundation-model labs, hyperscale cloud model ecosystems, and open-weights leaders.
5. **🚀 Applications (应用层)** — Economic value capture across enterprise AI agents, vertical workflows, cybersecurity, consumer ecosystems, and physical AI (autonomous driving & robotics).

Grouping tickers by value-chain layer lets the daily dashboard surface **cross-layer rotation** at a glance (e.g., power/cooling holding up while chips pull back) rather than staring at a flat list of tickers.

---

## Data Sources & Anti-Hallucination Safeguards

| Layer | Sources | Key Details |
| :--- | :--- | :--- |
| **US Equities, Macro & Commodities** | CNBC Quote API (batched 50/req) | 4 major indices (`.SPX`, `.IXIC`, `.DJI`, `.RUT`), `US2Y`/`US10Y`/`US10YTIP` (auto-computes `BEI = US10Y - US10YTIP`), `.MOVE`, `.VIX`/`.VIX3M`, `.DXY`, 24h `JPY=`, Gold (`XAU=`), Brent Crude (`@LCO.1`), `SOXX`, `HYG`/`IEI`, 11 GICS sector ETFs + components, balanced 30-stock breadth + 28-stock focus watchlist, `RSP` + `RSP-SPX` / `RUT-SPX` spreads, and optional `watchlist.json` |
| **Technical Trend & Volatility Regime** | 220d Daily K-line (`usfqkline`/`fqkline`) | `.SPX` (S&P 500), `.IXIC` (Nasdaq), and `.RUT` (`IWM`) `MA20`/`MA50`/`MA200` trend & bias, `HV20`/`HV60` + `HV20/HV60` vol-regime ratio/`VRP`, `CLV`/`RVOL`, Wilder `RSI(14)`, Bollinger Bands `%B(20,2)`, and deterministic regime anchor (`compute_us_regime_hint`) |
| **24h Crypto** | CoinGecko + OKX/Hyperliquid + Alternative.me / CMC | Fear & Greed Index, total market cap, BTC dominance, `BTC`, `ETH`, `BNB`, `SOL`, `XRP`, `HYPE`, plus perp funding & OI |
| **Financial Events** | Nasdaq Calendar API | Next 5 trading days of major earnings (`Market Cap >= $50B` + all custom watchlist tickers flagged `★`) and high-impact US macro releases (FOMC, CPI, PCE, NFP, GDP, ISM, Retail Sales, PPI) |
| **Financial News** | 6 RSS Feeds (48h window) | CNBC Top News, CNBC Economy, CNBC Earnings, WSJ Markets, WSJ US Business, Federal Reserve Press Releases (`4–5 star` editorial filter + 50-char quality gate + 7-day dedup) |
| **Optional Exa Enrichment** | `shared/bot_utils.py` | When `ENABLE_EXA_ENRICH=1`: fills short paywalled summaries via `/contents` + `/search`, and verifies up to 6 uncovered stock movers via 1 Exa Agent batch (`confirmed` / `absent` / `cannot_verify` schema) |

- **Session Idempotency**: Compares CNBC's reported close date against `logs/.last_session` to skip US market holidays and weekends automatically (`=== SKIP_NO_NEW_SESSION ===`).
- **60-Day Market Memory (5-Day Prompt Window)**: Stores up to 60 trading days in `logs/market_memory.json` (injecting the latest 5 days into prompts) with `spx_close`, `signal_color`, and deterministic `T+1`/`T+5` signal calibration.

---

## Output Showcase

### Message 1: US Stock & Crypto Close Dashboard

Includes the collapsible interactive TradingView widget and the 29-ticker public AI 5-layer watchlist demo.

| Notion Archive (First-Screen Preview) | Feishu Card 2.0 (First-Screen Preview) |
| :---: | :---: |
| <img src="../docs/assets/screenshots/us-stock-notion-preview.webp" alt="US Stock & Crypto Close Notion Archive Preview" width="100%"> | <img src="../docs/assets/screenshots/us-stock-feishu-preview.webp" alt="US Stock & Crypto Close Feishu Card Preview" width="100%"> |

<details>
<summary>View full-length captures (Notion &amp; Feishu)</summary>

| Notion Full Capture | Feishu Full Capture |
| :---: | :---: |
| <img src="../docs/assets/screenshots/us-stock-notion-full.webp" alt="US Stock & Crypto Close Notion Full Capture" width="100%"> | <img src="../docs/assets/screenshots/us-stock-feishu-full.webp" alt="US Stock & Crypto Close Feishu Full Capture" width="100%"> |

</details>

### Message 2: US Market Headlines (`4–5★`)

| Notion Archive (First-Screen Preview) | Feishu Card 2.0 (First-Screen Preview) |
| :---: | :---: |
| <img src="../docs/assets/screenshots/us-news-notion-preview.webp" alt="US Market Headlines Notion Archive Preview" width="100%"> | <img src="../docs/assets/screenshots/us-news-feishu-preview.webp" alt="US Market Headlines Feishu Card Preview" width="100%"> |

<details>
<summary>View full-length captures (Notion &amp; Feishu)</summary>

| Notion Full Capture | Feishu Full Capture |
| :---: | :---: |
| <img src="../docs/assets/screenshots/us-news-notion-full.webp" alt="US Market Headlines Notion Full Capture" width="100%"> | <img src="../docs/assets/screenshots/us-news-feishu-full.webp" alt="US Market Headlines Feishu Full Capture" width="100%"> |

</details>

---

## Interactive TradingView Widget for Notion

A zero-dependency static dashboard lives at [`docs/tv-dashboard.html`](../docs/tv-dashboard.html) (enable GitHub Pages on `main / docs` to serve it). Embed it at the top of your Notion dashboard via `/embed`, passing your private watchlist dynamically via URL query parameters (e.g., `?theme=light&l1=NASDAQ:CEG,...`) so your personal tickers remain private outside the repository.

---

## CLI Usage

```bash
# 1. Fetch US close quotes, MA/RSI/Bollinger, 24h crypto, Financial Events, RSS news & optional Exa catalysts
python3 run.py us-stock fetch

# 2. (AI Agent drafts logs/report_market.txt and logs/report_news.txt)

# 3. Push both messages to Feishu, archive combined report to Notion
python3 run.py us-stock send

# Health check (runs at 11:00)
python3 run.py health us-stock

# Terminal shortcuts (--full expands status ruler & watchlist)
dbot us && dbot us-news
```

---

## Key Files & Environment Variables

- `stock_report.py` — Quote/crypto/calendar/news/Exa collector, watchlist loader, session gate, dual-message delivery, and market memory
- `prompt_market.md` / `prompt_news.md` — Editorial specs for Message 1 (Dashboard) and Message 2 (Headlines)
- `watchlist.example.json` — Public template illustrating stratified watchlist configuration (copy to git-ignored `watchlist.json`)
- **Required Env Vars**: `FEISHU_WEBHOOK`
- **Optional Env Vars**: `FEISHU_SECRET`, `US_STOCK_NOTION_EMBED_URL`, `WATCHLIST_FILE`, `ENABLE_EXA_ENRICH` (`0`/`1`), `EXA_API_KEY`, `EXA_AGENT_EFFORT` (`medium`), `COINGECKO_API_KEY`, `NOTION_ARCHIVE_API_KEY`, `NOTION_ARCHIVE_DATABASE_ID`, `HTTPS_PROXY`.
