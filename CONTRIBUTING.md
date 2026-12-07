# Contributing to Daily Bots

Thank you for your interest in contributing to **Daily Bots**!

## Architecture Rules

1. **Fetch / Draft / Send Decoupling**: Pipeline scripts (`*_report.py`) handle deterministic data fetching, deduplication, sanitization, Feishu delivery, and Notion archiving with **zero hardcoded LLM SDK calls** (optional `dbot --fresh` uses user-configured `BOT_AGENT_CMD` or pure `requests` REST). AI drafting is driven cleanly by Markdown prompts (`prompt*.md`) and agent orchestration (`shared/scheduled-tasks/*/SKILL.md`).
2. **Controlled HTML Whitelist**: Drafts must only use `<b>...</b>` and `<a href="URL">...</a>`. Use absolute HTTP(S) links. The sanitizer keeps supported legacy formatting tags, drops extra attributes and escapes unsupported markup as literal text. Use HTML for bold and links so both Feishu Card 2.0 and Notion render the draft consistently.
3. **Reuse `run.py` & `shared/`**: Do not add per-bot shell wrapper scripts or copy-paste HTTP retry, deduplication, Feishu pagination, Notion archiving, quant math, `.env` loading, or health check logic. Register new bots in `shared/bot_registry.py` and extend the modular facades (`shared/_bot_core/`, `shared/_notion/`, `shared/quant_utils.py`, `shared/env_loader.py`) instead of bloating `shared/bot_utils.py` or `shared/notion_archive.py`.
4. **Zero Secrets in Git**: Never commit `.env`, `*.plist`, webhook URLs, API keys, Notion Database IDs, or personal file paths. Use environment variables and update `.env.example` when introducing new configuration keys.

## Adding a New Bot

1. Create a new directory `<your-bot>/` with:
   - `<your-bot>_report.py` implementing `--mode fetch` and `--mode send` (and `--mode raw-fetch` / `--mode render` if part of a prefetch pipeline)
   - `prompt.md` defining output rules and formatting
   - `README.md` documenting workflow diagram, data sources, CLI usage, and env vars
2. Register your bot in `shared/bot_registry.py` (`BOTS` dict; `.github/workflows/ci.yml` automatically checks all modules via `compileall`).
3. Add a corresponding `SKILL.md` under `shared/scheduled-tasks/` and link your bot in the root `README.md` / `README.zh-CN.md`.

## Verification Before Opening a PR

```bash
# 1. Python 3.9+ syntax check across all modules & subpackages
python3 -m compileall -q -x '([/\\]\.git[/\\]|[/\\]logs[/\\]|[/\\]__pycache__[/\\])' .

# 2. Optional Ruff lint check (matches CI)
ruff check .

# 3. Verify unified CLI entrypoint & doctor smoke check
python3 run.py list
python3 run.py doctor --plain

# 4. Run full offline test suites
python3 -m unittest discover -s shared/tests -v
node --test shared/tests/dashboard.test.cjs
```
