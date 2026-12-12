# Daily Bots — Setup, Environment & Operations Reference

> [← Back to Daily Bots README](../README.md) · [简体中文主页](../README.zh-CN.md)

This reference holds the full setup checklist, Notion database schema, environment variable definitions, custom LLM adapter example, and testing/operations commands linked from the root README.

---

## Agent-Guided Setup

When onboarding a builder from this repository URL, an AI coding agent (Antigravity, Claude Code, Codex, Cursor, or Gemini CLI) should read [`.env.example`](../.env.example), [`AGENTS.md`](../AGENTS.md), and this guide, then walk through these steps:

1. **Bootstrap local config**: Copy `.env.example` to `.env` at the repository root (or create per-bot `<bot>/.env` files to route different bots to separate Feishu group chats; bot-local `.env` overrides the root `.env`).
2. **Collect Feishu webhooks & signing secrets**: Prompt for `FEISHU_WEBHOOK`. If enabling `a-share-bot`, require a dedicated `FEISHU_WEBHOOK_CN` (it never falls back to `FEISHU_WEBHOOK`). Offer optional `FEISHU_SECRET` / `FEISHU_SECRET_CN` for HMAC-SHA256 webhook signing.
3. **Configure X List source (if enabling `ai-builder`)**: Prompt for a paid [twitterapi.io](https://twitterapi.io/) API key (`TWITTERAPI_IO_KEY`) and a public X List ID (`X_LIST_ID` or full `https://x.com/i/lists/<id>` URL). Note that the other 4 bots rely strictly on free public data sources.
4. **Configure optional Notion archiving**: If enabling Notion sync, guide the user to create a Notion Internal Integration, share the target database with it, set `NOTION_ARCHIVE_API_KEY` and `NOTION_ARCHIVE_DATABASE_ID`, and verify that all 6 properties in the [Notion Database Schema](#notion-database-schema) match exactly.
5. **Optional charts, watchlists, Exa, proxy & schedulers**:
   - Interactive Notion chart toggles: set `US_STOCK_NOTION_EMBED_URL` (`./tv-dashboard.html`) and/or `A_SHARE_NOTION_EMBED_URL` (`./cn-dashboard.html`).
   - Private US AI watchlist: copy [`../us stock bot/watchlist.example.json`](../us%20stock%20bot/watchlist.example.json) to `us stock bot/watchlist.json` (git-ignored) or set `WATCHLIST_FILE`.
   - Selective stock catalyst verification: set `EXA_API_KEY` and `ENABLE_EXA_ENRICH=1` (`EXA_AGENT_EFFORT=high`).
   - Network proxy: set `HTTP_PROXY` / `HTTPS_PROXY` if outbound access to GitHub, X, or US feeds requires a local proxy.
   - Scheduler wiring: point `SKILL.md`-compatible schedulers at [`../shared/scheduled-tasks/README.md`](../shared/scheduled-tasks/README.md) (on macOS, optional plist template: [`./launchd-env.plist.example`](./launchd-env.plist.example)).

---

## Notion Database Schema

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

## Environment Variables

| Variable | Used By | Description |
| :--- | :--- | :--- |
| `FEISHU_WEBHOOK` / `FEISHU_WEBHOOK_CN` | All bots / A-Share | Feishu (Lark) custom bot webhook URL (`FEISHU_WEBHOOK_CN` is required for `a-share-bot`, no fallback) |
| `FEISHU_SECRET` / `FEISHU_SECRET_CN` | Optional (All / A-Share) | Feishu webhook HMAC-SHA256 signing secret (automatically signs `timestamp` + `sign` per webhook) |
| `FEISHU_UNCERTAIN_ACTION` | Optional (All / recovery) | Single-run resolution for an unconfirmed Feishu card (`report:2:confirmed` or `report:2:retry`, see below) |
| `TWITTERAPI_IO_KEY` | X Hotspots & AI Builder | Paid API key from [twitterapi.io](https://twitterapi.io/) for public X List fetching |
| `X_LIST_ID` | X Hotspots & AI Builder | Numeric X List ID or full `https://x.com/i/lists/<id>` URL |
| `BUILDER_WINDOW_H` / `BUILDER_PER_ACCOUNT_CAP` / `BUILDER_MAX_CONTEXT_TWEETS` / `BUILDER_LIST_SCAN_LIMIT` / `BUILDER_INCLUDE_REPLIES` / `BUILDER_REPLY_THREADS` / `BUILDER_MIN_REPLIES_FOR_COMMENTS` | Optional (X Hotspots) | Tune X List lookback hours (`24`), per-builder cap (`2`), context pool size (`40`), scan limit (`300`), author reply inclusion (`0`), deep-reply thread quota (`12`), and min replies threshold (`5`) |
| `NOTION_ARCHIVE_API_KEY` | Optional (all bots) | Notion Internal Integration token for daily archiving |
| `NOTION_ARCHIVE_DATABASE_ID` | Optional (all bots) | Target Notion database ID (see 6-property schema above) |
| `BOT_ASYNC_NOTION` | Optional (all bots) | Set `1` (or pass `--async-notion` to `run.py <bot> send`) to run Notion sync in background after Feishu delivery. Each worker records its result in `logs/run.jsonl`. Use `run.py reconcile --only-failed` for failures or attempts still unconfirmed after 30 minutes |
| `US_STOCK_NOTION_EMBED_URL` | Optional (US Stock) | Hosted `docs/tv-dashboard.html` URL auto-embedded in a collapsed Toggle under US H1 |
| `A_SHARE_NOTION_EMBED_URL` | Optional (A-Share) | Hosted `docs/cn-dashboard.html` URL auto-embedded in a collapsed Toggle under A-Share H1 |
| `WATCHLIST_FILE` | Optional (US Stock) | Custom path to private stratified `watchlist.json` |
| `EXA_API_KEY` / `ENABLE_EXA_ENRICH` | Optional (Stock bots) | Set `ENABLE_EXA_ENRICH=1` to verify uncovered stock catalysts via Exa |
| `EXA_AGENT_EFFORT` | Optional (Exa) | Fixed effort tier: `minimal` / `low` / `medium` / `high` (default) |
| `COINGECKO_API_KEY` | Optional (US Stock) | Optional CoinGecko Demo key for crypto quote requests |
| `HTTP_PROXY` / `HTTPS_PROXY` | Optional (all bots) | Local proxy URL if direct outbound access is restricted |
| `PROXY_CANDIDATES` | Optional (all bots) | Comma-separated local fallback proxy ports probed when `HTTP_PROXY`/`HTTPS_PROXY` is unreachable (empty by default; unreachable proxy falls back directly to no-proxy) |
| `BOT_TZ` | Optional (all bots) | Business timezone for schedule windows, market holiday checks, and archive dates (default: `Asia/Shanghai`; supports IANA names or fixed offsets like `UTC+8`, ensuring identical behavior on UTC Linux VPS/NAS hosts) |
| `BOT_RUN_SOURCE` | Optional (all bots) | Run source tag recorded in `logs/run.jsonl` (default: `agent`; `run.py auto` automatically sets `auto`) |
| `BOT_LOG_RETENTION_DAYS` | Optional (all bots) | Rolling retention days for `run.log` and `run.jsonl` (default: `15`) |
| `BOT_ARCHIVE_RETENTION_DAYS` | Optional (all bots) | Rolling retention days for `logs/archive/*.txt` (default: `7`) |
| `BOT_AGENT_CMD` | Optional (`dbot --fresh`, `run.py draft/auto`) | Local agent CLI command for single-view or headless drafting via stdin (`"claude -p --output-format json"`, `"codex exec"`, `'gemini -p "Follow the instructions from stdin" --output-format json'`) or `{prompt}` placeholder (`"agy --disable-slash-commands --output-format json -p {prompt}"`) |
| `BOT_AGENT_CMD_COMPOSITE` | Optional (`dbot --fresh`, `run.py auto --composite`) | Optional Agent CLI override for composite views (`dbot ai-daily`, `dbot market`, `dbot today`) or `--composite` headless runs |
| `BOT_NO_ANIM` | Optional (`dbot`) | Set `1` to disable animated terminal hurdle progress and emit only a one-line timing/token summary |
| `BOT_DRAFT_TIMEOUT` | Optional (`dbot --fresh`, `run.py draft/auto`) | Subprocess/REST timeout in seconds for on-demand and headless drafting (default `300`, clamped to `30–900`) |
| `BOT_LLM_API_KEY` | Optional (`dbot --fresh`, `run.py draft/auto`) | Direct REST API key (OpenAI-compatible or Gemini) when not using `BOT_AGENT_CMD` |
| `BOT_LLM_BASE_URL` / `BOT_LLM_MODEL` / `BOT_LLM_MODEL_COMPOSITE` / `BOT_LLM_PROVIDER` | Optional (`dbot --fresh`, `run.py draft/auto`) | Endpoint override, single-view model (`gpt-4.1-mini` / `gemini-2.5-flash`), optional composite-view model override, or explicit `gemini` provider |
| `BOT_LOCAL_ONLY` | Optional (all bots) | Set `1` (or pass `--local-only` to `run.py <bot> send`) to skip Feishu and save/archive locally |
| `DAILY_BOTS_HOME` | Optional (`dbot`) | Explicit path to repository root when running installed `dbot` outside the repo directory |
| `BOT_PYTHON` | Optional (all bots) | Absolute path to the Python interpreter used by `run.py` subprocesses and `--async-notion` workers |
| `BOT_PLIST_PREFIX` | Optional (macOS only) | Prefix for `~/Library/LaunchAgents/<prefix>.<bot-id>.plist` |

---

## Terminal CLI Setup

`python3 -m pip install -e .` registers `dbot` permanently across terminal sessions, and `python3 -m pip uninstall -y daily-bots` removes it completely while keeping the repository and local `logs/` archives intact. Editable (`-e`) source-tree installation only — non-editable wheel builds are intentionally unsupported because the bots resolve sibling directories relative to the repository root.

- **Zero-install permanent aliases** (if you skip `pip install -e .`):
  - **macOS / Linux (`zsh` / `bash`)**: append `alias dbot='python3 /path/to/daily-bots/run.py'` to `~/.zshrc` (or `~/.bashrc`), then run `source ~/.zshrc`. Remove the line and run `unalias dbot` to revert.
  - **Windows (PowerShell)**: add `function dbot { python C:\path\to\daily-bots\run.py @args }` to `$PROFILE`.
- **Multiple Python versions / PEP 668 / `$PATH`**: always install and execute `dbot` using the same `python3` (or inside a `.venv`). If `dbot` prints `command not found`, add `python3 -m site --user-base`/bin to your `$PATH`.
- **Configuring `BOT_AGENT_CMD` & progress telemetry for `dbot <cmd> --fresh`**:
  - **Stdin-based CLIs**: `BOT_AGENT_CMD="claude -p --output-format json"`, `BOT_AGENT_CMD="codex exec"`, or `BOT_AGENT_CMD='gemini -p "Follow the instructions from stdin" --output-format json'`.
  - **Argument-based CLIs (such as `agy`)**: include `{prompt}` so `run.py` passes the prompt+context argument directly instead of via stdin: `BOT_AGENT_CMD="agy --disable-slash-commands --output-format json -p {prompt}"`.
  - **Tiered model routing (`single` vs `composite`)**: Optionally set `BOT_AGENT_CMD_COMPOSITE` (or `BOT_LLM_MODEL_COMPOSITE` for REST) to route composite commands (`dbot ai-daily`, `dbot market`, `dbot today`) to a stronger orchestrating model while keeping fast single-channel runs (`dbot us`, `dbot cn`, `dbot ai`, etc.) on `BOT_AGENT_CMD`.
  - Using `--output-format json` lets `dbot` surface exact `input`/`output`/`thinking`/`cache` token counts alongside stage timings and the retro hurdle progress bar; plain-text CLIs automatically fall back to `~` token estimates (`BOT_NO_ANIM=1` or `--plain` disables live animation).

---

## Headless Cron Deployment

To run unattended pipelines on a standard Linux VPS, NAS, or macOS machine without an Agent `SKILL.md` scheduler, configure either `BOT_AGENT_CMD` or `BOT_LLM_API_KEY` in `.env`, then schedule `python3 run.py auto <target>` with explicit `BOT_TZ=Asia/Shanghai` (preventing session/date drift on UTC hosts):

```cron
# Ensure cron fires in Beijing time (if your cron daemon does not support CRON_TZ,
# convert the hours below to UTC: 01:00, 01:05, 08:15, 02:00, 03:00, 09:15)
CRON_TZ=Asia/Shanghai
BOT_TZ=Asia/Shanghai

# 09:00 AI 3-in-1 chain (prefetch -> Stage 1 draft+send -> Stage 2/3 render+draft+send)
0 9 * * * cd /path/to/daily-bots && /usr/bin/python3 run.py auto ai-daily --async-notion >> /tmp/daily-bots-ai.log 2>&1

# 09:05 Morning Market chain (Tue-Sat US Stock + Mon-Fri A-Share Premarket; holidays auto-skip)
5 9 * * 1-6 cd /path/to/daily-bots && /usr/bin/python3 run.py auto morning-catchup --async-notion >> /tmp/daily-bots-morning.log 2>&1

# 16:15 China A-Share Close review (Mon-Fri)
15 16 * * 1-5 cd /path/to/daily-bots && /usr/bin/python3 run.py auto a-share close --async-notion >> /tmp/daily-bots-cn-close.log 2>&1

# Optional Level-1 health checks & Notion backfill
0 10 * * * cd /path/to/daily-bots && /usr/bin/python3 run.py chain-health >> /tmp/daily-bots-health.log 2>&1
15 17 * * 1-5 cd /path/to/daily-bots && /usr/bin/python3 run.py health a-share --session close >> /tmp/daily-bots-health.log 2>&1
```

- **Local-only cron archiving**: append `--local-only` instead of configuring Feishu webhooks to build fresh daily local archives ready for instant `dbot <cmd>` reading.
- **Step-by-step control**: use `python3 run.py <bot> fetch`, `python3 run.py <bot> draft`, and `python3 run.py <bot> send` separately if you want to inspect drafts between stages.
- **Delivery safety**: `run.py auto` preserves cross-bot ledger dedup, A-share `08:30–09:24` premarket send cutoff, and `delivery_state.json` uncertain-card guards (pausing instead of overwriting an unconfirmed draft).

---

## Custom LLM Drafting Adapter

For cron jobs or custom pipelines outside Antigravity, Claude Code, Codex, Cursor, or Gemini CLI, insert any ~12-line Step-2 LLM script between `python3 run.py <bot> fetch` and `python3 run.py <bot> send` (or point `SKILL.md`-compatible schedulers at [`../shared/scheduled-tasks/README.md`](../shared/scheduled-tasks/README.md)):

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

## Recover interrupted Feishu delivery

Keep the original draft and destination when resuming delivery. The bot skips confirmed cards and stops on a card whose delivery is unknown. Check that specific card in the Feishu group, then set `FEISHU_UNCERTAIN_ACTION` for one invocation only. For example, `FEISHU_UNCERTAIN_ACTION=report:2:confirmed python3 run.py ai-news send` confirms the second card and continues. Use `report:2:retry` if the card was absent. The message identifies the slot and card number. US reports use `market` or `news`, and A-share reports use `premarket` or `close`. Use the current day's original draft.

## Testing and Operations

Use Python 3.12 or newer for new deployments. Set `BOT_PYTHON` in your local `.env` to the absolute path of that interpreter and install `requirements.txt` with the same interpreter. Update scheduled jobs to start `run.py` with it as well. Python 3.9 remains covered during migration. Once deployments use a supported interpreter, remove the 3.9 CI job and update the minimum Python version, Ruff target, and README badges together.

```bash
# Run full offline unit test suite (Python + JS dashboard)
python3 -m unittest discover -s shared/tests -v
node --test shared/tests/dashboard.test.cjs

# Optional Ruff lint check (matches CI)
ruff check .

# Syntax-check all Python modules cleanly (Python 3.9+)
python3 -m compileall -q -x '([/\\]\.git[/\\]|[/\\]logs[/\\]|[/\\]__pycache__[/\\])' .

# Verify tracked Markdown links, secret/path hygiene & deterministic zero-LLM-SDK imports
python3 shared/check_repo_hygiene.py

# Concurrently prefetch all network sources for the 09:00 AI pipeline
python3 run.py prefetch ai-daily

# Re-render downstream context locally (<50ms) after Stage 1 updates the shared ledger
python3 run.py render ai-builder

# Preview locally archived reports missing from Notion (dry-run)
python3 run.py reconcile --dry-run

# Preview or prune bot logs (>15d) & local archives (>7d)
python3 run.py prune-logs --dry-run

# Preview built-in sanitized Chinese briefings with zero setup or API keys
python3 run.py demo
python3 run.py demo us --full

# Run a single bot or full chain headlessly (fetch/prefetch -> render -> draft -> send)
python3 run.py auto ai-daily --local-only
python3 run.py auto a-share close --async-notion

# Check environment, BOT_TZ, holiday table coverage, tiered API config & connectivity (never prints secrets)
python3 run.py doctor --online

# Archive locally and skip Feishu when running terminal-only workflows
python3 run.py ai-news send --local-only

# Run sequential cross-platform health audit for the 09:00 AI 3-in-1 chain
python3 run.py chain-health
```
