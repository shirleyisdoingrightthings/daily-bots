# ⚙️ Shared Runtime, Notion Sync & Automation Layer

> [← Back to Daily Bots Root README](../README.md)

The central shared infrastructure used by all **5 active bots** in `daily-bots`, orchestrated through the single cross-platform CLI [`run.py`](../run.py) (zero shell wrappers—works identically on Windows, macOS, and Linux). Every bot imports this layer dynamically relative to its own script location (`Path(__file__).resolve().parent.parent / "shared"`).

---

## Architecture Overview

```mermaid
flowchart LR
    CLI["run.py / dbot CLI<br/>status · doctor · fetch<br/>render · send · reconcile"] --> REG["bot_registry.py &amp; env_loader.py<br/>5-Bot Metadata · .env / Plist"]
    Specs["scheduled-tasks/ (4 SKILL.md)<br/>tests/ (271 Python + 5 JS)"] -.-> PyCore
    subgraph PyCore["shared/ Python Core"]
        direction LR
        BU["bot_utils.py -&gt; _bot_core/<br/>network · runtime · ledger · feishu<br/>delivery · progress · terminal · exa"]
        NA["notion_archive.py -&gt; _notion/<br/>client · blocks · tables · summary"]
        QU["quant_utils.py &amp; market_holidays.py<br/>RSI · %B · HV20/60 · Hints · Holidays"]
        NR["notion_reconcile.py<br/>Offline Backfill · report_prefixes.py"]
    end
    CLI --> BU
    CLI --> NR
    BU --> NA
    NR --> NA
```

---

## Component Breakdown

| File / Directory | Purpose |
| :--- | :--- |
| **[`../run.py`](../run.py)** | Single cross-platform entrypoint (`dbot` terminal shortcuts, `demo`, `status`, `doctor [--online]`, `fetch`, `raw-fetch`, `render`, `prefetch`, `draft`, `auto`, `send [--async-notion] [--local-only] [--stdout]`, `health`, `chain-health`, `reconcile`, `prune-logs`, `list`). Delegates bot lookup to `bot_registry.py` and secret loading to `env_loader.py`. Replaces 22 legacy `.sh` wrappers. |
| **`bot_registry.py`** | Single source of truth for the 5 active bots' metadata, CLI aliases, schedule windows, Notion source mapping (`BOTS`, `BOT_SPECS`, `BOT_ALIASES`, `AI_CHAIN_ORDER`), and `run.jsonl` parsing (`load_jsonl_rows`). Shared by `run.py` and `notion_reconcile.py`. |
| **`env_loader.py`** | Unified `.env` and macOS LaunchAgent plist (`plistlib`) environment loader (`parse_dotenv`, `load_plist_env`, `build_bot_env`, `read_env_value`) enforcing precedence: shell env → bot-local `.env` → optional macOS plist → `shared/.env` → repo-root `.env`. |
| **`bot_utils.py` + `_bot_core/`** | Backward-compatible facade (`bot_utils.py`) delegating to focused modules under `_bot_core/`: `network.py` (proxy auto-healing, bounded 5MB-capped RSS fetches & full-text extraction), `runtime.py` (atomic JSON writes via `fcntl`/`msvcrt`, retries, logging, secret redaction, 15d log / 7d archive rolling pruning), `ledger.py` (7-day `sent_urls.json` & multi-day `daily_topic_ledger.json`), `feishu.py` (HTML sanitization, Card 2.0 ~20KB pagination, HMAC-SHA256 signing), `delivery.py` & `delivery_state.py` (freshness gate, Feishu + Notion `--local-only` orchestration, shared `finalize_notion_and_log`, per-card `in_flight` state tracking & interrupted-delivery recovery), `raw_cache.py` (prefetch snapshot storage for `<50ms` `render`), `progress.py` (retro hurdle progress animation, stage timings & exact/estimated token formatting), `terminal.py` (ANSI/OSC 8 terminal rendering, section filters, same-day `mtime` archive/draft resolution, holiday short-circuiting, tiered `BOT_AGENT_CMD`/`BOT_AGENT_CMD_COMPOSITE`/REST JSON usage drafting, status table & `doctor`), `web_urls.py` (URL validation & safe boundary helpers), `exa.py` & `exa_agent.py` (two-stage finance search, paywall enrichment, 3-state catalyst verification & `output.grounding` filtering). |
| **`notion_archive.py` + `_notion/`** | Backward-compatible facade + CLI (`notion_archive.py`) delegating to `_notion/`: `blocks.py` (HTML/MD → Notion blocks & collapsible GitHub H3 toggles), `rich_text.py` (inline formatting & CJK spacing), `tables.py` (2-column KPI tables with `fit-page-width` sizing), `summary.py` (clean titles & 30-second briefs), and `client.py` (idempotent `(Date, Source, Type)` upsert, HTTP 429 `Retry-After`, transparent `curl` fallback on LibreSSL EOF). |
| **`quant_utils.py`** | Shared quantitative finance helpers used by `us stock bot` and `a-share-bot`: Wilder `RSI(14)`, 20-day Bollinger `%B(20,2)`, annualized `HV20`/`HV60` + vol-regime ratio (`format_vol_regime`), Tencent &amp; CLS daily K-line fetchers (`fetch_gtimg_kline_bars` &amp; `fetch_cls_kline_bars`), deterministic US/A-share regime hints, shared signal/focus extraction (`extract_signal_and_focus`), `T+1`/`T+5` signal calibration, and 60-day rolling `market_memory.json` helpers (displaying the last 5 trading days). |
| **`market_holidays.py` & `report_prefixes.py`** | Shared NYSE/China holiday sets (`NYSE_HOLIDAYS`, `CN_HOLIDAYS`), coverage-boundary & projected-year warnings (`holiday_coverage_warnings`), and canonical section/metric label constants shared by Notion block/table formatting. |
| **`samples/`** | Built-in sanitized Chinese sample fixtures (`ai.txt`, `x.txt`, `gh-hn.txt`, `us.txt`, `cn-pre.txt`, `cn-close.txt`) powering zero-config `dbot demo [channel]` previews. |
| **`notion_reconcile.py`** | Scans local `*/logs/archive/` drafts against `run.jsonl` to find and backfill any reports whose Notion sync previously failed (`--dry-run` and `--force` supported). |
| **`check_repo_hygiene.py`** | CI and pre-push hygiene gate checking tracked Markdown relative links, zero personal paths or real secrets, AST syntax, and zero LLM SDK imports across deterministic bots and `shared/`. |
| **[`scheduled-tasks/`](./scheduled-tasks/README.md)** | Version-controlled `SKILL.md` agent scheduling specs for all 3 chronological pipelines covering all 5 active bots plus 1 weekly independent Reviewer maintenance audit. |
| **`tests/`** | Fully offline test suite (**271 Python tests** across 17 test modules + **5 Node.js dashboard tests** in `dashboard.test.cjs`: `test_a_share_bot.py`, `test_ai_daily_pipeline.py`, `test_date_and_type_alignment.py`, `test_delivery_recovery.py`, `test_dx_headless_tz.py`, `test_exa_enrichment.py`, `test_fetch_characterization_ai.py`, `test_fetch_characterization_markets.py`, `test_github_hn_bot.py`, `test_log_retention.py`, `test_notion_archive.py`, `test_notion_reconcile.py`, `test_pipeline_prefetch.py`, `test_rendering_boundaries.py`, `test_stock_report_early_skip.py`, `test_terminal_cli.py`, `test_web_boundaries.py`). |

