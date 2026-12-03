# Security Policy

## Supported Versions

Security fixes are applied on the active `main` branch (`1.0.x`). Older pre-`1.0` snapshots are not supported.

| Version | Supported |
| :--- | :---: |
| `1.0.x` (`main`) | :white_check_mark: |
| `< 1.0` | :x: |

---

## Reporting a Vulnerability

**Please do not disclose security vulnerabilities, leaked credentials, webhook URLs, or API tokens in public GitHub Issues or Pull Requests.**

Instead, please report security issues privately through GitHub **Private Vulnerability Reporting**:

- 👉 Open [**Security → Advisories → Report a vulnerability**](https://github.com/shirleyisdoingrightthings/daily-bots/security/advisories/new) on this repository.

When submitting a report, please include:
1. Affected file(s), module(s), or interactive dashboard page(s);
2. Step-by-step reproduction details or a minimal proof-of-concept;
3. Potential impact (e.g., secret leakage, HTML/DOM XSS, signature bypass, or path traversal).

### Response Timeline (Best-Effort)

| Stage | Target Window |
| :--- | :--- |
| Initial acknowledgment | Within **72 hours** |
| Triage & fix/mitigation plan | Within **7 days** |

Coordinated fixes will be released on `main` with appropriate advisory credit if desired.

---

## Scope & Security Boundaries

### In Scope
- **Credential redaction**: Token/key/proxy-password scrubbing in logs, error tracebacks, and `curl -K -` stdin config (`shared/_bot_core/runtime.py`, `shared/_notion/client.py`).
- **Webhook integrity & HTML sanitization**: Feishu HMAC-SHA256 signing and controlled HTML whitelist sanitization (`shared/_bot_core/feishu.py`).
- **Interactive dashboard safety**: Safe DOM construction, URL/query-parameter handling, and XSS prevention in [`docs/dashboard-core.js`](./docs/dashboard-core.js), [`docs/tv-dashboard.html`](./docs/tv-dashboard.html), and [`docs/cn-dashboard.html`](./docs/cn-dashboard.html).
- **File locking & delivery gates**: Cross-platform atomic JSON/ledger locking, freshness gates, and A-share webhook isolation (`shared/_bot_core/delivery.py`, `a-share-bot/a_share_report.py`).

### Out of Scope
- Compromised user-managed local secret stores (`.env`, `shared/.env`, macOS `*.plist`, `watchlist.json` — all excluded via `.gitignore`).
- Vulnerabilities in upstream third-party services or feeds (`twitterapi.io`, Feishu, Notion, Exa, CNBC, Eastmoney, Tencent, CoinGecko, TradingView Lightweight Charts).
- Prompt-injection issues originating solely from a user's privately customized LLM prompts outside the default `prompt*.md` templates.

---

## Self-Hosting Security Checklist

1. **Never commit secrets or personal configs**: Keep `.env`, `shared/.env`, `*.plist`, `watchlist.json`, `GEMINI.md`, and `logs/` untracked (use [`.env.example`](./.env.example), [`us stock bot/watchlist.example.json`](./us%20stock%20bot/watchlist.example.json), and [`docs/launchd-env.plist.example`](./docs/launchd-env.plist.example) as templates).
2. **Enable Feishu signing**: Set `FEISHU_SECRET` / `FEISHU_SECRET_CN` alongside your webhook URLs.
3. **Keep Notion watchlists dynamic**: Pass private tickers to `docs/tv-dashboard.html` via `US_STOCK_NOTION_EMBED_URL` in your local `.env` rather than hardcoding them into tracked HTML files.
4. **Verify before deploying**: Run `python3 -m unittest discover -s shared/tests -v` cleanly after pulling or modifying modules.

---

> **中文摘要**：请勿在公开 Issue 中提交任何安全漏洞、Webhook 或 API Key；请通过仓库右上角 **Security → Advisories → Report a vulnerability** 私有通道反馈。我们将尽力在 **72 小时内**确认受理并在 **7 天内**完成评估与修复方案；本仓库仅托管通用代码与脱敏模板，自部署用户请务必将 `.env`、`watchlist.json` 与 `*.plist` 保留在本地。
