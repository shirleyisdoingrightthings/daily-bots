# Daily Bots — AI 与金融市场自动情报流水线

[![CI](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml/badge.svg)](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg)](https://www.python.org/)

🌐 [English](./README.md) | **简体中文**

`daily-bots` 是一个模块化的 **中文 AI 与跨市场每日情报引擎**，由 **5 个独立 Bot** 编排为 **3 条定时流水线**。

- **零大模型供应商锁定**：确定性 Python 脚本（`*_report.py`）负责抓数、量化计算、跨栏目去重与发稿闸门；编辑与排版规范全部维护在纯 Markdown（`prompt*.md`）中。
- **默认低成本运行**：5 个 Bot 中有 4 个完全使用免费公开源；按需写稿与无头调度可直接复用本机 CLI 订阅（`BOT_AGENT_CMD`），或直连自带 Key 的纯 `requests` REST（`BOT_LLM_API_KEY`）。
- **终端与飞书/Notion 双模输出**：既可用 `dbot` 在终端秒开直读，也可无人值守自动投递 **飞书卡片 2.0 + Notion 知识库**。

> **快速跳转**：[系统架构](#系统架构) · [定时流水线](#定时流水线) · [快速开始与实拍预览](#快速开始) · [参考文档](#参考文档)

---

## 系统架构

定时流水线默认按 **`BOT_TZ`**（缺省 **`Asia/Shanghai` / `UTC+8`**，部署在 UTC 服务器亦不漂移）顺序触发，并由原子锁账本自动完成跨栏目去重：

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/assets/architecture-zh-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="./docs/assets/architecture-zh-light.svg">
  <img alt="Daily Bots 横向系统架构图" src="./docs/assets/architecture-zh-light.svg" width="100%">
</picture>

- **单模块模式（`fetch → draft → send`）**：抓取一手信源至 `logs/last_context.txt`，由 AI Agent（或 `run.py <bot> draft`）按 `prompt*.md` 写稿，最后校验并投递。
- **并发链路加速（`prefetch → render`）**：`run.py prefetch <chain>` 让下游网络抓取与第 1 棒写稿重叠，下游 `<50ms` 本地组装去重上下文，并支持 `--async-notion` 后台归档。
- **无头全流程（`run.py auto`）**：面向普通 VPS / NAS `crontab` 的端到端单 Bot / 链路命令，内置休市跳过、A 股盘前截止窗与卡片投递恢复保护。

---

## 定时流水线

| 时间（`UTC+8`） | 栏目 | 终端指令 | 覆盖焦点 | 目录 |
| :--- | :--- | :--- | :--- | :--- |
| **`09:00` 第 1 棒** | [🤖 **AI 产业日报**](./AI%20Daily%20News%20Bot/README.md) | `dbot ai` | 全球基础模型、算力基础设施、投融资、政策与机器人（TLDR + 6 源 RSS） | [`AI Daily News Bot/`](./AI%20Daily%20News%20Bot/) |
| **`09:00` 第 2 棒** | [🔥 **X 热点 & AI Builder**](./ai-builder-bot/README.md) | `dbot x` | 公开自建 X List 焦点争论、高赞回复与长文提取（`twitterapi.io`） | [`ai-builder-bot/`](./ai-builder-bot/) |
| **`09:00` 第 3 棒** | [🐙 **GitHub & HN**](./github-hn-bot/README.md) | `dbot gh-hn` | GitHub 日榜/周榜新星挖掘与 Hacker News Top 8 讨论提炼 | [`github-hn-bot/`](./github-hn-bot/) |
| **`09:05` 第 1 棒** *（周二至周六）* | [🗽 **美股收盘 & 加密行情**](./us%20stock%20bot/README.md) | `dbot us` / `us-news` | 买方量化美股仪表盘、24h 加密行情、可选分层 AI 自选股与 4–5 星要闻 | [`us stock bot/`](./us%20stock%20bot/) |
| **`09:05` 第 2 棒** *（周一至周五）* | [🇨🇳 **A 股开盘前瞻**](./a-share-bot/README.md) | `dbot cn -pre` | `09:30` 前融合昨日 A 股收盘记忆、国内政策电报与隔夜美股/A50 | [`a-share-bot/`](./a-share-bot/) |
| **`16:15` 独立棒** *（周一至周五）* | [🇨🇳 **A 股收盘复盘**](./a-share-bot/README.md) | `dbot cn -close` | 10 大宽基、255 日量化、交易所级宽度、16 大机构主线与 5 日收盘记忆 | [`a-share-bot/`](./a-share-bot/) |

---

## 快速开始

### 方案一：终端直出 `dbot`（约 30 秒 · 零飞书 / 零 Notion）

```bash
git clone https://github.com/shirleyisdoingrightthings/daily-bots.git
cd daily-bots
python3 -m pip install -e .
dbot demo          # 0 配置秒看内置脱敏示例（ANSI 配色 + OSC 8 可点击链接）
dbot doctor        # 检查 Python、BOT_TZ、休市表覆盖与分层配置
```

> 仅限源码目录 editable（`-e`）安装（移除执行 `python3 -m pip uninstall -y daily-bots`；不安装也可直接 `python3 run.py <指令>`）。多 Python 环境、PEP 668 与免安装别名见 [`docs/SETUP.md#terminal-cli-setup`](./docs/SETUP.md#terminal-cli-setup)。

```bash
dbot demo us --full          # 离线预览任意频道示例（ai / x / gh-hn / us / cn-close / today）
dbot us                      # 毫秒级秒读本地最新稿件（0 网络、0 LLM，自动取最新草稿或归档）
dbot ai --fresh              # 现场抓取并生成最新中文精读稿（遇美股/A 股休市自动零消耗跳过）
dbot cn -close --full        # 展开状态定档与观察标尺（支持 --plain / --json / --date YYYY-MM-DD / gh --all）
dbot ai-daily                # 复合联播视图：ai-daily | market | today
dbot status                  # 5 个 Bot 今日运行与归档总览（完整指令列表见 `dbot --help`）
```

- **`--fresh` 写稿后端**（在 `.env` 二选一）：配置 `BOT_AGENT_CMD` 复用本机订阅 CLI（`claude -p --output-format json`、`codex exec`、`gemini -p ...` 或 `agy ... -p {prompt}`），或配置 `BOT_LLM_API_KEY` 走纯 `requests` REST。可选 `BOT_AGENT_CMD_COMPOSITE` / `BOT_LLM_MODEL_COMPOSITE` 为复合视图单独指定更强模型（[配置细则](./docs/SETUP.md#terminal-cli-setup)）。

<details>
<summary><strong>📸 终端 CLI 实拍效果预览（点击展开 · <code>dbot</code> 零飞书 / 零 Notion · 环境自检 + 全 6 栏目全景）</strong></summary>

> 所有青色标题与行内链接均内置标准 OSC 8 可点击超链接（在 iTerm2、Warp、Ghostty、VS Code 或 Windows Terminal 中按 `⌘+单击` / `Ctrl+单击` 跳转；加 `--plain` 可展开明文 URL）。

#### 🩺 环境自检与内置快捷指令速查表（`dbot doctor`）

<p align="center">
  <img src="./docs/assets/screenshots/terminal-doctor-preview.webp" alt="终端 CLI dbot doctor 环境检测与速查表" width="88%">
  <br/>
  <a href="./docs/assets/screenshots/terminal-doctor-full.webp">查看完整高清截图（<code>dbot doctor</code>）</a>
</p>

#### 全 6 栏目实拍预览（按每日定时流水线顺序排列）

| 🤖 AI 产业日报（`dbot ai --fresh`） | 🔥 X 热点 & AI Builder（`dbot x --fresh`） |
| :---: | :---: |
| <img src="./docs/assets/screenshots/terminal-ai-news-preview.webp" alt="终端 CLI dbot ai --fresh 预览" width="100%"> | <img src="./docs/assets/screenshots/terminal-ai-builder-preview.webp" alt="终端 CLI dbot x --fresh 预览" width="100%"> |
| [查看完整长图](./docs/assets/screenshots/terminal-ai-news-full.webp) | [查看完整长图](./docs/assets/screenshots/terminal-ai-builder-full.webp) |

| 🐙 GitHub & HN 早报（`dbot gh-hn --fresh`） | 🗽 美股收盘 & 加密行情（`dbot us` & `--full`） |
| :---: | :---: |
| <img src="./docs/assets/screenshots/terminal-github-hn-preview.webp" alt="终端 CLI dbot gh-hn --fresh 预览" width="100%"> | <img src="./docs/assets/screenshots/terminal-us-stock-preview.webp" alt="终端 CLI dbot us 预览" width="100%"> |
| [查看完整长图](./docs/assets/screenshots/terminal-github-hn-full.webp) | [查看完整长图（`dbot us` + `--full`）](./docs/assets/screenshots/terminal-us-stock-full.webp) |

| 📋 美股要闻（`dbot us-news --fresh`） | 🇨🇳 A 股收盘复盘（`dbot cn -close --fresh` & `--full`） |
| :---: | :---: |
| <img src="./docs/assets/screenshots/terminal-us-news-preview.webp" alt="终端 CLI dbot us-news --fresh 预览" width="100%"> | <img src="./docs/assets/screenshots/terminal-a-share-close-preview.webp" alt="终端 CLI dbot cn -close --fresh 预览" width="100%"> |
| [查看完整长图](./docs/assets/screenshots/terminal-us-news-full.webp) | [查看完整长图（`--fresh` + `--full`）](./docs/assets/screenshots/terminal-a-share-close-full.webp) |

</details>

### 方案二：定时自动推送（飞书卡片 2.0 + Notion · AI Agent 或无头 Cron）

1. 准备至少一个飞书自定义机器人 Webhook（`FEISHU_WEBHOOK` 与/或 A 股专用 `FEISHU_WEBHOOK_CN`），按需准备 Notion 6 字段数据库与 `TWITTERAPI_IO_KEY`。
2. 将下面这段引导指令发给 **Antigravity、Claude Code、Codex、Cursor 或 Gemini CLI**：
   ```text
   请帮我克隆 https://github.com/shirleyisdoingrightthings/daily-bots.git，先阅读 AGENTS.md、.env.example 与 docs/SETUP.md 并安装依赖，运行 `python3 run.py doctor`，引导我填写飞书 Webhook（及可选 Notion 6 字段数据库 / twitterapi.io X List / 代理），跑通 `python3 run.py doctor --online` 后按 shared/scheduled-tasks/ 配置定时任务。
   ```
3. 接入 [`shared/scheduled-tasks/`](./shared/scheduled-tasks/README.md) 的 `SKILL.md` 定时任务 — 或在 Linux VPS / NAS 上直接用标准 `crontab` 运行 `python3 run.py auto <ai-daily|morning-catchup|a-share close>`（[Cron 模板](./docs/SETUP.md#headless-cron-deployment)）。

<details>
<summary><strong>📸 飞书卡片 2.0 与 Notion 归档效果预览（点击展开 · 全部 5 个 Bot）</strong></summary>

> 左侧：Notion 知识库归档 · 右侧：飞书卡片 2.0 推送。完整长图可点击每张预览图下方链接查看。

#### 一、早间 AI Daily 三合一（`09:00`）

| 🤖 AI 产业日报 · Notion 归档 | 🤖 AI 产业日报 · 飞书卡片 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/ai-news-notion-preview.webp" alt="AI 产业日报 Notion 归档预览" width="100%"> | <img src="./docs/assets/screenshots/ai-news-feishu-preview.webp" alt="AI 产业日报飞书卡片预览" width="100%"> |
| [查看完整长图](./docs/assets/screenshots/ai-news-notion-full.webp) | [查看完整长图](./docs/assets/screenshots/ai-news-feishu-full.webp) |

| 🔥 X 热点 & AI Builder · Notion 归档 | 🔥 X 热点 & AI Builder · 飞书卡片 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/ai-builder-notion-preview.webp" alt="X 热点与 AI Builder Notion 归档预览" width="100%"> | <img src="./docs/assets/screenshots/ai-builder-feishu-preview.webp" alt="X 热点与 AI Builder 飞书卡片预览" width="100%"> |
| [查看完整长图](./docs/assets/screenshots/ai-builder-notion-full.webp) | [查看完整长图](./docs/assets/screenshots/ai-builder-feishu-full.webp) |

| 🐙 GitHub & HN 早报 · Notion 归档 | 🐙 GitHub & HN 早报 · 飞书卡片 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/github-hn-notion-preview.webp" alt="GitHub 与 HN Notion 归档预览" width="100%"> | <img src="./docs/assets/screenshots/github-hn-feishu-preview.webp" alt="GitHub 与 HN 飞书卡片预览" width="100%"> |
| [查看完整长图](./docs/assets/screenshots/github-hn-notion-full.webp) | [查看完整长图](./docs/assets/screenshots/github-hn-feishu-full.webp) |

#### 二、金融市场流水线（`09:05` & `16:15`）

| 🗽 美股收盘 & 加密行情（含交互看板与 29 只 AI 自选股示例）· Notion | 🗽 美股收盘 & 加密行情（含 29 只 AI 自选股示例）· 飞书卡片 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/us-stock-notion-preview.webp" alt="美股收盘与加密行情 Notion 归档预览" width="100%"> | <img src="./docs/assets/screenshots/us-stock-feishu-preview.webp" alt="美股收盘与加密行情飞书卡片预览" width="100%"> |
| [查看完整长图](./docs/assets/screenshots/us-stock-notion-full.webp) | [查看完整长图](./docs/assets/screenshots/us-stock-feishu-full.webp) |

| 📋 美股要闻（4–5 星精选）· Notion 归档 | 📋 美股要闻（4–5 星精选）· 飞书卡片 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/us-news-notion-preview.webp" alt="美股要闻 Notion 归档预览" width="100%"> | <img src="./docs/assets/screenshots/us-news-feishu-preview.webp" alt="美股要闻飞书卡片预览" width="100%"> |
| [查看完整长图](./docs/assets/screenshots/us-news-notion-full.webp) | [查看完整长图](./docs/assets/screenshots/us-news-feishu-full.webp) |

| 🌅 🇨🇳 A 股开盘前瞻（`09:05`）· Notion 归档 | 🌅 🇨🇳 A 股开盘前瞻（`09:05`）· 飞书卡片 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/a-share-premarket-notion-preview.webp" alt="A 股开盘前瞻 Notion 归档预览" width="100%"> | <img src="./docs/assets/screenshots/a-share-premarket-feishu-preview.webp" alt="A 股开盘前瞻飞书卡片预览" width="100%"> |
| [查看完整长图](./docs/assets/screenshots/a-share-premarket-notion-full.webp) | [查看完整长图](./docs/assets/screenshots/a-share-premarket-feishu-full.webp) |

| 🇨🇳 A 股收盘复盘（`16:15`）· Notion 归档 | 🇨🇳 A 股收盘复盘（`16:15`）· 飞书卡片 2.0 |
| :---: | :---: |
| <img src="./docs/assets/screenshots/a-share-close-notion-preview.webp" alt="A 股收盘复盘 Notion 归档预览" width="100%"> | <img src="./docs/assets/screenshots/a-share-close-feishu-preview.webp" alt="A 股收盘复盘飞书卡片预览" width="100%"> |
| [查看完整长图](./docs/assets/screenshots/a-share-close-notion-full.webp) | [查看完整长图](./docs/assets/screenshots/a-share-close-feishu-full.webp) |

</details>

### 统一 API 分层说明

| 分层 | 零 Key / 免费方案 | 可选配置 / 付费接口 |
| :--- | :--- | :--- |
| **抓取层** | 4/5 模块（`ai-news`、`gh-hn`、`us-stock`、`a-share`）全部免费直抓 | `TWITTERAPI_IO_KEY` + `X_LIST_ID`（仅 `ai-builder` / `dbot x`）；可选 `EXA_API_KEY` + `ENABLE_EXA_ENRICH=1` |
| **写稿层** | `dbot demo` 与读本地归档 `0` Key；`BOT_AGENT_CMD` 复用本机订阅 CLI | `BOT_LLM_API_KEY`（+ 可选 `BOT_LLM_MODEL` / `BOT_LLM_BASE_URL` / `BOT_LLM_PROVIDER`）纯 `requests` 直连 |
| **推送层** | `run.py <bot> send --local-only` 仅本地归档，跳过飞书与 Notion | `FEISHU_WEBHOOK` / `FEISHU_WEBHOOK_CN`（可选 HMAC 密钥）、`NOTION_ARCHIVE_API_KEY` + `NOTION_ARCHIVE_DATABASE_ID` |

---

## 参考文档

| 文档 | 内容说明 |
| :--- | :--- |
| [`docs/SETUP.md`](./docs/SETUP.md) · [`.env.example`](./.env.example) | 完整环境变量、Notion 6 字段建表规范、无头 `crontab` 部署、自定义 LLM 适配器与运维命令 |
| [`shared/README.md`](./shared/README.md) | 共享运行时（`_bot_core`、`_notion`、`quant_utils`、`samples`）、核心工程亮点与 271 Python + 5 JS 离线单测 |
| [`shared/scheduled-tasks/README.md`](./shared/scheduled-tasks/README.md) | 全部 3 条流水线的 `SKILL.md` 调度规范与每周独立 Reviewer 巡检 |
| [`AGENTS.md`](./AGENTS.md) | 跨 Code Agent 架构铁律、三端渲染契约与推前验证门禁 |
| [`docs/tv-dashboard.html`](./docs/tv-dashboard.html) · [`docs/cn-dashboard.html`](./docs/cn-dashboard.html) | 可嵌入 Notion 的美股与 A 股交互式行情看板 |

---

基于 [MIT License](./LICENSE) 开源 · [参与贡献指南](./CONTRIBUTING.md) · [安全策略](./SECURITY.md)
