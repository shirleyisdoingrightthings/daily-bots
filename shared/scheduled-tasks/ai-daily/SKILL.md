---
name: ai-daily
description: 每天 09:00 按 1. AI 产业日报 → 2. X 热点 & AI Builder（纯 X List）→ 3. GitHub Trending & Hacker News 顺序三合一串行抓取、跨 Bot 账本去重、写稿并推送至飞书与 Notion
---

目标：每天早上 **09:00**，由本任务在**同一个主控会话内**严格按 **`1. AI 产业日报 → 2. X 热点 & AI Builder（纯 X List）→ 3. GitHub Trending & Hacker News`** 的先后顺序三合一串行完成抓取、去重、写稿、飞书推送与 Notion 归档。

- **模型识别与自主 Orchestrate 原则**：主会话直接识别并运行在用户在 Automations 界面为本任务选定的最新模型上（不硬编码模型版本）。主 Agent 拥有**自主 Orchestrate 权**：若第 3 棒上下文偏长，可按需通过 `invoke_subagent(TypeName="self", Model="flash")` 委派独立子会话起草初稿，避免单会话尾段上下文过载；主 Agent 须在 `send` 前完成事实、链接保真与排版把关。

> **⚠️ 为什么采用 09:00 三合一串行（极简 + 零重复 + 零唤醒竞态）？**
> 1. **第 1 棒《AI 产业日报》**：客观事实雷达（≤28 字中文主标题 + 首句不加粗 + 3 日自重复拦截），`send` 原子加锁写入当日共享账本 `shared/logs/daily_topic_ledger.json`。
> 2. **第 2 棒《X 热点 & AI Builder》**（目录：`ai-builder-bot/`）：纯自建 X List（`twitterapi.io` 直连），按 HN 风格综合讨论热度分（`赞 + 评×12 + 转×3 + 引×8`）排序，并发抓取去广告 Relevance 高赞评论区（单帖作者自评限 1 席）、X Article 全文与外链博客正文，拦截 `ICYMI` 与近 5 天自重复；一站式覆盖 X 全网焦点争论、一线 Builder 实操工具与深度长文。
> 3. **第 3 棒《GitHub Trending & Hacker News 早报》**：读取近 4 天跨 Bot 共享账本（零唤醒竞态 & 防跨日冷饭），GitHub 全页新星优先挖掘（全局不足自动补抓 Python/TS 分榜，熟面孔折叠）+ HN Top 8 自动从 `#9–#12` 递补，且仅记实发条目进 `seen_history.json`。周一至周六出日榜（`=== FETCH_OK ===`），周日出周榜（`=== WEEKLY_OK ===`）。

**时间线**：每天 `09:00` 触发（主力）→ `10:00` 由 `python3 run.py chain-health` 按相同顺序三块串行做轻量化健康检查（仅核查状态与新鲜本地草稿重发兜底）。

> 以下所有路径均相对于本仓库根目录（统一跨平台入口：`run.py`）；共享层位于 `shared/`。

⚠️ **两条工具执行铁律（防截断 & 防 `$` 吞字）：**
1. **防截断**：执行 `prefetch` / `render` / `fetch` 后，完整输出已自动落盘到各 bot 的 `logs/last_context.txt`。请直接使用 `read_file` 读取 `logs/last_context.txt`，严禁重复执行抓取。
2. **防 `$` 变量吞字**：写稿落盘时，必须使用 `write_file`（`Overwrite: true`）写入各 bot 的 `logs/report_draft.txt`，严禁使用 `cat <<EOF` 或 `echo`。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
## 步骤 0 — 并行预抓取（Stage 1 完整上下文 + Stage 2/3 原始缓存）
执行一次命令并发拉取全链路素材（若遇沙盒配置报错或拦截网络/本地代理，请使用 `BypassSandbox: true`）：
```bash
python3 run.py prefetch ai-daily
```
该命令会同时启动：
- `ai-news` `fetch`（生成 `AI Daily News Bot/logs/last_context.txt`）
- `ai-builder` `raw-fetch`（原子落盘 `ai-builder-bot/logs/raw_cache.json`，不读账本）
- `github-hn` `raw-fetch`（原子落盘 `github-hn-bot/logs/raw_cache.json`，含 HN 12 条候选）

注意记录 `ai-news` 是否输出 `=== SOURCE_ALERT ===`（若有，原样记下并在最终汇报单列「源健康」），以及各棒的 `SKIP_*` / `NO_*` 状态。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
## 第一部分（第 1 棒）：AI 产业日报

**每日统一出《AI 产业日报》（包括周日，不再出周回顾）。**

### 步骤 1 — 读取预抓取素材
对照步骤 0 中 `ai-news` 的状态标记决定：
- `=== SKIP_ALREADY_RAN ===` / `=== SKIP_PROXY ===` / `=== NO_NEWS ===`：记录状态并进入第二部分。
- `=== FETCH_OK ===`：使用 `read_file` 读取 `AI Daily News Bot/logs/last_context.txt` 与 `AI Daily News Bot/prompt.md`，进入步骤 2。

### 步骤 2 — 写稿
严格按 `AI Daily News Bot/prompt.md` 写稿（≤28 字自洽中文主标题、禁用「后续：」前缀且跟进新闻正文首句补半句前情 + 去掉 `📄 The Details：` + 首句不加粗 + 对照 `RECENT_SELF_HEADLINES` 防隔日自重复 + 最多 12 条倒序），用 `write_file`（`Overwrite: true`）写入 `AI Daily News Bot/logs/report_draft.txt`。

