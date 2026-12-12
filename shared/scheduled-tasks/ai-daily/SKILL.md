---
name: ai-daily
description: 每天 09:00 按 1. AI 产业日报 → 2. X 热点 & AI Builder（纯 X List）→ 3. GitHub Trending & Hacker News 顺序并行预抓取、串行出稿、跨 Bot 账本去重、写稿并推送至飞书与 Notion
---

若上次同日同场次的飞书卡片仍待核实，保留原稿及投递记录，暂停该栏目的写稿和发送。核对群内卡片后再恢复。

目标：每天早上 **09:00**，由本任务在**同一个主控会话内**严格按 **`1. AI 产业日报 → 2. X 热点 & AI Builder（纯 X List）→ 3. GitHub Trending & Hacker News`** 的先后顺序在一次并行预抓取后串行完成去重、写稿、飞书推送与 Notion 归档。

主会话按棒处理。第 2 或第 3 棒可以委派隔离上下文的子代理起草，主会话在发送前复核事实、链接和格式。各栏目的选题、去重与排版以当棒所读 prompt 为准。

> 以下所有路径均相对于本仓库根目录（统一跨平台入口：`run.py`）；共享层位于 `shared/`。

⚠️ **两条工具执行铁律（防截断 & 防 `$` 吞字）：**
1. **防截断**：执行 `prefetch` / `render` / `fetch` 后，完整上下文在该棒 fetch 或 render 成功后落盘；raw-fetch 只生成缓存。请直接使用 `read_file` 读取 `logs/last_context.txt`，严禁重复执行抓取。
2. **防 `$` 变量吞字**：写稿落盘时，必须使用 `write_file`（`Overwrite: true`）写入各 bot 的 `logs/report_draft.txt`，严禁使用 `cat <<EOF` 或 `echo`。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
## 步骤 0 — 并行预抓取（Stage 1 完整上下文 + Stage 2/3 原始缓存）
执行一次命令并发拉取全链路素材（若当前 Agent 沙盒拦截网络或本地代理，请放行联网执行，例如在 Antigravity 中传 `BypassSandbox: true`）：
```bash
python3 run.py prefetch ai-daily
```
该命令会同时启动：
- `ai-news` `fetch`（生成 `AI Daily News Bot/logs/last_context.txt`）
- `ai-builder` `raw-fetch`（原子落盘 `ai-builder-bot/logs/raw_cache.json`，不读账本）
- `github-hn` `raw-fetch`（原子落盘 `github-hn-bot/logs/raw_cache.json`，含 HN 12 条候选）

逐项读取 `[prefetch]` 的 bot、`rc` 和标记。整体退出 0 只表示至少一个子进程退出 0。第 1 棒需 `rc=0` 且有 `FETCH_OK`；第 2、3 棒各自需 `rc=0` 且有 `RAW_FETCH_OK`，到该棒才运行 render。遇跳过、无数据、错误或缺少预期标记时记录该棒结果，继续其他就绪栏目。出现 `SOURCE_ALERT` 时保留原文。部分成功后勿重跑整条预抓取。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
## 第一部分（第 1 棒）：AI 产业日报

**每日统一出《AI 产业日报》（包括周日，不再出周回顾）。**

### 步骤 1 — 读取预抓取素材
对照步骤 0 中 `ai-news` 的状态标记决定：
- `=== SKIP_ALREADY_RAN ===` / `=== SKIP_PROXY ===` / `=== NO_NEWS ===`：记录状态并进入第二部分。
- `=== FETCH_OK ===`：使用 `read_file` 读取 `AI Daily News Bot/logs/last_context.txt` 与 `AI Daily News Bot/prompt.md`，进入步骤 2。

### 步骤 2 — 写稿
按当棒 prompt 写稿，用 `write_file`（`Overwrite: true`）写入 `AI Daily News Bot/logs/report_draft.txt`。

### 步骤 3 — 发送与核对（即时更新账本 + 后台异步 Notion 归档）
```bash
python3 run.py ai-news send --async-notion
```
按文末规则核对本次飞书送达和账本，再进入第二部分。后台 Notion 归档可以继续运行。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
## 第二部分（第 2 棒）：X 热点 & AI Builder（纯 X List · HN 风格高赞高评）

