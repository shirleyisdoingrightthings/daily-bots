# Daily Bots — AI 与金融市场自动情报流水线

[![CI](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml/badge.svg)](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg)](https://www.python.org/)

🌐 [English](./README.md) | **简体中文**

`daily-bots` 是一个由 **5 个独立 Bot** 组成的模块化自动情报 Monorepo，按 **3 条定时流水线** 覆盖 **AI 产业日报、X 热点 & AI Builder、GitHub & Hacker News、美股与加密货币、A 股盘前与收盘**。仓库坚持零大模型绑定：Python 脚本（`*_report.py`）仅负责确定性抓数、去重与校验，写作规则以纯 Markdown（`prompt*.md`）维护，既可由 **`dbot` 终端 CLI** 秒看直出，也可自动投递 **飞书卡片 2.0 + Notion 数据库**。

> **快速跳转**：[系统架构](#系统架构) · [定时流水线](#定时流水线) · [仓库目录结构](#仓库目录结构) · [快速开始与实拍预览](#快速开始) · [核心工程与文档](#核心工程特性与参考文档)

---

## 系统架构

所有定时流水线默认按 **北京时间（`BOT_TZ=Asia/Shanghai`，部署在 UTC 服务器亦不漂移）** 顺序触发，各环节之间零重叠且自动执行跨栏目去重：

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/assets/architecture-zh-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="./docs/assets/architecture-zh-light.svg">
  <img alt="Daily Bots 横向系统架构图" src="./docs/assets/architecture-zh-light.svg" width="100%">
</picture>

- **单模块模式（`fetch → draft → send`）**：`fetch` 并发拉取一手信源至 `logs/last_context.txt`；AI Agent（或 `python3 run.py <bot> draft`）读取对应 `prompt*.md` 与上下文生成 `logs/report_draft.txt`；`send` 执行新鲜度与栏目校验、推送飞书卡片 2.0、幂等归档 Notion 并更新共享账本。
- **串行链路加速与无头执行（`prefetch → render` / `run.py auto`）**：`python3 run.py prefetch <ai-daily|morning-catchup>` 让下游网络抓取与第 1 棒写稿并发重叠，`--async-notion` 将 Notion 写入转入后台，`python3 run.py render <bot>` 在 `<50ms` 内本地组装最新上下文，`python3 run.py auto <bot|ai-daily|morning-catchup>` 支持直接在普通 VPS / NAS 的 `crontab` 中端到端运行。

---

## 定时流水线

| 时间（`UTC+8`） | 栏目 | 终端指令 | 覆盖焦点 | 目录 |
| :--- | :--- | :--- | :--- | :--- |
| **`09:00` 第 1 棒** | [🤖 **AI 产业日报**](./AI%20Daily%20News%20Bot/README.md) | `dbot ai` | 全球基础模型、算力基础设施、投融资、政策与机器人动态（TLDR + 6 源 RSS） | [`AI Daily News Bot/`](./AI%20Daily%20News%20Bot/) |
| **`09:00` 第 2 棒** | [🔥 **X 热点 & AI Builder**](./ai-builder-bot/README.md) | `dbot x` | 公开自建 X List 焦点争论、去广告高赞回复与长文提取（`twitterapi.io`） | [`ai-builder-bot/`](./ai-builder-bot/) |
| **`09:00` 第 3 棒** | [🐙 **GitHub & HN**](./github-hn-bot/README.md) | `dbot gh-hn` | GitHub 日榜/周榜新上榜仓库挖掘与 Hacker News Top 8 讨论提炼 | [`github-hn-bot/`](./github-hn-bot/) |
| **`09:05` 第 1 棒** *（周二至周六）* | [🗽 **美股收盘 & 加密行情**](./us%20stock%20bot/README.md) | `dbot us` / `dbot us-news` | 买方量化美股仪表盘、24h 加密行情、可选分层 AI 自选股与 4–5 星要闻 | [`us stock bot/`](./us%20stock%20bot/) |
| **`09:05` 第 2 棒** *（周一至周五）* | [🇨🇳 **A 股开盘前瞻**](./a-share-bot/README.md) | `dbot cn -pre` | `09:30` 前融合昨日 A 股收盘记忆、国内政策电报与隔夜美股/A50 | [`a-share-bot/`](./a-share-bot/) |
| **`16:15` 独立棒** *（周一至周五）* | [🇨🇳 **A 股收盘复盘**](./a-share-bot/README.md) | `dbot cn -close` | 10 大宽基、255 日量化、交易所级宽度、16 大机构主线与 5 日收盘记忆沉淀 | [`a-share-bot/`](./a-share-bot/) |

---

## 仓库目录结构

```text
daily-bots/
├── run.py                  # 统一跨平台 CLI 与 `dbot` 入口（demo/终端直看/doctor/fetch/prefetch/render/draft/auto/send）
├── .env.example            # 环境变量模板（飞书、X List、Notion、Exa、代理）
├── AI Daily News Bot/      # 09:00 第 1 棒：全球 AI 产业日报
├── ai-builder-bot/         # 09:00 第 2 棒：X 热点 & AI Builder（纯自建 X List）
├── github-hn-bot/          # 09:00 第 3 棒：GitHub Trending + Hacker News Top 8
├── us stock bot/           # 09:05 第 1 棒：美股收盘 + 24h 加密行情（`us_catalog` / `us_sources` / `us_context` / `market_events`）
├── a-share-bot/            # 09:05 第 2 棒 & 16:15：A 股前瞻与复盘（`cn_catalog` / `cn_sources` / `market_context_cn`）
├── shared/                 # 公共运行层（_bot_core、_notion、quant_utils、samples、SKILL.md、271 项 Python + 5 项 JS 单测）
└── docs/                   # 配置参考（SETUP.md）、架构 SVG、输出截图与交互行情看板组件
```

---

## 快速开始

先按你的使用方式二选一：

| 方案 | 适用人群 | 输出渠道 | API / 大模型需求 | 上手耗时 |
| :--- | :--- | :--- | :--- | :--- |
| **方案一：终端直出 `dbot`** | 不想配定时任务/飞书/Notion，在终端秒看与方案二同源的中文精读稿 | 终端直出（ANSI 配色 + OSC 8 可点链接 / `--plain` / `--json`） | `dbot demo` 与读归档为 `0` Key；现场中文 `--fresh` 需配置 `BOT_AGENT_CMD` 或 `BOT_LLM_API_KEY` | ~30 秒 |
| **方案二：定时自动推送（Agent 或 Cron）** | 希望自动按点跑完 3 条流水线，在飞书群与 Notion 看板接收日报 | 飞书卡片 2.0 + Notion 6 字段知识库 | 飞书 Webhook（及可选 Notion / `twitterapi.io` / `EXA_API_KEY`），支持 `SKILL.md` Agent 或 `run.py auto` 无人值守 | ~5 分钟 |

### 方案一：终端直出 `dbot`（零飞书 / 零 Notion 快速上手）

1. **一次安装**（默认永久注册 `dbot` 命令；不再需要时运行 `python3 -m pip uninstall -y daily-bots` 即可永久移除，保留仓库与本地归档）：
   ```bash
   git clone https://github.com/shirleyisdoingrightthings/daily-bots.git
   cd daily-bots
   python3 -m pip install -e .
   dbot demo          # 0 配置秒看内置脱敏示例（ANSI 配色 + OSC 8 可点击链接）
   dbot doctor        # 检查 Python、BOT_TZ、休市表覆盖与分层配置
   ```
   > `pip install -e .` 仅限源码目录 editable 安装（各模块按仓库相对路径定位同级目录，不支持非 editable wheel 打包运行）。不想安装时可直接在仓库内运行 `python3 run.py <指令>`；多 Python 环境、PEP 668 或免安装永久别名配置见 [`docs/SETUP.md#terminal-cli-setup`](./docs/SETUP.md#terminal-cli-setup)。

2. **指令清单**：

| 快捷命令 | 对应栏目与默认输出板块 | 补充参数说明 |
| :--- | :--- | :--- |
| `dbot us` | 美股收盘 & 加密行情（`核心数据及状态` + `盘面核心定性与主线` + `领涨/领跌 Top 3`） | 加 `--full` 展开状态定档与观察标尺、异动个股与自选明细 |
| `dbot us-news` | 美股要闻（`⚡ 30秒速览` + 4–5 星精选要闻） | 独立查看要闻 |
| `dbot cn` / `cn-pre` / `cn-close` | A 股开盘前瞻 / 收盘复盘（`cn` 按时间自动识别；支持 `-pre` / `-close`） | 默认隐藏状态定档与观察标尺（加 `--full` 展开） |
| `dbot ai` | AI 产业日报（`⚡ 30秒速览` + 分级要闻） | 覆盖模型、算力、投融资与机器人 |
| `dbot x` | X 热点 & AI Builder（`⚡ 30秒速览` + 5–7 条讨论帖 + `⚡ 短讯雷达`） | 需配置 `TWITTERAPI_IO_KEY` 与 `X_LIST_ID` |
| `dbot gh` / `dbot hn` / `dbot gh-hn` | GitHub 今日新星榜（`--all` 附熟面孔） / HN Top 8 / 完整合刊 | 支持拆分单看或看合刊 |
| `dbot ai-daily` / `dbot market` / `dbot today` | AI 三合一联播（`ai` + `x` + `gh-hn`） / 市场联播 / 今日全部 5 栏目 | 复合批量终端输出 |
| `dbot demo [频道]` | 0 配置离线预览内置脱敏中文示例（默认 `ai`） | 可试 `dbot demo us --full`、`dbot demo cn-close`、`dbot demo today` |
| `dbot status` / `dbot doctor` | 5 个 Bot 今日运行与归档状态 / 分层环境自检（`--online`） | 检查 `BOT_TZ` 与休市表覆盖，附内置速查表；严格脱敏绝不打印密钥 |

3. **两种运行模式** *（将 `<cmd>` 替换为 `us`、`cn`、`ai`、`x`、`gh-hn`、`ai-daily` 等）*：
   - **`dbot <cmd>`（默认 · 秒读本地最新成稿）**：0 网络 / 0 LLM，毫秒级读取今日最新稿件（同日内按文件修改时间 `mtime` 在方案二归档与 `--fresh` 草稿间自动取最新一份；若今日尚未出稿则自动回退最近归档）。
   - **`dbot <cmd> --fresh`（按需现抓 · 现场出中文精读稿）**：忽略旧归档，现场抓取当日数据，并调用写稿后端输出完整中文精读稿（仅终端展示并覆写本地草稿，不推飞书、不归档 Notion、不写跨 Bot/跨天状态；遇美股或 A 股休市日自动跳过不更新，零抓取、零 Token 消耗）。后端在 `.env` 中二选一：
     - **复用本机订阅 CLI（推荐，无额外 API 账单）**：配置 `BOT_AGENT_CMD`（如 `"claude -p --output-format json"`、`"codex exec"`、`'gemini -p "按输入规范输出" --output-format json'` 或 `"agy --disable-slash-commands --output-format json -p {prompt}"`；可选 `BOT_AGENT_CMD_COMPOSITE` 为 `ai-daily` / `market` / `today` 等复合视图单独指定更强主控模型、单栏目走轻量高速模型，带 `--output-format json` 时展示精确 Token 消耗，纯文本 CLI 自动估算并标注 `~`）；
     - **直连大模型 REST（免装 CLI）**：配置 `BOT_LLM_API_KEY`（+ 可选 `BOT_LLM_MODEL` / `BOT_LLM_MODEL_COMPOSITE` / `BOT_LLM_BASE_URL` / `BOT_LLM_PROVIDER`，返回精确 API Token 用量）。
   - *常用修饰参数*：`--full`（展开状态标尺与明细）、`--date YYYY-MM-DD`（查看指定日期）、`--plain`（去色纯文本展开 URL）、`--json`。

<details>
<summary><strong>📸 终端 CLI 实拍效果预览（点击展开 · <code>dbot</code> 零飞书 / 零 Notion · 环境自检 + 全 6 栏目全景）</strong></summary>

> **`--fresh` 示例**（直接用本机订阅 CLI 或 REST Key 按需现抓现写，并实时汇报各步耗时与 Token 用量）：
> ```bash
> # 1. 在 .env 二选一配置 BOT_AGENT_CMD（如 "agy --disable-slash-commands --output-format json -p {prompt}"）或 BOT_LLM_API_KEY
> dbot doctor        # 2. 确认 [2] 终端写稿层 显示 [OK]
> dbot ai --fresh    # 3. 现场抓取最新 AI 产业新闻直出中文精读稿
> ```
> 所有青色标题与行内链接均已内置标准 OSC 8 可点击超链接（在 iTerm2、Warp、Ghostty、VS Code 或 Windows Terminal 中按 `⌘+单击` / `Ctrl+单击` 即可直接跳转；在 macOS 自带 Terminal 中加 `--plain` 可展开明文 URL）。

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

### 方案二：定时自动推送（飞书 + Notion · AI Agent 或无头 Cron）

按 `BOT_TZ=Asia/Shanghai` 定时写稿、推群并归档：

1. 准备至少一个飞书群自定义机器人 Webhook（`FEISHU_WEBHOOK` 与/或 A 股专用的 `FEISHU_WEBHOOK_CN`），按需准备 Notion 6 字段数据库与 `TWITTERAPI_IO_KEY`。
2. 将下面这段指令连同仓库链接发给 **Antigravity、Claude Code、Codex、Cursor 或 Gemini CLI**：
   ```text
   请帮我克隆 https://github.com/shirleyisdoingrightthings/daily-bots.git，先阅读 AGENTS.md、.env.example 与 docs/SETUP.md 并安装依赖，运行 `python3 run.py doctor`，引导我填写飞书 Webhook（及可选 Notion 6 字段数据库 / twitterapi.io X List / 代理），跑通 `python3 run.py doctor --online` 后按 shared/scheduled-tasks/ 配置定时任务。
   ```
3. 跑通 `python3 run.py doctor --online` 后，按 `shared/scheduled-tasks/` 接入 Agent 定时调度器；若部署在普通 Linux VPS / NAS，也可直接用 `crontab` + `python3 run.py auto <ai-daily|morning-catchup|a-share close>` 无人值守运行（详见 [`docs/SETUP.md#headless-cron-deployment`](./docs/SETUP.md#headless-cron-deployment)）。

<details>
<summary><strong>📸 飞书卡片 2.0 与 Notion 归档效果预览（点击展开 · 全部 5 个 Bot）</strong></summary>

> 每组左侧为 Notion 知识库归档，右侧为飞书卡片 2.0 推送。完整长图可点击下方链接查看。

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
| **抓取层（Fetch）** | `ai-news`、`gh`/`hn`、`us-stock`、`a-share`（4/5 模块全部免费直抓，0 API Key） | `TWITTERAPI_IO_KEY` + `X_LIST_ID`（仅 `ai-builder` / `dbot x` 必需）；可选 `EXA_API_KEY` + `ENABLE_EXA_ENRICH=1`（美股/A 股异动龙头催化补盲核查） |
| **写稿层（Drafting）** | 读已有归档为 `0` LLM Key；`BOT_AGENT_CMD` 直接复用本机订阅 CLI（`"claude -p"` / `"codex exec"` / `'gemini -p "..."'` / `"agy -p {prompt}"`）运行 `--fresh` | `BOT_LLM_API_KEY`（+ 可选 `BOT_LLM_MODEL` / `BOT_LLM_BASE_URL` / `BOT_LLM_PROVIDER`）走纯 `requests` REST |
| **推送层（Delivery）** | `run.py <bot> send --local-only` 跳过飞书与 Notion，仅本地归档 | `FEISHU_WEBHOOK` / `FEISHU_WEBHOOK_CN`（可选 HMAC 加签密钥）、`NOTION_ARCHIVE_API_KEY` + `NOTION_ARCHIVE_DATABASE_ID` |

> 完整环境变量、Notion 6 字段建表规范、极简 Python 写稿适配器与运维测试命令：**[配置与运维参考指南](./docs/SETUP.md)** · **[调度器 `SKILL.md` 编排规范](./shared/scheduled-tasks/README.md)**

---

## 核心工程特性与参考文档

- **核心工程特性与共享运行时** → [`shared/README.md#key-engineering-highlights`](./shared/README.md#key-engineering-highlights) *（并发预取与有界超时、跨进程原子账本锁、发稿新鲜度与脱敏闸门、飞书卡片 2.0 分页加签、幂等 Notion 归档、Exa 三态核查）*
- **环境配置、Notion 建表与自部署指南** → [`docs/SETUP.md`](./docs/SETUP.md) · [`.env.example`](./.env.example) *（Agent 引导配置清单、飞书 Webhook、`twitterapi.io` 与 X List、Notion 6 字段建表规范、自定义 LLM 适配器）*
- **离线测试与日常运维命令** → [`docs/SETUP.md#testing-and-operations`](./docs/SETUP.md#testing-and-operations) *（271 项离线 Python 单测 + 5 项 JS 看板测试、`compileall`、`check_repo_hygiene.py`、`demo`、`doctor`、`prefetch`/`render`、`draft`/`auto`、`reconcile`、`chain-health`）*
- **Agent 调度规范（`SKILL.md`）与交互看板** → [`shared/scheduled-tasks/README.md`](./shared/scheduled-tasks/README.md) · [`docs/tv-dashboard.html`](./docs/tv-dashboard.html) · [`docs/cn-dashboard.html`](./docs/cn-dashboard.html)
- **跨 Code Agent 仓库规范** → [`AGENTS.md`](./AGENTS.md)

---

## 参与贡献、安全与协议

- **参与贡献**：架构规范与 PR 自检清单请参阅 [`CONTRIBUTING.md`](./CONTRIBUTING.md)。
- **安全策略**：私密漏洞反馈通道与边界声明请参阅 [`SECURITY.md`](./SECURITY.md)。
- **开源协议**：基于 [`MIT License`](./LICENSE) 发布。
