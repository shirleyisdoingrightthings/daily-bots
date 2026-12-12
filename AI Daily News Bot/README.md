# 🤖 AI Daily News Bot

> [← Back to Daily Bots Root README](../README.md)

**Stage 1 of 3 in the daily `09:00 CST` AI intelligence pipeline.** Collects the past 24–48 hours of global AI models, compute infrastructure, policy, robotics, and commercial milestones, produces a fact-dense Chinese briefing (concise Chinese headlines + non-bold lead sentences + 3-day self-dedup), pushes to Feishu, archives to Notion, and seeds the cross-bot daily topic ledger for downstream bots.

---

## Workflow Architecture

```mermaid
flowchart LR
    A["09:00 CST Daily<br/>Stage 1/3 · ai-news fetch"] --> B{"Ran today<br/>or proxy?"}
    B -- "Fail" --> X["SKIP_ALREADY_RAN<br/>/ SKIP_PROXY"]
    B -- "Pass" --> C["Parallel Fetch<br/>TLDR 48h + 6 RSS<br/>(24h; Ars 48h)"]
    C --> D["Filter &amp; Dedup<br/>7d sent_urls + 8-thread<br/>full-text (&lt;= 28)"]
    D -- "0 kept" --> Y["NO_NEWS +<br/>.zero_streak"]
    D -- "&gt; 0" --> E["last_context.txt<br/>=== FETCH_OK ===<br/>-&gt; prompt.md"]
    E --> F["ai-news send<br/>Feishu Card 2.0 + Notion<br/>+ shared topic ledger"]
```

---

## Data Sources & Filtering

| Source | Window | Notes |
| :--- | :--- | :--- |
| **TLDR AI & TLDR Tech** | 48h | Two-hop extraction from newsletter index to original source URLs; strips `(Sponsor)` items |
| **The Verge AI, TechCrunch AI, Wired AI, The Decoder, Ars Technica AI, The Robot Report** | 24h (Ars Technica AI: 48h) | Vertical AI & robotics feeds; 8-thread `fetch_article_text` full-body extraction with RSS summary fallback |

- **Deduplication**: In-batch normalized `url_key()` dedup + 7-day rolling `logs/sent_urls.json`.
- **Source Health**: Counts eligible articles across all feeds before selecting up to 28 in source rotation for full-text extraction. Tracks per-feed consecutive zero-yield days in `logs/.zero_streak.json` and emits `=== SOURCE_ALERT ===` after 3 consecutive empty days.
- **Cross-Bot Handoff**: On successful `send`, writes headlines and URLs into `../shared/logs/daily_topic_ledger.json` so `ai-builder-bot` and `github-hn-bot` do not duplicate identical news.

---

## Output Showcase

| Notion Archive (First-Screen Preview) | Feishu Card 2.0 (First-Screen Preview) |
| :---: | :---: |
| <img src="../docs/assets/screenshots/ai-news-notion-preview.webp" alt="AI Daily News Notion Archive Preview" width="100%"> | <img src="../docs/assets/screenshots/ai-news-feishu-preview.webp" alt="AI Daily News Feishu Card Preview" width="100%"> |

<details>
<summary>View full-length captures (Notion &amp; Feishu)</summary>

| Notion Full Capture | Feishu Full Capture |
| :---: | :---: |
| <img src="../docs/assets/screenshots/ai-news-notion-full.webp" alt="AI Daily News Notion Full Capture" width="100%"> | <img src="../docs/assets/screenshots/ai-news-feishu-full.webp" alt="AI Daily News Feishu Full Capture" width="100%"> |

</details>

---

## CLI Usage

```bash
# 1. Fetch articles and write logs/last_context.txt
python3 run.py ai-news fetch

# 2. (AI Agent drafts logs/report_draft.txt following prompt.md)

# 3. Push to Feishu, archive to Notion, update ledger
python3 run.py ai-news send

# Optional: Force re-run or specify a custom draft file
FORCE_RUN=1 python3 run.py ai-news send --file path/to/draft.txt

# Health check (runs at 10:00 via python3 run.py chain-health)
python3 run.py health ai-news

# Terminal shortcut (reads latest archive/draft; add --fresh to re-draft live)
dbot ai
```

---

## Key Files & Environment Variables

- `daily_report.py` — Deterministic fetch, filter, deliver, and ledger writer
- `prompt.md` — Editorial spec (5-star to 3-star ordering, 30-second overview, ≤28-char Chinese headlines, non-bold lead sentences, 3-day self-dedup, controlled HTML tags)
- **Env Vars**: `FEISHU_WEBHOOK` (required for Feishu delivery; optional under `dbot` / `--local-only`), `FEISHU_SECRET` (optional), `NOTION_ARCHIVE_API_KEY` & `NOTION_ARCHIVE_DATABASE_ID` (optional), `HTTPS_PROXY` (optional).
