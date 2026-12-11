# Security Policy

## Supported Versions

Security fixes apply only to the active `main` branch (`1.1.x`).

| Version | Supported |
| :--- | :---: |
| `1.1.x` (`main`) | :white_check_mark: |
| `< 1.1` | :x: |

## Reporting a Vulnerability

**Do not report vulnerabilities, leaked webhooks, or API tokens in public GitHub Issues or Pull Requests.**

Please submit findings privately via [**Security → Advisories → Report a vulnerability**](https://github.com/shirleyisdoingrightthings/daily-bots/security/advisories/new) with affected file(s) and minimal reproduction steps. Best-effort response targets: **72 hours** for initial acknowledgment and **7 days** for a triage/fix plan.

## Scope

- **In scope**: Secret redaction in logs/`curl -K -` (`shared/_bot_core/`, `shared/_notion/`), Feishu HMAC-SHA256 signing and HTML sanitization, interactive dashboard XSS safety ([`docs/dashboard-core.js`](./docs/dashboard-core.js), [`docs/tv-dashboard.html`](./docs/tv-dashboard.html), [`docs/cn-dashboard.html`](./docs/cn-dashboard.html)), and atomic locking/delivery gates.
- **Out of scope**: Compromised user-managed local secrets (`.env`, `*.plist`, `watchlist.json`) and third-party upstream services/feeds.
- **Self-hosting note**: Keep `.env`, `shared/.env`, `*.plist`, `watchlist.json`, and `logs/` untracked, and configure `FEISHU_SECRET` / `FEISHU_SECRET_CN` in production.

> **中文摘要**：请勿在公开 Issue 中披露漏洞、Webhook 或 API Key，请通过仓库右上角 **Security → Advisories → Report a vulnerability** 私有通道提交（尽力在 72 小时内确认、7 天内给出修复方案）。自部署请务必将 `.env`、`watchlist.json` 与 `*.plist` 保留在本地。
