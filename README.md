# Daily Bots — AI 与金融市场自动情报流水线

[![CI](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml/badge.svg)](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg)](https://www.python.org/)

🌐 **简体中文** | [English](./README.en.md)

`daily-bots` 是一个由 **5 个独立 Bot** 组成的模块化自动情报 Monorepo，按 **3 条定时流水线** 串行协作，自动完成 **AI 产业新闻、X（Twitter）热点与一线 Builder、GitHub & Hacker News、美股与加密收盘、中国 A 股盘前与收盘** 的抓取、去重、核验与中文写稿，并投递至 **飞书卡片 2.0** 与 **Notion 数据库**。

> **零大模型绑定**：仓库内所有 Python 脚本（`*_report.py`）仅负责确定性的数据抓取、跨 Bot 去重、HTML 清洗、飞书推送与 Notion 归档，**不硬编码任何大模型 SDK 调用**。全部写作与排版规范均以纯 Markdown（`prompt*.md` 与 `shared/scheduled-tasks/*/SKILL.md`）维护，可自由对接 Gemini、Claude、GPT、Codex 或任意 AI Agent 与调度器。

---

## 系统架构

所有定时流水线严格按 **北京时间（`UTC+8`）** 顺序触发，各环节之间零重叠且跨栏目自动去重：

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/assets/architecture-zh-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="./docs/assets/architecture-zh-light.svg">
  <img alt="Daily Bots 横向系统架构图" src="./docs/assets/architecture-zh-light.svg" width="100%">
</picture>

### 运行机制（`fetch → draft → send` 与 `prefetch → render`）

- **单模块模式**：
  1. **`fetch`（Python）**：并发拉取一手信源、执行跨 Bot 与跨日去重，并将精简上下文快照（`<42 KB`）写入 `logs/last_context.txt`。
  2. **`draft`（AI Agent）**：读取 `logs/last_context.txt` 与对应 `prompt*.md`，生成格式化简报写入 `logs/report_draft.txt`。
  3. **`send`（Python）**：校验草稿新鲜度与栏目身份、清洗 HTML、按大小均衡分页推送 **飞书卡片 2.0**、幂等更新 **Notion**（或通过 `--async-notion` 转入后台异步同步）、更新 `daily_topic_ledger.json`，并自动回显 `run.log` 末行状态。
- **多模块串行链路加速（`prefetch` / `render`）**：前置执行一次 `python3 run.py prefetch <ai-daily|morning-catchup>` 并发跑完第 1 棒 `fetch` 与第 2/3 棒网络 `raw-fetch`（`logs/raw_cache*.json`）；前序 `send` 附加 `--async-notion` 使 Notion 块写入不阻塞后续起草；下游写稿前调用 `python3 run.py render <bot>`（`<50ms` 本地结合最新账本或美股收盘成稿组装上下文）。

---

## 各流水线覆盖范围

### 一、早间 AI Daily 三合一（每日 `09:00`）

同一会话内严格按 **`1 → 2 → 3`** 顺序串行执行，后置 Bot 自动读取前置已更新的共享账本（`daily_topic_ledger.json`）并过滤重复事件：

| 顺序 | 栏目 | 覆盖内容 | 核心工程特性 | 文档 |
| :---: | :--- | :--- | :--- | :--- |
| **第 1 棒** | 🤖 **AI 产业日报** | 全球基础模型、算力基础设施、投融资、产业政策与机器人动态 | 并发抓取 TLDR AI + 6 家垂直 AI RSS 源并提取正文；强制 `≤28` 字自洽中文主标题、首句不加粗、3 天自重复拦截，并写入当日跨 Bot 账本 | [目录](./AI%20Daily%20News%20Bot/) · [说明](./AI%20Daily%20News%20Bot/README.md) |
| **第 2 棒** | 🔥 **X 热点 & AI Builder** | 自建 X List 中的焦点争论、一线 Builder 实操工作流与技术长文 | 通过 `twitterapi.io` 直连读取公开 **X List**（零浏览器模拟与封号风险）；按类 HN 讨论热度分（`赞 + 评×12 + 转×3 + 引×8`）排序，并发抓取去广告高赞回复与 X Article / 外链正文，拦截 `ICYMI` 复读，搭配 `30秒速览` 与整段正文输出 | [目录](./ai-builder-bot/) · [说明](./ai-builder-bot/README.md) |
| **第 3 棒** | 🐙 **GitHub & HN** | GitHub 日榜/周榜新上榜开源仓库 + Hacker News Top 8 | 优先挖掘新上榜仓库并将场景定位嵌入标题括号，功能与 Build 姿势融为自然整段，连霸老项目折叠至 Notion `heading_3` Toggle；HN 融合 Best 与 Top 榜单，主备并发抓取 Firebase/Algolia 高赞评论并提炼融入 1–2 段整段正文，配无条数 `<a href="...">HN 讨论</a>` 链接及 `#9–#12` 自动递补 | [目录](./github-hn-bot/) · [说明](./github-hn-bot/README.md) |

---

### 二、金融市场流水线（早盘 `09:05` + 收盘 `16:15`）

金融板块围绕真实交易时段划分为 **早间 `09:05` 串行链路** 与 **盘后 `16:15` 收盘复盘**，打通隔夜美股、A 股盘前策略与收盘状态记忆：

| 时间（`UTC+8`） | 栏目 | 运行日 | 覆盖内容 | 文档 |
| :--- | :--- | :--- | :--- | :--- |
| **09:05 第 1 棒** | 🗽 **美股收盘 & 加密行情** | 周二至周六<br>（周一自动跳过） | 买方量化美股仪表盘（日内 `CLV`/`RVOL`、`US2Y`/`10Y`/`2s10s`、`VIX`/`VIX3M`/`VRP`、30 股均衡宽度、`HYG-IEI` 久期中性信用利差、220 日 `MA50`/`MA200`/`HV20`/`Z-score`）+ 24h 加密行情（`BTC`/`ETH`/`SOL`/`BNB`/`XRP`/`HYPE`、永续资金费率与 OI）+ 可选分层自选股 + 4–5 星美股要闻 + Notion 折叠版交互行情看板（`docs/tv-dashboard.html`） | [目录](./us%20stock%20bot/) · [说明](./us%20stock%20bot/README.md) |
| **09:05 第 2 棒** | 🇨🇳 **A 股开盘前瞻** | 周一至周五<br>（`09:30` 前完成；周六跳过） | `09:30` 开盘前自动融合三路输入：昨日 A 股收盘记忆、隔夜至盘前国内宏观政策与行业电报、以及第 1 棒刚生成的美股收盘正稿 + 实时富时 A50 / 离岸人民币 / 黄金 / 原油 / 期指基差，Notion 顶部同步嵌入折叠版交互行情看板（`docs/cn-dashboard.html`） | [目录](./a-share-bot/) · [说明](./a-share-bot/README.md) |
| **16:15 独立棒** | 🇨🇳 **A 股收盘复盘** | 周一至周五 | 量化追踪 10 大宽基与风格指数、交易所级市场宽度与涨跌停统计、两市成交额环比、255 日技术指标（`MA20`/`50`/`200`、`HV20`、`CLV`、`RVOL`、`RSI`、`%B`）、宽基 ETF 折溢价告警及 16 大高纯度机构主线；Notion 内置红涨绿跌交互看板并沉淀状态供次日盘前联动 | [目录](./a-share-bot/) · [说明](./a-share-bot/README.md) |

<details>
<summary><strong>📸 输出效果预览（点击展开 · 全部 5 个 Bot · Notion 归档 & 飞书卡片 2.0）</strong></summary>

> 以下为首屏高清预览（手机端可点击图片全屏缩放查看）；每组左侧为 Notion 知识库归档，右侧为飞书卡片 2.0 推送。完整长图可点击下方链接查看。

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

---

## 核心工程特性

- **并发预取与有界并行超时**：`run.py prefetch <chain>` 让下游网络抓取与第 1 棒写稿并行重叠；全部 5 个 Bot 内部采用带硬超时的 `parallel_map`、缓存代理探活与线程局部 HTTP 连接池复用，并通过 `os.replace` 原子写盘，遇美股休市则在行情检查后立即短路跳过。
- **无竞态跨 Bot 去重**：对 `daily_topic_ledger.json` 采用跨平台文件锁（POSIX `fcntl.flock` / Windows `msvcrt.locking`）与 `os.replace` 原子更新，统一归一化 URL 键（如 `x.com`/`twitter.com`、HN `?id=`）。
- **发稿新鲜度闸门与凭据脱敏**：按文件修改时间、日期和栏目身份校验阻断旧草稿误发；在报错日志落盘与 `curl -K -` 标准输入配置写入前自动脱敏 Webhook Token、代理密码与 API Key。
- **稳健的飞书卡片 2.0 投递**：执行 HTML 标签白名单（`<b>`、`<a href>`）校验，支持按群独立配置 `FEISHU_SECRET` / `FEISHU_SECRET_CN` 的 HMAC-SHA256 签名，针对飞书 ~20KB 卡片上限自动均衡分页，支持限流错误码（`11232`/`9499`）退避重试，并在失败时写入 `pending_messages.json` 快照用于恢复。
- **幂等 Notion 知识库与非阻塞同步**：按 `(日期, 信源, 类型)` 组合键原位更新并防范 `POST` 重试产生重复页面；通过 `_TokenBucket` 并发清理旧块、自动适配双列表格列宽、为美股与 A 股页面内嵌折叠式交互行情看板、将 GitHub 熟面孔折叠为 H3 Toggle、支持 `--async-notion` 后台异步归档，并提供 `shared/notion_reconcile.py` 用于离线扫描补录。
- **模块化运行时与防幻觉 Exa 核查**：共享基础设施拆分为清晰的门面层（`shared/_bot_core/`、`shared/_notion/`、`quant_utils.py`、`env_loader.py`、`bot_registry.py`），配套 **153 项离线单元测试** 及 Python `3.9 / 3.11 / 3.12` + Ruff CI 检查；股票 Bot 支持按需启用 Exa 三态核查（`confirmed` / `absent` / `cannot_verify`）防止编造异动催化。

---

## 仓库目录结构

```text
daily-bots/
├── README.md                              # 当前页面（简体中文默认主页）
├── README.en.md                           # English Homepage
├── AGENTS.md                              # 跨 Code Agent 公开仓库工程与写作规范
├── SECURITY.md                            # 安全漏洞私密反馈通道与边界声明
├── run.py                                 # 统一跨平台 CLI 入口（fetch/prefetch/render/send/health/reconcile）
├── pyproject.toml                         # Python 3.9+ 项目与 Ruff lint 配置
├── CONTRIBUTING.md                        # 架构规范与 PR 自检清单
├── LICENSE                                # MIT 开源协议
├── requirements.txt                       # 统一 Python 依赖
├── .env.example                           # 环境变量配置模板
├── .github/workflows/ci.yml               # Ubuntu (3.9/3.11/3.12) + Windows (3.11/3.12) · Ruff · compileall · 153 项离线单测
├── docs/
│   ├── assets/                            # 中英双语横向架构 SVG 与 screenshots/ 效果截图（28 张 WebP）
│   ├── dashboard.css                      # 共享交互看板主题与紧凑 iframe 布局样式
│   ├── dashboard-core.js                  # 共享行情图引擎（Lightweight Charts、安全 DOM 与兜底机制）
│   ├── tv-dashboard.html                  # 美股与加密 Notion 交互行情组件
│   ├── cn-dashboard.html                  # 中国 A 股 Notion 交互行情组件（红涨绿跌配色）
│   └── launchd-env.plist.example          # 可选 macOS LaunchAgent 配置模板
├── AI Daily News Bot/                     # 09:00 第 1 棒：全球 AI 产业日报
│   ├── daily_report.py                    # TLDR AI + 6 源 RSS 并发抓取与正文提取、3 日防自重复、飞书/Notion 投递
│   ├── prompt.md                          # AI 产业日报写稿规范（≤28 字主标题、首句不加粗）
│   └── README.md                          # 模块说明与效果展示
├── ai-builder-bot/                        # 09:00 第 2 棒：X 热点 & AI Builder（纯 X List）
│   ├── builder_report.py                  # twitterapi.io X List 抓取、类 HN 热度排序、去广告高赞回复与长文提取
│   ├── prompt.md                          # X 热点与 Builder 写稿规范（30秒速览 + 自然整段）
│   └── README.md                          # 模块说明与效果展示
├── github-hn-bot/                         # 09:00 第 3 棒：GitHub Trending + Hacker News Top 8
│   ├── github_hn_report.py                # 30 日 seen_history、4 日跨 Bot 账本递补与双端发布
│   ├── sources.py                         # GitHub Trending 全页抓新 + Firebase/Algolia HN 主备评论提取
│   ├── prompt.md / prompt_weekly.md       # 工作日日榜与周日周榜写稿规范
│   └── README.md                          # 模块说明与效果展示
├── us stock bot/                          # 09:05 第 1 棒：美股收盘 + 24h 加密行情
│   ├── stock_report.py                    # 跨资产行情、220 日量化、加密费率 OI、Nasdaq 日历、6 源 RSS 与 Exa 核查
│   ├── prompt_market.md / prompt_news.md  # 消息①（量化仪表盘）与消息②（4–5 星要闻）写稿规范
│   ├── watchlist.example.json             # 公开分层 AI 自选股配置模板（本地 watchlist.json 已 .gitignore）
│   └── README.md                          # 模块说明、AI 自选股方法论与效果展示
├── a-share-bot/                           # 09:05 第 2 棒 & 16:15：中国 A 股开盘前瞻与收盘复盘
│   ├── a_share_report.py                  # 双场次数据采集、255 日量化诊断、16 主线追踪与 5 日收盘记忆沉淀
│   ├── prompt_premarket.md / prompt_close.md  # 09:05 开盘前瞻与 16:15 收盘复盘写稿规范
│   └── README.md                          # 模块说明与效果展示
└── shared/                                # 模块化公共运行层、Agent 编排规范与离线测试
    ├── bot_utils.py / _bot_core/          # 公共能力门面与核心子包（网络/运行时/账本锁/飞书卡片/投递闸门/Exa 核查）
    ├── notion_archive.py / _notion/       # 幂等 Notion 同步引擎（client/blocks/rich_text/tables/summary）
    ├── quant_utils.py                     # 共享量化指标（Wilder RSI(14)、布林 %B、HV20、腾讯 K 线、5 日盘面记忆）
    ├── bot_registry.py                    # 5 个 Bot 元数据、别名、调度窗口与 Notion 信源单一真相源
    ├── env_loader.py                      # 跨平台 .env 与可选 macOS LaunchAgent plist 环境变量加载器
    ├── notion_reconcile.py                # 离线归档扫描与 Notion 补录工具
    ├── scheduled-tasks/                   # 3 条流水线 SKILL.md（ai-daily / morning-catchup-daily-bots / a-share-close）
    ├── tests/                             # 11 个全离线单元测试模块（153 项测试）
    └── README.md                          # 共享层架构与组件说明
```

---

## 快速开始（Windows / macOS / Linux）

### 1. 克隆仓库并安装依赖

```bash
git clone https://github.com/shirleyisdoingrightthings/daily-bots.git
cd daily-bots
pip install -r requirements.txt
```

### 2. 配置环境变量

```bash
cp .env.example .env
# 填入 FEISHU_WEBHOOK（使用 a-share-bot 时须另行配置 FEISHU_WEBHOOK_CN，不会回退至 FEISHU_WEBHOOK）
```

> - **按 Bot 拆分飞书群**：在任意 Bot 目录下放置独立 `.env`（例如 `github-hn-bot/.env`），子目录 `.env` 会自动覆盖根目录 `.env` 配置。
> - **前置依赖说明**：`ai-builder` 依赖付费第三方 X 数据接口 [twitterapi.io](https://twitterapi.io/)（其余 4 个 Bot 均基于免费公开数据源运行）。若本地网络访问 GitHub、X 或美股源受限，请在 `.env` 中设置 `HTTP_PROXY` / `HTTPS_PROXY`。

### 3. 端到端试跑单个 Bot

```bash
# 查看全部 5 个 Bot 别名与定时计划
python3 run.py list

# 第 1 步：确定性抓取源站上下文 -> logs/last_context.txt
python3 run.py ai-news fetch

# 第 2 步：由任意 AI Agent / 编程 CLI / LLM 脚本读取 `AI Daily News Bot/prompt.md`
#         与 `AI Daily News Bot/logs/last_context.txt`，将成稿保存至
#         `AI Daily News Bot/logs/report_draft.txt`

# 第 3 步：校验格式、推送飞书（可选 HMAC 加签）、归档 Notion 并更新共享账本
python3 run.py ai-news send
```

#### 兼容任意 AI Agent 或调度系统

- **Antigravity / `SKILL.md` 调度器**：直接指向 [`shared/scheduled-tasks/`](./shared/scheduled-tasks/README.md) 中的调度规范。
- **Claude Code / Codex / Gemini CLI / Cursor / cron**：串联 `python3 run.py <bot> fetch`，调用 CLI 或约 15 行的模型脚本生成 `logs/report_draft.txt`，再执行 `python3 run.py <bot> send`：

```python
# 极简第 2 步写稿适配器（兼容任意 OpenAI 协议或 Gemini API）
from pathlib import Path
from openai import OpenAI  # 或 google-genai / anthropic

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

## 可选：Notion 数据库建表规范（6 个必填属性）

如需启用 `NOTION_ARCHIVE_API_KEY` 与 `NOTION_ARCHIVE_DATABASE_ID`，请新建一个 Notion 数据库并严格按以下 **6 个属性名与字段类型** 配置（同时将该数据库 Share 给对应的 Notion Integration），以确保首次归档无 HTTP 400 报错：

| 属性名 | Notion 字段类型 | 示例值 |
| :--- | :--- | :--- |
| `标题` | **Title**（标题） | `2026-11-28 AI 产业日报` |
| `日期` | **Date**（日期） | `2026-11-28` |
| `周次` | **Select**（单选） | `2026-W48`（由 Notion 自动创建） |
| `信源` | **Select**（单选） | `🤖 AI 产业日报` / `🔥 X 热点 & AI Builder` / `🐙 GitHub & HN` / `🗽 美股与加密` / `🇨🇳 A股` |
| `类型` | **Select**（单选） | `日报` / `周盘点` / `开盘前瞻` / `收盘复盘` |
| `30秒速览` | **Text**（`rich_text`） | 自动提取的带圈序号核心速览 |

---

## 环境变量说明

| 变量名 | 适用模块 | 说明 |
| :--- | :--- | :--- |
| `FEISHU_WEBHOOK` / `FEISHU_WEBHOOK_CN` | 全部 Bot / A 股 | 飞书自定义机器人 Webhook 地址（`a-share-bot` 必须配置 `FEISHU_WEBHOOK_CN`，无回退） |
| `FEISHU_SECRET` / `FEISHU_SECRET_CN` | 可选（全部 / A 股） | 飞书 Webhook HMAC-SHA256 加签密钥（按各自 Webhook 自动计算 `timestamp` + `sign`） |
| `TWITTERAPI_IO_KEY` | X 热点 & AI Builder | 用于抓取公开 X List 的 [twitterapi.io](https://twitterapi.io/) 付费 API Key |
| `X_LIST_ID` | X 热点 & AI Builder | 数字格式的 X List ID 或完整 `https://x.com/i/lists/<id>` 链接 |
| `NOTION_ARCHIVE_API_KEY` | 可选（全部 Bot） | 用于每日自动归档的 Notion Internal Integration Token |
| `NOTION_ARCHIVE_DATABASE_ID` | 可选（全部 Bot） | 目标 Notion 数据库 ID（字段须符合上方 6 列规范） |
| `BOT_ASYNC_NOTION` | 可选（全部 Bot） | 设为 `1`（或在执行 `run.py <bot> send` 时附加 `--async-notion`）使飞书投递后在后台异步同步 Notion |
| `US_STOCK_NOTION_EMBED_URL` | 可选（美股） | 托管的 `docs/tv-dashboard.html` URL，自动嵌入美股 Notion 页面顶部折叠 Toggle |
| `A_SHARE_NOTION_EMBED_URL` | 可选（A 股） | 托管的 `docs/cn-dashboard.html` URL，自动嵌入 A 股 Notion 页面顶部折叠 Toggle |
| `WATCHLIST_FILE` | 可选（美股） | 私有分层自选股 `watchlist.json` 的自定义路径 |
| `EXA_API_KEY` / `ENABLE_EXA_ENRICH` | 可选（股票 Bot） | 设 `ENABLE_EXA_ENRICH=1` 以通过 Exa 核查未覆盖异动股催化 |
| `EXA_AGENT_EFFORT` | 可选（Exa） | 固定核查档位：`minimal` / `low` / `medium`（默认）/ `high` |
| `COINGECKO_API_KEY` / `CMC_API_KEY` | 可选（美股） | 可选 API Key，用于提升加密行情与恐贪指数接口限额 |
| `HTTP_PROXY` / `HTTPS_PROXY` | 可选（全部 Bot） | 出站网络受限时的本地代理地址 |
| `BOT_PLIST_PREFIX` | 可选（仅 macOS） | 对应 `~/Library/LaunchAgents/<prefix>.<bot-id>.plist` 的文件名前缀 |

---

## 测试与日常运维

所有单元测试均 100% 离线运行，不产生任何外部网络调用：

```bash
# 运行全部离线单元测试（153 项）
python3 -m unittest discover -s shared/tests -v

# 全仓 Python 3.9+ 语法检查
python3 -m compileall -q -x '([/\\]\.git[/\\]|[/\\]logs[/\\]|[/\\]__pycache__[/\\])' .

# 一键并发预抓取 09:00 AI 流水线全网信源
python3 run.py prefetch ai-daily

# 第 1 棒更新共享账本后，<50ms 本地渲染下游上下文
python3 run.py render ai-builder

# 预览本地已归档但尚未同步至 Notion 的历史报告（仅预览，不写入）
python3 run.py reconcile --dry-run

# 运行 09:00 AI 三合一流水线跨平台串行健康检查
python3 run.py chain-health
```

---

## 参与贡献与开源协议

- 欢迎提交贡献——架构规范与 PR 自检清单请参阅 [CONTRIBUTING.md](./CONTRIBUTING.md)。
- 基于 [MIT License](./LICENSE) 开源发布。
