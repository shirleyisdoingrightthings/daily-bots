# ⚙️ Shared Runtime, Notion Sync & Automation Layer

> [← Back to Daily Bots Root README](../README.md)

The central shared infrastructure used by all **5 active bots** in `daily-bots`, orchestrated through the single cross-platform CLI [`run.py`](../run.py) (zero shell wrappers—works identically on Windows, macOS, and Linux). Every bot imports this layer dynamically relative to its own script location (`Path(__file__).resolve().parent.parent / "shared"`).

---

## Architecture Overview

```mermaid
flowchart TB
    CLI["run.py (Unified Cross-Platform CLI)<br/>Env Loader (.env / macOS plist) · fetch/send · Health Audit &amp; Level-1 Resend"]

    subgraph PyCore["shared/ Python Core"]
        BU["bot_utils.py<br/>Proxy self-heal · RSS/Fulltext · Cross-Platform Atomic Dedup<br/>Daily Ledger · Feishu 20KB &amp; HMAC Sign · Exa Layer"]
        NA["notion_archive.py<br/>HTML/MD -&gt; Blocks · Idempotent Upsert<br/>Fit-Width Tables · curl Fallback"]
        NR["notion_reconcile.py<br/>Offline archive scanner &amp; backfill"]
    end

    subgraph Specs["shared/scheduled-tasks/ &amp; tests/"]
        SK["3 SKILL.md Agent Orchestration Specs"]
        TS["Offline Unit Test Suite (85+ tests)"]
    end

    CLI --> BU
    CLI --> NR
    BU --> NA
    NR --> NA
    SK -.-> CLI
    TS -.-> PyCore
```

---

## Component Breakdown

| File / Directory | Purpose |
| :--- | :--- |
| **[`../run.py`](../run.py)** | Single cross-platform entrypoint (`fetch`, `send`, `health`, `chain-health`, `reconcile`, `list`). Loads secrets in priority order: shell env → bot-local `.env` → optional macOS LaunchAgent plist (`plistlib`) → `shared/.env` → repo-root `.env`. Replaces 22 legacy `.sh` wrappers. |
| **`bot_utils.py`** | Core shared Python runtime: proxy port/TUN auto-healing, RSS & full-text extraction, 7-day URL deduplication (`sent_urls.json`), cross-platform atomic JSON writes (`fcntl` / Windows `msvcrt` fallback), multi-day cross-bot `daily_topic_ledger.json`, controlled HTML sanitization, Feishu Card 2.0 ~20KB balanced pagination + `FEISHU_SECRET` HMAC-SHA256 signing, Exa verification helpers, structured logging (`run.log` + `run.jsonl`), and source zero-streak tracking. |
| **`notion_archive.py`** | Converts Feishu/HTML drafts into structured Notion blocks (including 2-column KPI tables with `fit-page-width` sizing and collapsible GitHub recurring toggles), performs idempotent in-place upserts by `(Date, Source, Type)` preserving URLs and comments, handles HTTP 429 `Retry-After`, and transparently falls back to `curl` on LibreSSL EOF errors. |
| **`notion_reconcile.py`** | Scans local `*/logs/archive/` drafts against `run.jsonl` to find and backfill any reports whose Notion sync previously failed (`--dry-run` supported). |
| **[`scheduled-tasks/`](./scheduled-tasks/README.md)** | Version-controlled `SKILL.md` agent scheduling specs for all 3 chronological pipelines covering all 5 active bots. |
| **`tests/`** | Fully offline `unittest` suite (`test_ai_daily_pipeline.py`, `test_github_hn_bot.py`, `test_a_share_bot.py`, `test_exa_enrichment.py`, `test_notion_archive.py`, `test_notion_reconcile.py`, `test_date_and_type_alignment.py`). |

---

## Common Operations

```bash
# List all 5 active bots and their schedules
python3 run.py list

# Run the full offline test suite
python3 -m unittest discover -s shared/tests -v

# Audit locally archived drafts needing Notion sync (dry-run)
python3 run.py reconcile --dry-run

# Backfill failed Notion archives
python3 run.py reconcile

# Run sequential health check for the 09:00 AI 3-in-1 pipeline
python3 run.py chain-health
```