### 步骤 3 — 发送与核对（即时更新账本 + 后台异步 Notion 归档）
```bash
python3 run.py ai-news send --async-notion
```
命令退出 `0` 时会自动打印 `AI Daily News Bot/logs/run.log` 末行状态（无需额外 `tail`），且当日共享账本 `daily_topic_ledger.json` 已即时更新，立即进入第二部分。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
## 第二部分（第 2 棒）：X 热点 & AI Builder（纯 X List · HN 风格高赞高评）

### 步骤 1 — 本地渲染最新账本过滤上下文（<50ms，零重抓）
```bash
python3 run.py render ai-builder
```
（若 `raw_cache.json` 缺失或过期会自动平滑回退至完整 `fetch`。）按 stdout 标记决定：
- `=== SKIP_ALREADY_RAN ===` / `=== SKIP_PROXY ===` / `=== FEED_ERROR ===` / `=== NO_TWEETS ===`：记录状态并进入第三部分。
- `=== FETCH_OK ===`：使用 `read_file` 读取 `ai-builder-bot/logs/last_context.txt` 与 `ai-builder-bot/prompt.md`，进入步骤 2。

### 步骤 2 — 写稿（可按需委派隔离上下文子代理起草）
严格按 `ai-builder-bot/prompt.md` 写稿（可按需通过 `invoke_subagent(TypeName="self", Model="flash")` 在干净上下文中读取 `last_context.txt` 与 `prompt.md` 起草并由主 Agent 复核把关；标题 `<b>🔥 X 热点 & AI Builder · [日期]</b>`；`⚡ 30秒速览` 直接罗列今日重点、零开篇废话；≤28 字明确直给主标题挂主原推直链不重复；彻底删掉 `👤 人物 + 赞评转` 整行与默认互动数字；正文以 1–2 段自然整段概括原帖与高赞评论/转发交锋、不用固定模板标签和默认 bullet，无评论素材绝不编造；拦截 `ICYMI` 与 `RECENT_SELF_HEADLINES` 冷饭；可选文末 `⚡ 短讯雷达`），用 `write_file`（`Overwrite: true`）写入 `ai-builder-bot/logs/report_draft.txt`。

### 步骤 3 — 发送与核对
```bash
python3 run.py ai-builder send --async-notion
```
命令退出 `0` 时会自动打印 `ai-builder-bot/logs/run.log` 末行状态（无需额外 `tail`），随即进入第三部分。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
## 第三部分（第 3 棒）：GitHub Trending & Hacker News 早报

### 步骤 1 — 本地渲染最新账本过滤上下文（<50ms，零重抓）
```bash
python3 run.py render github-hn
```
（若 `raw_cache.json` 缺失或过期会自动平滑回退至完整 `fetch`。）按 stdout 标记决定：
- `=== SKIP_ALREADY_RAN ===` / `=== SKIP_PROXY ===` / `=== NO_DATA ===`：记录状态并进入汇报。
- `=== FETCH_OK ===`（周一至周六日榜）或 `=== WEEKLY_OK ===`（周日周榜）：
  使用 `read_file` 读取 `github-hn-bot/logs/last_context.txt`，并按模式读取 `github-hn-bot/prompt.md`（日榜）或 `github-hn-bot/prompt_weekly.md`（周榜），进入步骤 2。

### 步骤 2 — 写稿（可按需委派隔离上下文子代理起草）
严格按对应 `prompt.md` / `prompt_weekly.md` 写稿（可按需通过 `invoke_subagent(TypeName="self", Model="flash")` 在干净上下文中起草并由主 Agent 把关）：
- GitHub 板块：`🆕 新上榜项目` 保持老面孔往后折叠、新面孔优先递补；把精简场景定位写进仓库标题括号内（无 `#`、无 `🏷️`、删除 `适用建议` 独立行），并将仓库功能解释与个人 Build 姿势/劝退合并为 1 段自然整段（内容确实偏长再分段，禁用 bullet）；`🔁 持续霸榜熟面孔` 收拢到文末折叠三级标题区（每条 1 句简述 + `<b>（见 MM月DD日 推送）</b>`）；
- HN 板块：精选 Top 8，遇到 `🔁 今日 09:00 前序 AI 日报已播` 条目时优先从候选池（#9–#12）递补未播新帖；标题直给核心主题（≤28 字），删掉 `Original:`/`Best·Top`/赞评灰字行与具体评论条数，取消 bullet points 合并为 1–2 段整段呈现并在句中挂无条数的 `<a href="HN讨论串URL">HN 讨论</a>`；严禁“讨论见评论区”等空泛套话，必须从上下文提炼 2–3 条具体高赞/正反方观点融入正文；
- 用 `write_file`（`Overwrite: true`）写入 `github-hn-bot/logs/report_draft.txt`。

### 步骤 3 — 发送与核对
```bash
python3 run.py github-hn send --async-notion
```
命令退出 `0` 时会自动打印 `github-hn-bot/logs/run.log` 末行状态（无需额外 `tail`）。

━━━━━━━━━━━━━━━
## 汇报格式

用中文简要汇报三块执行结果：

```text
AI 早间 09:00 三合一流水线（产业日报 → X 热点 & AI Builder → GitHub & HN）
  · 1. AI 产业日报：{状态}
  · 2. X 热点 & AI Builder：{状态}
  · 3. GitHub & HN 早报：{状态}
```

若任一块出现 `SOURCE_ALERT`，在状态后单列一节「源健康」原样列出；没有则不提。
注意：不修改任何脚本或 plist；同一块的 fetch/send 不要重复跑；任一块失败不阻塞下一块。