### 步骤 1 — 本地渲染最新账本过滤上下文（优先使用原始缓存）
```bash
python3 run.py render ai-builder
```
（若 `raw_cache.json` 缺失或过期会自动平滑回退至完整 `fetch`。）按本次 stdout 标记决定；命令失败或缺少成功标记时，记录该棒原因，继续其余就绪栏目。
- `=== SKIP_ALREADY_RAN ===` / `=== SKIP_PROXY ===` / `=== FEED_ERROR ===` / `=== NO_TWEETS ===`：记录状态并进入第三部分。
- `=== FETCH_OK ===`：使用 `read_file` 读取 `ai-builder-bot/logs/last_context.txt` 与 `ai-builder-bot/prompt.md`，进入步骤 2。

### 步骤 2 — 写稿（可按需委派隔离上下文子代理起草）
按当棒 prompt 写稿，用 `write_file`（`Overwrite: true`）写入 `ai-builder-bot/logs/report_draft.txt`。

### 步骤 3 — 发送与核对
```bash
python3 run.py ai-builder send --async-notion
```
按文末规则核对本次飞书送达和账本，再进入第三部分。后台 Notion 归档可以继续运行。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
## 第三部分（第 3 棒）：GitHub Trending & Hacker News 早报

### 步骤 1 — 本地渲染最新账本过滤上下文（优先使用原始缓存）
```bash
python3 run.py render github-hn
```
（若 `raw_cache.json` 缺失或过期会自动平滑回退至完整 `fetch`。）按本次 stdout 标记决定；命令失败或缺少成功标记时，记录该棒原因，继续其余就绪栏目。
- `=== SKIP_ALREADY_RAN ===` / `=== SKIP_PROXY ===` / `=== NO_DATA ===`：记录状态并进入汇报。
- `=== FETCH_OK ===`（周一至周六日榜）或 `=== WEEKLY_OK ===`（周日周榜）：
  使用 `read_file` 读取 `github-hn-bot/logs/last_context.txt`，并按模式读取 `github-hn-bot/prompt.md`（日榜）或 `github-hn-bot/prompt_weekly.md`（周榜），进入步骤 2。

### 步骤 2 — 写稿（可按需委派隔离上下文子代理起草）
按渲染标记选择的 prompt 写稿，用 `write_file`（`Overwrite: true`）写入 `github-hn-bot/logs/report_draft.txt`。

### 步骤 3 — 发送与核对
```bash
python3 run.py github-hn send --async-notion
```
按下列规则核对本次发送和归档。

━━━━━━━━━━━━━━━
## 汇报格式

每棒在交接前核对以下状态，最后用中文逐栏汇报。

- **飞书**。按本次命令输出和各 bot 的 `logs/run.jsonl` 区分送达、已发跳过和失败。退出 0 后会回显 `run.log` 末行，无需额外 `tail`，末行可能来自上次运行。回执未知时保留原稿和 `logs/delivery_state.json`，停止该棒重发，汇报需核对的群内卡片。
- **账本**。前序栏目已送达时，核对 `shared/logs/daily_topic_ledger.json` 当日条目的标题或链接，再渲染下一棒。若账本写入失败或缺条目，后续栏目对照已送达正稿人工去重，并单列账本异常，勿为补账本重发飞书。
- **Notion**。按本次 `notion_attempt` 匹配归档记录，`notion_ok=true` 报已归档，`false` 报失败和原因，后台尚无完成记录则报待归档。

```text
AI 早间 09:00 三合一流水线（产业日报 → X 热点 & AI Builder → GitHub & HN）
  · 1. AI 产业日报：{状态}
  · 2. X 热点 & AI Builder：{状态}
  · 3. GitHub & HN 早报：{状态}
```

若任一块出现 `SOURCE_ALERT`，在状态后单列一节「源健康」原样列出；没有则不提。
注意：不修改任何脚本或 plist；同一块的 fetch/send 不要重复跑；任一块失败不阻塞下一块。
