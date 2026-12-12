# AGENTS.md — Cross-Agent Repository Rules (`daily-bots`)

> Compatible with Antigravity, Codex, Claude Code, Cursor, and Gemini CLI. Keep under 150 lines; store private local paths, credentials, and machine-specific rules in git-ignored `GEMINI.md` / `.env` instead of this file.

## 1. Core Architecture Invariants

- **Zero LLM SDK lock-in**: All deterministic pipeline modules (`*_report.py`, `run.py`, `shared/_notion/`, `shared/quant_utils.py`) MUST contain zero hardcoded LLM SDK calls (OpenAI/Anthropic/Gemini). Editorial formatting and analytical rules live solely in Markdown (`prompt*.md` and `shared/scheduled-tasks/*/SKILL.md`), with optional `dbot --fresh` and `run.py draft`/`auto` invoking user-configured `BOT_AGENT_CMD` or pure `requests` REST only on demand.
- **Centralize shared logic in `shared/`**: Route all CLI operations through `run.py` + `shared/bot_registry.py` + `shared/env_loader.py`. Extend modular subpackages under `shared/_bot_core/` (behind `bot_utils.py`), `shared/_notion/` (behind `notion_archive.py`), and `shared/quant_utils.py` rather than duplicating HTTP retries, locking, Feishu delivery, Notion syncing, or quant calculations inside bot scripts.
- **Pipeline execution order**: Preserve `fetch → draft → send` for single bots and `prefetch → render → send --async-notion` for sequential chains (`ai-daily`, `morning-catchup`), including under headless `run.py auto`.

## 2. Anti-Hallucination & Data Integrity

- **Solve grounding in data & schema, not prompt wishes**: Compute market indicators deterministically (`shared/quant_utils.py`), extract real primary discussions/comments (`sources.py`, `builder_report.py`), and enforce 3-state verification (`confirmed` / `absent` / `cannot_verify`) in `shared/_bot_core/exa_agent.py`.
- **Leave missing data blank**: Never invent catalysts, prices, dates, or comment opinions when an upstream source omits or fails to verify them.
- **Respect session, timezone & freshness gates**: Never bypass US/CN market session gates or draft freshness/title identity checks in production flows. Use `bot_now`/`bot_today`/`bot_date_from_timestamp` (`BOT_TZ`, default `Asia/Shanghai`) rather than implicit host-local clocks so UTC servers behave identically; A-share close delivery checks the snapshot date against the current business date.

## 3. Cross-End Rendering Contract (Feishu Card 2.0 + Notion)

- **Strict HTML whitelist**: Drafts must use ONLY `<b>...</b>` and `<a href="URL">...</a>`. Avoid Markdown `**bold**`, `[text](url)`, `<br>`, `<i>`, or `<code>` so `shared/_bot_core/feishu.py` (`sanitize_html`) and `shared/_notion/blocks.py` render cleanly without stripping or leaking raw asterisks.
- **No divergent compact exceptions**: Never introduce single-line abbreviated formatting exceptions (e.g., "use 1 line when a sector has no catalyst"). Uniform 3-line structure across all sections ensures Notion auto-conversion (`heading_3` + bullets) and Feishu cards stay 100% consistent.
- **Dual-end visual check on format edits**: Any edit to `prompt*.md` or `_notion/blocks.py` / `feishu.py` layout logic requires checking BOTH Feishu Card 2.0 and Notion output parity, including clickable titles with adjacent bold text and the first body section after the summary.
- **Clean reader-facing headings & item-level summaries**: Never embed agent instructions (word caps, dedup rules) in output template headings (`prompt*.md`), and budget structured Notion summaries by whole items instead of mid-phrase `…` slicing; keep defensive heading stripping consistent across Feishu and Notion.
- **Facade compatibility across invocation modes**: Helpers behind `shared/bot_utils.py` (`bu_attr`) and `shared/notion_archive.py` (`na_attr`) MUST work identically whether imported normally, executed as `__main__` (e.g. `--async-notion`), or imported directly from submodules.

## 4. Concurrency, Atomicity & Tool Hygiene

- **Atomic state writes**: Guard shared state files (`daily_topic_ledger.json`, `sent_urls.json`, `market_memory.json`) with cross-platform file locking (`fcntl.flock` / `msvcrt.locking`) + `os.replace`.
- **Never write drafts via shell heredocs**: Always write UTF-8 report drafts directly via file-write tools rather than `cat <<EOF` / `echo`, preventing shell `$` variable expansion from corrupting currency figures.
- **External links and credentials**: Validate every article redirect and connect only to its verified public address. Keep credentials out of process arguments, text logs, and structured metrics.
- **Delivery recovery**: Persist intent and confirmation for each Feishu card. An unknown receipt requires explicit resolution.
- **Async Notion**: Feishu delivery and Notion completion have separate outcomes. Record background completion per attempt and retry unconfirmed archives through reconcile.
- **Paid stock enrichment**: Exa is opt-in. Submit each paid agent run once and poll the returned ID. A timeout can occur after the service accepts a request.
- **No redundant fetches**: After `fetch`, `prefetch`, or `render`, read `logs/last_context.txt` directly instead of re-running network scrapes.

## 5. Public Repo Hygiene & Pre-Push Verification Gate

- **Zero secrets or personal paths in tracked files**: Never commit `.env`, `.env.*` (except `.env.example`), `*.plist` (except `docs/launchd-env.plist.example`), `watchlist.json` (except `watchlist.example.json`), `GEMINI.md`, `logs/`, local user home paths, Notion DB IDs, or real webhook/API tokens.
- **Agent-guided onboarding**: When configuring this repo from its URL for a user, read `docs/SETUP.md` and `.env.example` first to prompt for Feishu webhooks (`FEISHU_WEBHOOK` / `FEISHU_WEBHOOK_CN`), optional 6-property Notion DB setup, and `twitterapi.io` API key + public X List ID (if enabling `ai-builder`).
- **Keep `.example` templates and CI aligned**: Whenever adding new config keys or Python modules, update `.env.example` and verify offline CI compatibility (`Python >= 3.9`, Ubuntu + Windows + macOS).
- **Windows-safe subprocess tests**: Because Windows CI defaults to `cp1252` stdout, subprocess tests must pass `PYTHONUTF8=1` + `encoding="utf-8"` and serialize non-ASCII output with `json.dumps(..., ensure_ascii=True)`.
- **Mandatory checks before `git push`**:
  1. `python3 -m compileall -q -x '([/\\]\.git[/\\]|[/\\]logs[/\\]|[/\\]__pycache__[/\\])' .`
  2. `python3 run.py list`
  3. `python3 -m unittest discover -s shared/tests -v` & `node --test shared/tests/dashboard.test.cjs` (100% offline, all tests passing)
  4. `ruff check .` (when `ruff` is installed) + relative Markdown link check + secret scan.

## 6. Workflow Upgrade Self-Evolution (Ratchet Loop)

Whenever upgrading a workflow, revising prompts, or fixing a production edge case:
1. **Empirical A/B evaluation before tuning**: Validate retrieval, model, effort, or prompt changes with a controlled A/B test on the same real session inputs rather than judging by intuition.
2. Encode the concrete guardrail in the authoritative project file (`prompt*.md`, `shared/scheduled-tasks/*/SKILL.md`, and an offline regression test in `shared/tests/`).
3. If the lesson establishes a durable cross-bot invariant, distill it in 1–2 crisp lines into this `AGENTS.md` in the same commit—and prune or merge superseded lines so this file stays under 150 lines.
