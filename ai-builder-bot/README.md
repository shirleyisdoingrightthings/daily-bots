# 🔥 X 热点 & AI Builder Bot

> [← Back to Daily Bots Root README](../README.md)

**Stage 2 of 3 in the daily `09:00 CST` AI intelligence pipeline (`🔥 X 热点 & AI Builder`).** Monitors a curated public X List of frontier lab leaders, researchers, and frontline builders via **`twitterapi.io`** (zero browser automation, zero account-ban risk) using **Hacker News–style high-like & high-reply discussion scoring**, concurrently fetches ad-filtered Relevance top replies (`/twitter/tweet/replies/v2`, capping author self-replies at 1), expands X Articles and external engineering blogs, suppresses `ICYMI`/`Resurfacing`/repeat-URL reposts, and publishes unified X hotspot + builder discussion briefings.

---

## Workflow Architecture

```mermaid
flowchart TD
    A["Trigger: Daily 09:00 CST<br/>(Stage 2/3 · After AI Daily News)"] --> B["python3 run.py ai-builder fetch<br/>builder_report.py --mode fetch"]
    B --> C["Load Stage 1 daily_topic_ledger.json<br/>+ 7-day sent_urls.json + 5-day self headlines"]
    C --> D["twitterapi.io /twitter/list/tweets<br/>24h window · 4-Stage Low-Noise Diversity Funnel<br/>Cap per builder: PER_BUILDER_CAP=2 · Top-40 Pool"]
    D --> E["Deep Content Enrichment<br/>1. Ad-filtered /twitter/tweet/replies/v2 (author self-reply <= 1)<br/>2. /twitter/article + concurrent fetch_article_text"]
    E --> F{"Kept tweets &gt; 0?"}
    F -- "No" --> Y["Emit === NO_TWEETS ==="]
    F -- "Yes" --> G["Write logs/last_context.txt<br/>Emit === FETCH_OK ==="]
    G --> H["AI Agent Drafts 5-7 HN-Style Threads<br/>Title links main tweet + Top Replies + ⚡ Radar<br/>-&gt; logs/report_draft.txt"]
    H --> I["python3 run.py ai-builder send<br/>bot_utils.send_x_linked_report"]
    I --> J["Validate x.com status link gate<br/>-&gt; Feishu Card 2.0 + Notion (🔥 X 热点 &amp; AI Builder)<br/>-&gt; Update sent_urls &amp; daily_topic_ledger"]
```

---

## Data Pipeline & Enrichment

- **Primary Source**: `https://api.twitterapi.io/twitter/list/tweets` querying your public `X_LIST_ID` (no X cookies or headless browsers).
- **4-Stage Low-Noise Diversity Funnel & Scoring**:
  - Ranks posts by `likes + replies×12 + retweets×3 + quotes×8` (+180 for X Articles; 0.25x penalty on `ICYMI`/reposted external URLs).
  - Applies a 4-stage funnel before context formatting: (1) drops empty quote-tweets/short cheerleading chatter while exempting links, X Articles, and dense CJK posts; (2) collapses same-author self-quotes / duplicate episode links and caps cross-author quotes of the same target URL at 2; (3) caps each builder at `BUILDER_PER_ACCOUNT_CAP=2` tweets per run; (4) selects up to `BUILDER_MAX_CONTEXT_TWEETS=40` context entries and 12 reply-fetch candidates breadth-first (guaranteeing 1 non-stale post per active builder before allocating 2nd slots), deduplicated against `daily_topic_ledger.json` + 7-day `logs/sent_urls.json`.
  - Concurrently fetches ad-filtered Relevance top replies via `/twitter/tweet/replies/v2` (requires `isReply` & matching `conversationId`, caps author self-replies at 1 so external community voices always surface).
- **Full-Text Enrichment**:
  - Automatically detects X Articles and fetches complete article bodies via `/twitter/article`.
  - Concurrently fetches external engineering blog posts / docs referenced in tweets via `shared/bot_utils.fetch_article_text`.

---

## Output Showcase

| Notion Archive (First-Screen Preview) | Feishu Card 2.0 (First-Screen Preview) |
| :---: | :---: |
| <img src="../docs/assets/screenshots/ai-builder-notion-preview.webp" alt="X Hotspots & AI Builder Notion Archive Preview" width="100%"> | <img src="../docs/assets/screenshots/ai-builder-feishu-preview.webp" alt="X Hotspots & AI Builder Feishu Card Preview" width="100%"> |

<details>
<summary>View full-length captures (Notion &amp; Feishu)</summary>

| Notion Full Capture | Feishu Full Capture |
| :---: | :---: |
| <img src="../docs/assets/screenshots/ai-builder-notion-full.webp" alt="X Hotspots & AI Builder Notion Full Capture" width="100%"> | <img src="../docs/assets/screenshots/ai-builder-feishu-full.webp" alt="X Hotspots & AI Builder Feishu Full Capture" width="100%"> |

</details>

---

## CLI Usage

```bash
# Read-only connectivity test (verifies TWITTERAPI_IO_KEY & X_LIST_ID without touching logs)
python3 run.py ai-builder test-list

# 1. Fetch past 24h tweets + top replies + X Articles + external blog excerpts
python3 run.py ai-builder fetch

# 2. (AI Agent drafts logs/report_draft.txt following prompt.md)

# 3. Push to Feishu, archive to Notion, record dedup ledger
python3 run.py ai-builder send

# Archive an existing draft to Notion & update dedup without re-sending Feishu
python3 run.py ai-builder archive-only

# Health check (runs at 10:00 via python3 run.py chain-health)
python3 run.py health ai-builder

# Terminal shortcut (alias: dbot builder; add --raw or --fresh)
dbot x
```

---

## Key Files & Environment Variables

- `builder_report.py` — `twitterapi.io` client, HN-style heat ranking, ad-filtered replies, X Article & external blog enrichment, CLI (`fetch` / `send` / `test-list` / `archive-only`)
- `prompt.md` — Editorial spec (HN-style high-like/high-reply threads, title links directly to primary tweet, comment debates + optional `⚡ 短讯雷达`)
- **Required Env Vars**: `TWITTERAPI_IO_KEY`, `X_LIST_ID`, `FEISHU_WEBHOOK`
- **Optional Env Vars**: `BUILDER_WINDOW_H` (`24`), `BUILDER_PER_ACCOUNT_CAP` (`2`), `BUILDER_MAX_CONTEXT_TWEETS` (`40`), `BUILDER_LIST_SCAN_LIMIT` (`300`), `BUILDER_INCLUDE_REPLIES` (`0`), `FEISHU_SECRET`, `NOTION_ARCHIVE_API_KEY`, `NOTION_ARCHIVE_DATABASE_ID`, `HTTPS_PROXY`.