---

## Key Engineering Highlights

- **Fast Concurrent Prefetch & Bounded Parallelism**: `run.py prefetch <chain>` overlaps downstream network scraping with Stage 1 drafting, while all 5 bots parallelize RSS/API/article calls with bounded hard timeouts (`parallel_map`), 5MB-capped streaming RSS fetches, cached proxy probes, and thread-local pooled HTTP sessions—persisting snapshots via atomic `os.replace` writes and short-circuiting holidays cleanly with zero wasted tokens.
- **Strict Cross-Bot Dedup Without Races**: Atomic file locking (`fcntl.flock` on POSIX / `msvcrt.locking` on Windows) + `os.replace` on `daily_topic_ledger.json` (covering all news bots including `us stock bot`) with normalized URL keys (`x.com`/`twitter.com`, HN `?id=`).
- **Freshness & Secret-Redaction Send Gates**: Blocks stale drafts via mtime/date/bot-identity checks and scrubs webhook tokens, proxy credentials, and API keys from error logs and `curl -K -` stdin config before writing.
- **Resilient Feishu Card 2.0 Delivery**: Whitelisted HTML (`<b>`, `<a href>`), optional per-webhook `FEISHU_SECRET` / `FEISHU_SECRET_CN` HMAC-SHA256 signing, balanced auto-pagination under Feishu's ~20KB card limit, rate-limit (`11232`/`9499`) retry backoff, and `pending_messages.json` failed-payload snapshots for recovery.
- **Idempotent Notion Knowledge Base & Non-Blocking Sync**: Upserts in place by `(Date, Source, Type)` with POST retry ambiguity guards, parallelizes rate-limited old-block deletes (`_TokenBucket`), auto-fits 2-column market tables, embeds collapsible interactive charts for US & A-Share pages, folds recurring GitHub repos into H3 toggles, supports background `--async-notion` offloading, and includes `shared/notion_reconcile.py` for offline backfill.
- **Modular Runtime & Anti-Hallucination Exa Verification**: Clean shared facades (`shared/_bot_core/`, `shared/_notion/`, `quant_utils.py`, `env_loader.py`, `bot_registry.py`) with explicit `BOT_TZ` clock handling (default `Asia/Shanghai`, safe on UTC servers) alongside split market modules (`a-share-bot/cn_*.py`, `us stock bot/us_*.py`) backed by **271 offline Python tests + 5 JS dashboard tests**, `shared/check_repo_hygiene.py`, and Python `3.9 / 3.11 / 3.12 / 3.13` (`ubuntu-latest` + `windows-latest` + `macos-latest`) + Ruff CI checks; optional Exa verification (`confirmed` / `absent` / `cannot_verify`) guards uncovered stock movers.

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

# Check tiered API config & optional connectivity (never prints secrets)
python3 run.py doctor --online

# Preview log/archive retention cleanup (>15d logs, >7d archives)
python3 run.py prune-logs --dry-run
```
