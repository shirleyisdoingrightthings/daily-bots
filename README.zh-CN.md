# Daily Bots — AI 与金融市场自动日报流水线

[![CI](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml/badge.svg)](https://github.com/shirleyisdoingrightthings/daily-bots/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg)](https://www.python.org/)

🌐 [English](./README.md) | **简体中文**

**每天早上不用再自己刷 30 个网页、X 时间线、GitHub 榜单和财经快讯。**

`daily-bots` 是一套经过日常实盘与内容创作长期打磨的开源自动情报系统：由 **5 个独立 Bot** 组成 **3 条按时间顺序运行的定时流水线**，每天自动完成 **AI 产业新闻、X（Twitter）热点与一线 Builder 实操、GitHub & Hacker News、美股与加密收盘、A 股开盘前瞻与收盘复盘** 的抓取、去重、核验与中文写稿，并自动推送到 **飞书卡片 2.0** 和 **Notion 知识库**。

> **为什么这套架构特别容易复用？（零大模型绑定）**
> 仓库里所有 Python 脚本只负责确定性的「抓数据 → 去重 → 发飞书 → 存 Notion」，**不硬编码任何大模型 API**。每一份日报的写作风格、排版模板和筛选标准全部写在普通 Markdown 文件（`prompt.md`）里——你可以直接接 Gemini、Claude、GPT、Codex 或你常用的任意 AI Agent 来跑，改提示词就像改笔记一样简单。

---

## 系统架构（按每天时间先后顺序）

所有定时任务严格按 **北京时间（UTC+8）** 先后触发，各板块之间零冲突、跨栏目自动去重：

```mermaid
flowchart LR
    subgraph S1["09:00 每日 · AI Daily 三合一（串行去重）"]
        direction LR
        A1["① AI 产业日报<br/>TLDR + 6 大 AI 媒体"] --> A2["② X 热点 &amp; AI Builder<br/>纯自建 X List 高赞热评"] --> A3["③ GitHub &amp; HN 早报<br/>每日新星 + 极客热榜"]
    end

    subgraph S2["09:05 周一至周六 · 早间行情流水线（09:30 前送达）"]
        direction LR
        M1["① 美股收盘 &amp; 加密日报<br/>周二至周六 · 周一自动跳过"] --> M2["② A 股开盘前瞻<br/>周一至周五 · 承接美股与盘前电报"]
    end

    subgraph S3["16:15 周一至周五 · A 股收盘复盘"]
        direction LR
        C1["A 股收盘量化复盘<br/>沉淀收盘记忆供次日盘前联动"]
    end

    OUT["统一输出与知识沉淀<br/>飞书卡片 2.0 自动推送 + Notion 数据库原位归档"]

    S1 --> OUT
    S2 --> OUT
    S3 --> OUT
```

### 每个 Bot 怎么工作？（单模块三步 & 多模块高速流水线）

- **单模块模式（`fetch → draft → send`）**：
  1. **`fetch`（Python 抓取）**：并发拉取当日一手素材、跑完跨天/跨 Bot 去重，按 `<42 KB` 精简结构写入本地 `logs/last_context.txt`。
  2. **`draft`（AI Agent 写稿）**：AI 读取 `logs/last_context.txt` 和该模块的 `prompt*.md`，按大白话规范写出初稿到 `logs/report_draft.txt`。
  3. **`send`（Python 投递与归档）**：自动校验草稿新鲜度与格式、清洗 HTML、推送到飞书卡片 2.0、原位同步到 Notion（支持 `--async-notion` 后台异步归档），更新共享账本并自动打印 `run.log` 末行状态。
- **多模块链路加速（`prefetch → render`）**：运行 `python3 run.py prefetch <ai-daily|morning-catchup>` 即可一次并发拉齐第 1 棒完整上下文与第 2/3 棒的原始网络缓存（`logs/raw_cache*.json`）；前序 `send` 加 `--async-notion` 后，后续仅需用 `python3 run.py render <bot>`（`<50ms` 本地组装最新账本或美股正稿）即可无缝接力写稿。

---

## 两大核心流水线详解

### 一、每日 `09:00` · AI Daily 三合一（一份都不能少，且互不重复）

三条 AI 日报在同一个定时任务里**严格按 1 → 2 → 3 顺序串行执行**，后一棒会自动读取前一棒刚写完的共享账本（`daily_topic_ledger.json`），彻底告别“同一条新闻在三个群里看三遍”：

| 顺序 | 栏目名称 | 每天帮你看什么？ | 核心亮点 | 模块文档 |
| :---: | :--- | :--- | :--- | :--- |
| **第 1 棒** | 🤖 **AI 产业日报** | 全球大模型发布、芯片算力、投融资、政策监管与机器人大事件 | 并发抓取 TLDR AI + 6 家垂直 AI 媒体并提取原文；全部改为 `≤28 字` 自洽中文主标题（禁用模糊「后续：」前缀）+ 首句不加粗，带 3 天防复读闸门 | [目录](./AI%20Daily%20News%20Bot/) · [说明](./AI%20Daily%20News%20Bot/README.md) |
| **第 2 棒** | 🔥 **X 热点 & AI Builder** | X（Twitter）全网 AI 焦点争论 + 一线开发者实操工作流 + 深度长文 | **只抓你自己在 X 维护的精选 List**（通过 `twitterapi.io` 免登读取，零封号风险）；按类 HN 热度分（`赞 + 评×12 + 转×3 + 引×8`）挑出高赞讨论帖，并发抓取**去广告高赞评论区交锋**与 X Article / 外链正文，以无废话 `30秒速览` 与自然整段交锋呈现 | [目录](./ai-builder-bot/) · [说明](./ai-builder-bot/README.md) |
| **第 3 棒** | 🐙 **GitHub & HN 早报** | GitHub 今日新上榜开源工具 + Hacker News 极客热榜 Top 8 | **新星优先、熟面孔折叠**：场景定位直接进标题括号、删掉适用建议与条目拆分，功能与 Build 姿势融为自然整段，连霸老项目折入 Notion 三级折叠标题；HN 以 Firebase/Algolia 主备并发抓评提炼真实高赞交锋融入正文，配无条数行内讨论链接，撞车前两棒自动从 `#9–#12` 递补 | [目录](./github-hn-bot/) · [说明](./github-hn-bot/README.md) |

---

### 二、金融行情闭环：美股、加密与 A 股是怎么联动的？

金融板块围绕真实交易时段拆成 **早间 `09:05` 串行** 与 **盘后 `16:15` 复盘**，形成“隔夜外盘 → A 股盘前 → A 股收盘 → 次日盘前”的完整交易日记闭环：

| 时间（北京时间） | 栏目名称 | 什么时候跑？ | 每天帮你看什么？ | 模块文档 |
| :--- | :--- | :--- | :--- | :--- |
| **09:05 第 1 棒** | 🗽 **美股收盘 & 加密行情** | 周二至周六<br>（周一自动跳过） | 刚收盘的美股买方量化盘面（核心指数、日内收口位置 CLV / 相对量能 RVOL、美债 2Y/10Y、VIX 期限结构、30 股广度、信用利差与 220 日技术位）+ 24h 主流加密币价与资金费率/OI + 你的自定义分层自选股 + 隔夜高星要闻，并在 Notion 顶部自动嵌折叠版实时交互行情图 | [目录](./us%20stock%20bot/) · [说明](./us%20stock%20bot/README.md) |
| **09:05 第 2 棒** | 🇨🇳 **A 股开盘前瞻** | 周一至周五<br>（09:30 开盘前送达，周六自动跳过） | **三路信息合一**：自动承接「① 昨天 A 股收盘记忆 + ② 昨夜至盘前国内政策/行业电报 + ③ 第 1 棒刚写完的美股收盘 & 实时富时 A50/离岸人民币/金油/期指基差」，Notion 顶部同步嵌入折叠版红涨绿跌实时交互行情看板 | [目录](./a-share-bot/) · [说明](./a-share-bot/README.md) |
| **16:15 独立棒** | 🇨🇳 **A 股收盘复盘** | 周一至周五 | 覆盖 10 大宽基与大小盘/成长红利风格差、交易所级零重叠涨跌与连板封板率、两市成交额精确环比与 20 日均额比、255 日量化技术指标、沪深 300 龙头 ETF 折溢价告警与 16 大主线轮动；内置红涨绿跌交互行情看板并沉淀记忆库喂给次日盘前 | [目录](./a-share-bot/) · [说明](./a-share-bot/README.md) |

---

## 核心工程保障（为什么它能长期稳定跑？）

- **并发预取与有界并行超时**：`run.py prefetch <链路>` 将下游网络抓取提前并发，所有 Bot 内部抓取均采用带硬超时保护的 `parallel_map()`、代理探活缓存与线程局部连接池复用；状态与缓存均通过同目录临时文件 + `os.replace` 原子落盘，美股休市日在行情查询后立即短路跳过。
- **跨 Bot 原子加锁去重**：共享账本 `daily_topic_ledger.json` 采用跨平台文件锁（POSIX `fcntl.flock` / Windows `msvcrt.locking`）+ `os.replace` 原子写入，统一归一化 `x.com`/`twitter.com`、HN `?id=` 等链接，彻底消除并发写坏或重复播报。
- **发稿前硬闸门与全面脱敏**：发送前自动校验草稿修改时间、日期与栏目身份，防止误发旧草稿；日志、报错与 `curl -K -` 凭据配置全面脱敏 Webhook Token、代理密码与 API Key。
- **飞书卡片 2.0 稳健投递**：HTML 白名单清洗，支持 `FEISHU_SECRET` / `FEISHU_SECRET_CN` 按群独立 HMAC-SHA256 签名校验，超过 20KB 单卡限制自动均衡分页并加 `(n/N)` 编号，支持飞书限流码（`11232`/`9499`）自动退避重试，并在推送失败时留存 `pending_messages.json` 载荷快照。
- **Notion 知识库幂等归档与异步解耦**：按「日期 + 信源 + 类型」原位更新并保护 `POST` 超时重入不建重复页，采用 `_TokenBucket` 并发删旧块，支持美股/A 股折叠实时行情看板、GitHub 熟面孔三级折叠标题、`--async-notion` 后台异步归档以及 `shared/notion_reconcile.py` 离线补录。
- **模块化共享层与防幻觉核查**：共享基础设施拆为清晰门面（`shared/_bot_core/`、`shared/_notion/`、`quant_utils.py`、`env_loader.py`、`bot_registry.py`），配套 **153 项离线单元测试**与 Python `3.9 / 3.11 / 3.12` + Ruff CI 检查；股票 Bot 可按需开启 Exa 三态核查（`confirmed` / `absent` / `cannot_verify`），绝不编造涨跌理由。

---

## 仓库目录结构

```text
daily-bots/
├── README.md                      # English Homepage
├── README.zh-CN.md                # 当前页面（简体中文主页）
├── run.py                         # 统一跨平台 CLI 入口（fetch/prefetch/render/send/health/reconcile）
├── pyproject.toml                 # Python 3.9+ 项目与 Ruff 静态检查配置
├── LICENSE                        # MIT 开源协议
├── CONTRIBUTING.md                # 架构规范与 PR 自检清单
├── requirements.txt               # 统一 Python 依赖
├── .env.example                   # 环境变量配置模板
├── .github/workflows/ci.yml       # Ubuntu (3.9/3.11/3.12) + Windows (3.11/3.12) · Ruff · compileall · 153 项离线测试 CI
├── docs/
│   ├── dashboard.css              # 共享交互看板样式与紧凑 iframe 布局
│   ├── dashboard-core.js          # 共享行情图核心引擎（Lightweight Charts、安全 DOM 与源站兜底）
│   ├── tv-dashboard.html          # Notion 嵌入式美股 & 加密实时交互行情看板
│   ├── cn-dashboard.html          # Notion 嵌入式 A 股红涨绿跌实时交互行情看板
│   └── launchd-env.plist.example  # 可选 macOS LaunchAgent 配置模板
├── AI Daily News Bot/             # 09:00 第 1 棒：全球 AI 产业日报
├── ai-builder-bot/                # 09:00 第 2 棒：X 热点 & AI Builder（纯 X List）
├── github-hn-bot/                 # 09:00 第 3 棒：GitHub Trending + HN Top 8
├── us stock bot/                  # 09:05 第 1 棒：美股收盘 + 24h 加密 + 自选股
├── a-share-bot/                   # 09:05 第 2 棒 & 16:15：A 股开盘前瞻与收盘复盘
└── shared/                        # 模块化运行时（_bot_core/、_notion/、quant_utils 等）、SKILL.md 规范与 153 项单测
```

---

## 5 分钟快速上手（Windows / macOS / Linux 通用）

### 第 1 步：克隆仓库并安装 Python 依赖

```bash
git clone https://github.com/shirleyisdoingrightthings/daily-bots.git
cd daily-bots
pip install -r requirements.txt
```

### 第 2 步：填写你的配置（飞书 / Notion / X List）

```bash
cp .env.example .env
# 打开 .env，填入 FEISHU_WEBHOOK（使用 A 股 Bot 时必须另填 FEISHU_WEBHOOK_CN，不会静默回退到 FEISHU_WEBHOOK）
```

> - **多飞书群分流**：想把不同日报推到不同飞书群？在对应 Bot 文件夹里单独放一个 `.env`（如 `github-hn-bot/.env`），它会自动覆盖根目录的 `.env`。
> - **前置说明（提前避坑）**：除 `ai-builder` 依赖付费第三方接口 [twitterapi.io](https://twitterapi.io/) 外，其余 4 个 Bot 全部免费数据源直跑；国内网络访问海外源时在 `.env` 配置本地 `HTTP_PROXY` / `HTTPS_PROXY` 即可。

### 第 3 步：试跑一条日报（以 AI 产业日报为例）

```bash
# 查看全部 5 个 Bot 别名与定时节奏
python3 run.py list

# 1. 抓取今日素材 -> 自动落盘到 logs/last_context.txt
python3 run.py ai-news fetch

# 2. 让任意 AI Agent / 编程 CLI 读取 `AI Daily News Bot/prompt.md` + `logs/last_context.txt`
#    把生成的中文日报保存到 `AI Daily News Bot/logs/report_draft.txt`

# 3. 校验格式、推送飞书（自动支持加签校验）、归档 Notion 并更新去重账本
python3 run.py ai-news send
```

#### 不用 Antigravity 也能跑？（通用对接方式）
- **使用 Antigravity 等 `SKILL.md` 定时调度器**：直接指向 [`shared/scheduled-tasks/`](./shared/scheduled-tasks/README.md) 里的三份规范即可全自动运行。
- **使用 Claude Code / Codex / Gemini CLI / Cursor / crontab / GitHub Actions**：只需按三步串起命令——先跑 `python3 run.py <bot> fetch`，再用 12 行脚本或你的大模型 CLI 生成 `logs/report_draft.txt`，最后执行 `python3 run.py <bot> send`：

```python
# 极简 Step 2 写稿适配器（兼容任意 OpenAI / Gemini / Claude SDK）
from pathlib import Path
from openai import OpenAI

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

## 可选：Notion 数据库建表清单（6 个必填字段）

如果你开启了 `NOTION_ARCHIVE_API_KEY` 和 `NOTION_ARCHIVE_DATABASE_ID`，请先在 Notion 新建一个数据库并**严格按以下 6 个中文字段名与属性类型建表**（再把该数据库 Share 给你的 Integration），即可零报错首次归档：

| 字段名（精确匹配） | Notion 属性类型 | 示例值 |
| :--- | :--- | :--- |
| `标题` | **Title（标题）** | `2026-11-28 AI 产业日报` |
| `日期` | **Date（日期）** | `2026-11-28` |
| `周次` | **Select（单选）** | `2026-W48`（首次写入自动创建） |
| `信源` | **Select（单选）** | `🤖 AI 产业日报` / `🔥 X 热点 & AI Builder` / `🐙 GitHub & HN` / `🗽 美股与加密` / `🇨🇳 A股` |
| `类型` | **Select（单选）** | `日报` / `周盘点` / `开盘前瞻` / `收盘复盘` |
| `30秒速览` | **Text（文本）** | 自动提炼的 ①②③ 极简速览 |

---

## 常用环境变量速查

| 变量名 | 适用模块 | 用途说明 |
| :--- | :--- | :--- |
| `FEISHU_WEBHOOK` / `FEISHU_WEBHOOK_CN` | 全部模块 / A 股 | 飞书自定义机器人 Webhook 地址（`FEISHU_WEBHOOK_CN` 为 A 股必填，不回退） |
| `FEISHU_SECRET` / `FEISHU_SECRET_CN` | 可选（全部 / A 股） | 飞书机器人加签密钥（按对应群独立计算 HMAC-SHA256 `timestamp` + `sign`） |
| `TWITTERAPI_IO_KEY` | X 热点 & AI Builder | [twitterapi.io](https://twitterapi.io/) 付费 API Key，用于免登拉取公开 X List |
| `X_LIST_ID` | X 热点 & AI Builder | 你在 X 创建的公开 List ID 或完整链接 |
| `NOTION_ARCHIVE_API_KEY` | 可选（全部） | Notion 内部集成 Token（开启每日自动归档） |
| `NOTION_ARCHIVE_DATABASE_ID` | 可选（全部） | 目标 Notion 数据库 ID（按上方 6 字段建表） |
| `BOT_ASYNC_NOTION` | 可选（全部） | 设为 `1`（或在 `run.py <bot> send` 时附加 `--async-notion`）使飞书发送后在后台异步归档 Notion |
| `US_STOCK_NOTION_EMBED_URL` | 可选（美股） | 托管的 `docs/tv-dashboard.html` 链接，自动嵌入美股 Notion 顶部折叠看板 |
| `A_SHARE_NOTION_EMBED_URL` | 可选（A 股） | 托管的 `docs/cn-dashboard.html` 链接，自动嵌入 A 股 Notion 顶部折叠看板 |
| `WATCHLIST_FILE` | 可选（美股） | 私有分层自选股 `watchlist.json` 路径 |
| `EXA_API_KEY` / `ENABLE_EXA_ENRICH` | 可选（股票 Bot） | 设 `ENABLE_EXA_ENRICH=1` 开启未覆盖异动股 Exa 事实核查 |
| `EXA_AGENT_EFFORT` | 可选（Exa） | 固定核查档位：`minimal` / `low` / `medium`（默认）/ `high` |
| `COINGECKO_API_KEY` / `CMC_API_KEY` | 可选（美股） | 提升加密行情与恐贪指数接口限额（不填也可走免费兜底） |
| `HTTP_PROXY` / `HTTPS_PROXY` | 可选（全部） | 本地代理地址（网络直连不通时配置） |
| `BOT_PLIST_PREFIX` | 可选（仅 macOS） | 对应 `~/Library/LaunchAgents/<prefix>.<bot-id>.plist` 凭据前缀 |

---

## 本地测试与运维巡检

所有单元测试 100% 离线运行，不消耗任何 API 额度：

```bash
# 运行全部离线单元测试（共 153 项）
python3 -m unittest discover -s shared/tests -v

# 全仓 Python 3.9+ 语法检查
python3 -m compileall -q -x '([/\\]\.git[/\\]|[/\\]logs[/\\]|[/\\]__pycache__[/\\])' .

# 一键并发预抓取 09:00 AI 流水线全网素材
python3 run.py prefetch ai-daily

# 第 1 棒更新账本后，<50ms 本地渲染第 2 棒过滤后上下文
python3 run.py render ai-builder

# 检查本地有哪些历史归档漏同步到了 Notion（仅预览，不写入）
python3 run.py reconcile --dry-run

# 一键跨平台巡检早间 09:00 AI 三合一流水线运行状态
python3 run.py chain-health
```

---

## 参与贡献与开源协议

- 欢迎 Star、提 Issue 或提交 PR，提交前请先阅读 [CONTRIBUTING.md](./CONTRIBUTING.md)。
- 本项目基于 [MIT License](./LICENSE) 开源，个人与商业项目均可自由改造使用。
