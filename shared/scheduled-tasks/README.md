# scheduled-tasks — 自动化定时任务 `SKILL.md` 编排库

所有 5 个现役 Bot 的**统一 AI 写稿编排入口**均定义在本目录下，供兼容 `SKILL.md` 的 Agent 调度器（如 Antigravity Scheduled Automations、Claude Code 等）按时间先后顺序直接引用；若在普通 Linux VPS / NAS 上脱离 Agent 调度器无人值守运行，可直接使用 `python3 run.py auto <bot|ai-daily|morning-catchup>` 搭配标准 `crontab`（见 [`docs/SETUP.md#headless-cron-deployment`](../../docs/SETUP.md#headless-cron-deployment)）。

## 调度总览（Asia/Shanghai）

| `SKILL.md` 路径 | Task ID | 调度 | 覆盖模块与作用 |
| :--- | :--- | :--- | :--- |
| [`ai-daily/SKILL.md`](./ai-daily/SKILL.md) | `ai-daily` | 每天 `09:00`（`0 9 * * *`） | **AI 三合一串行流水线**：`1. AI 产业日报 → 2. X 热点 & AI Builder（纯 X List）→ 3. GitHub & HN 早报`（共享账本 `daily_topic_ledger.json` 跨 Bot 去重） |
| [`morning-catchup-daily-bots/SKILL.md`](./morning-catchup-daily-bots/SKILL.md) | `morning-catchup-daily-bots` | 周一至周六 `09:05`（`5 9 * * 1-6`，09:30 前完成） | **早间行情串行流水线**：`1. 美股收盘 & 加密行情日报（周二至周六）→ 2. 🇨🇳 A 股开盘前瞻（周一至周五）` |
| [`a-share-close/SKILL.md`](./a-share-close/SKILL.md) | `a-share-close` | 周一至周五 `16:15`（`15 16 * * 1-5`） | **🇨🇳 A 股收盘复盘**：输出量化盘面与主线轮动，沉淀 `market_memory.json` 与收盘归档供次日盘前联动 |
| [`repo-reviewer/SKILL.md`](./repo-reviewer/SKILL.md) | `repo-reviewer` | 每周日 `21:00`（`0 21 * * 0`，维护） | **独立仓库审计与维护（Reviewer）**：巡检 CI/代码/语义契约/上游信源健康，worktree 隔离修复高把握项并上报待决策清单 |

> 所有 Bot 均通过根目录统一跨平台 CLI [`run.py`](../../run.py) 执行（支持 `prefetch <chain>` 并发预抓取、`render <bot>` `<50ms` 本地组装、`draft` / `auto` 无头端到端执行及 `send --async-notion` 后台异步归档，且兼容传统单步 `fetch` / `send`）。手动强制补发当天已有草稿示例：`FORCE_RUN=1 python3 run.py ai-news send`。

## 本机非仓库依赖（换机部署清单）

1. **Agent 调度配置**：将调度器的工作区根目录指向本仓库根目录，并指向对应 `SKILL.md`。
2. **密钥与环境变量**：推荐使用仓库根目录 `.env`（复制自 [`.env.example`](../../.env.example)）；在 macOS 上亦可通过 LaunchAgent plist 存放环境变量（模板见 [`docs/launchd-env.plist.example`](../../docs/launchd-env.plist.example)，并在本地 `shared/.env` 中配置 `BOT_PLIST_PREFIX`）。
3. **轻量化健康检查（可选，仅 Level 1 新鲜草稿瞬时故障重发）**：A 股重发核对当日稿件标题与目标场次，重复巡检按日期累计成功天数。
   - 每日 `10:00`：`python3 run.py chain-health`（按序巡检 `ai-news` → `ai-builder` → `github-hn`）
   - 周二至周六 `11:00`：`python3 run.py health us-stock`
   - 工作日 `17:15`：`python3 run.py health a-share --session close`
4. **运行时状态文件（已 `.gitignore`）**：各 bot `logs/` 下的 `raw_cache*.json`（预抓取缓存）、`sent_urls.json` / `seen_history.json`（跨天去重）、`market_memory.json`（5 日盘面记忆）与 `.zero_streak.json`（源连续零产监控）。
