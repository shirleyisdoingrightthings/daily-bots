# 🐙 GitHub Trending & Hacker News Bot

> [← Back to Daily Bots Root README](../README.md)

**Stage 3 of 3 in the daily `09:00 CST` `ai-daily` sequential pipeline.** Pairs **GitHub Trending** (full-page fresh-first discovery + Python/TypeScript fallback + compact recurring `heading_3` toggle; Sunday Weekly mode with "Sustained Trend" spotlight) with **Hacker News Top 8** (parallel Firebase `top`/`best` + Algolia 36h/frontpage scores + reply-weighted top comments rendered in a clean prose layout), reading Stages 1–2 `daily_topic_ledger.json` with zero wake-up race and recording only actually published URLs in `seen_history.json`.

---

## Workflow Architecture

```mermaid
flowchart TD
    A["Trigger: Daily 09:00 CST (Stage 3/3)<br/>Mon-Sat: daily | Sun: weekly"] --> B["python3 run.py github-hn fetch [daily|weekly]<br/>github_hn_report.py --mode fetch"]
    B --> C["Parallel Fetch (sources.py)<br/>1. GitHub Trending full-page fresh-first + Python/TS fallback + README<br/>2. HN Firebase top/best + Algolia 36h (pool up to 12)<br/>+ external article bodies + Firebase/Algolia top 5 comments"]
    C --> D["Cross-Day &amp; Cross-Bot Tagging<br/>1. 30-day seen_history.json (marks 🆕 vs 🔁 MM月DD日)<br/>2. 4-day shared/logs/daily_topic_ledger.json (marks overlap)"]
    D --> E{"Mode?"}
    E -- "Mon-Sat (daily)" --> F1["Emit === FETCH_OK ===<br/>Draft via prompt.md"]
    E -- "Sunday (weekly)" --> F2["Emit === WEEKLY_OK ===<br/>Draft via prompt_weekly.md"]
    F1 & F2 --> G["Save logs/report_draft.txt"]
    G --> H["python3 run.py github-hn send [daily|weekly]"]
    H --> I["Feishu Card 2.0 + Notion (🐙 GitHub &amp; HN)<br/>Report Type: 日报 (daily) / 周盘点 (weekly)<br/>+ Record ONLY published URLs in seen_history.json"]
```

---

## Data Sources & Deduplication

1. **GitHub Trending (`sources.py`)**:
   - Scrapes the full `https://github.com/trending?since=daily` page (or `weekly` on Sundays) to prioritize brand-new repos first (with Python/TypeScript fallback) and folds repeat winners into a compact Notion `heading_3` toggle (`is_toggleable: true`).
   - Concurrently downloads `raw.githubusercontent.com/<owner>/<repo>/HEAD/README.md`, strips badge clutter and HTML noise, and feeds clean architectural summaries to the drafting prompt.
2. **Hacker News (`sources.py`)**:
   - Combines Firebase `topstories` + `beststories` with Algolia 36h / `front_page` signals into a candidate pool of up to 12 stories (top 8 published + 4 backfill candidates).
   - Extracts linked article text via `shared/bot_utils.fetch_article_text` and top 5 high-signal discussion comments via official Firebase `item/{oid}` + concurrent `kids` fetch (falling back to Algolia flat comment search / full item tree so multi-MB discussions never silently time out).
   - Editorial layout uses direct Chinese headlines (`≤28` chars), strips legacy `Original:` / `Best`·`Top` / vote-count metadata lines and comment counts, merges post summary + concrete pro/con comment takeaways into 1–2 natural prose paragraphs with a count-free inline `<a href="...">HN 讨论</a>` link, and bans generic "see comments" filler.
3. **30-Day Memory & 4-Day Cross-Bot Ledger Alignment**:
   - Records ONLY actually published repo URLs and HN `item?id=` keys in `logs/seen_history.json` (30-day rolling window) so recurring items are labeled with their first-seen date (`🔁 见 MM月DD日 推送`) and collapsed cleanly.
   - Reads the past 4 days of `shared/logs/daily_topic_ledger.json` written by Stages 1–2 so overlapping HN stories are automatically swapped out from the `#9–#12` backfill pool.

---

## Output Showcase

| Notion Archive (First-Screen Preview) | Feishu Card 2.0 (First-Screen Preview) |
| :---: | :---: |
| <img src="../docs/assets/screenshots/github-hn-notion-preview.webp" alt="GitHub & HN Notion Archive Preview" width="100%"> | <img src="../docs/assets/screenshots/github-hn-feishu-preview.webp" alt="GitHub & HN Feishu Card Preview" width="100%"> |

<details>
<summary>View full-length captures (Notion &amp; Feishu)</summary>

| Notion Full Capture | Feishu Full Capture |
| :---: | :---: |
| <img src="../docs/assets/screenshots/github-hn-notion-full.webp" alt="GitHub & HN Notion Full Capture" width="100%"> | <img src="../docs/assets/screenshots/github-hn-feishu-full.webp" alt="GitHub & HN Feishu Full Capture" width="100%"> |

</details>

---

## CLI Usage

```bash
# Auto-detect daily (Mon-Sat) vs weekly (Sun)
python3 run.py github-hn fetch
python3 run.py github-hn send

# Explicitly override mode
FORCE_RUN=1 python3 run.py github-hn fetch weekly
FORCE_RUN=1 python3 run.py github-hn send weekly

# Health check (runs at 10:00 via python3 run.py chain-health)
python3 run.py health github-hn

# Terminal shortcuts (combined or split; add --all for recurring repos)
dbot gh-hn  # or: dbot gh [--all] / dbot hn
```

---

## Key Files & Environment Variables

- `sources.py` — GitHub Trending scraper, README fetcher, HN Firebase + Algolia aggregator, comment extractor
- `github_hn_report.py` — History tagging, ledger cross-check, Feishu push, and Notion archiving (`日报` / `周盘点`)
- `prompt.md` / `prompt_weekly.md` — Plain-language editorial templates (GitHub: scene label inside repo title parentheses, merged single-paragraph explanation + Build takeaway, no `适用建议` bar, recurring H3 toggle; HN: direct `≤28`-char headline + 1–2 prose paragraphs weaving in concrete `@handle` discussions and count-free inline `<a href="...">HN 讨论</a>` link)
- **Env Vars**: `FEISHU_WEBHOOK` (required), `NOTION_ARCHIVE_API_KEY` & `NOTION_ARCHIVE_DATABASE_ID` (optional), `HTTPS_PROXY` (optional).
