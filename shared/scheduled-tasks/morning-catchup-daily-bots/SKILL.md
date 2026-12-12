---
name: morning-catchup-daily-bots
description: 每周一至周六早 09:05 严格串行运行：第 1 棒《美股收盘 & 加密行情日报》→ 第 2 棒《🇨🇳 A股开盘前瞻》（北京时间 09:25 前发送 A 股盘前稿）
---

若上次同日同场次的飞书卡片仍待核实，保留原稿及投递记录，暂停该栏目的写稿和发送。核对群内卡片后再恢复。

目标：每周一至周六 **09:05**，在**同一个主控会话内严格串行执行**早间跨市场行情流水线，A 股盘前稿须在**北京时间 09:25 前**调用发送，Notion 按实际归档状态汇报：
1. **第 1 棒（09:05 立刻启动）**：`us stock bot`（美股收盘 & 加密行情日报，周二至周六出稿；周一无美股新收盘场次时自动 `SKIP_NO_NEW_SESSION` 跳过）。
2. **第 2 棒（紧接第 1 棒完成后立刻启动，北京时间 09:25 前发送 A 股盘前稿）**：`a-share-bot` `premarket`（🇨🇳 A 股开盘前瞻；周一至周五出稿，融合可用的最新美股日报正稿 + 前一交易日 A 股收盘复盘 + 盘后至盘前宏观政策电报；周六非交易日自动 `SKIP_NON_TRADING_DAY` 跳过）。

> **执行与模型调度原则**：
> - 本任务对 **09:05 → 09:25 时效窗口**要求极高，建议由当前主控模型直接高效完成两棒串行写稿与核校；所有写稿口径、星级标准与排版细则**一律以各 bot 目录下的 `prompt_*.md` 为唯一真相源**。
> - **防截断**：执行 `prefetch` / `render` / `fetch` 后直接使用 `read_file` 读取 `logs/last_context.txt`，严禁重跑抓取。
> - **防 `$` 吞字**：写稿落盘一律使用 `write_file`（`Overwrite: true`），严禁 `cat <<EOF` 或 `echo`。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
## 步骤 0 — 09:05 并行预抓取（美股完整上下文 + A 股盘前原始行情/电报/K 线）
执行命令（若当前 Agent 沙盒拦截网络或本地代理，请放行联网执行，例如在 Antigravity 中传 `BypassSandbox: true`）：
```bash
python3 run.py prefetch morning-catchup
```
该命令会并发拉取 `us-stock fetch` 与 `a-share raw-fetch premarket`（原子落盘 `a-share-bot/logs/raw_cache_premarket.json`，零美股正稿依赖）。

逐项核对 `[prefetch]` 的 bot、退出码和输出标记。整体退出 0 只说明至少一个子进程退出 0。美股读本次 `FETCH_OK` 上下文，A 股只在自己的子任务 `rc=0` 且出现 `RAW_FETCH_OK` 后进入渲染。某棒返回跳过标记、失败或缺少预期标记时，记录该棒原因，继续其余就绪栏目。勿用遗留上下文，勿因单棒失败重跑整条链。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
## 第一棒（09:05）：美股收盘 & 加密行情日报（`us stock bot`）

### 步骤 1 — 读取预抓取素材
对照步骤 0 中 `us-stock` 的状态标记决定：
- `=== SKIP_ALREADY_RAN ===`：今天已推送过 → 记「已跳过」，**立即进入第二棒（A 股开盘前瞻）**。
- `=== SKIP_NO_NEW_SESSION ===`：无新美股交易日（周一或美股假期）→ 记「无新交易日，已跳过」，**立即进入第二棒（A 股开盘前瞻）**。
- `=== SKIP_PROXY ===` / `=== SKIP_NO_QUOTES ===`：记未推送原因，**仍继续执行第二棒（A 股开盘前瞻）**。
- 退出 0 且出现 `=== FETCH_OK ===`：并行用 `read_file` 读取 `us stock bot/logs/last_context.txt`、`us stock bot/prompt_market.md`、`us stock bot/prompt_news.md`，进入步骤 2。

### 步骤 2 — 写两稿（严格遵循 `prompt_market.md` 与 `prompt_news.md`）
1. 按 `us stock bot/prompt_market.md` 写出《美股收盘 & 加密行情日报》并 `write_file`（`Overwrite: true`）写入 `us stock bot/logs/report_market.txt`。
2. 按 `us stock bot/prompt_news.md` 写出《美股要闻》（仅选 4–5 星高价值要闻，日期明确、严禁相对星期词）并 `write_file`（`Overwrite: true`）写入 `us stock bot/logs/report_news.txt`。

### 步骤 3 — 发送与核对（后台异步 Notion 归档，无需 `tail`）
```bash
python3 run.py us-stock send --async-notion
```
按本次命令输出分别核对行情和要闻的卡片。仅部分送达时保留两稿与 `us stock bot/logs/delivery_state.json`；回执未知时停止重发，先核实群内对应卡片。立即进入 A 股这一棒，无需等待后台 Notion 归档。

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
## 第二棒（紧接第一棒，09:25 前完成）：🇨🇳 A股开盘前瞻（`a-share-bot`）

### 步骤 1 — 渲染可用的美股正稿、前一交易日 A 股收盘材料及电报
执行命令（若 `raw_cache_premarket.json` 缺失或过期会自动平滑回退至完整 `fetch`）：
```bash
python3 run.py render a-share premarket
```
按 stdout 标记决定：
- `=== SKIP_ALREADY_RAN ===`：今日盘前已推送 → 记「已跳过」，进入汇报。
- `=== SKIP_NON_TRADING_DAY ===`：周六/非交易日 → 记「非交易日，已跳过」，进入汇报。
- `=== SKIP_EXPIRED ===`：已超过 09:24 开盘前瞻有效窗口（已进入 09:25 集合竞价/开盘时段）→ 记「已过盘前窗口，自动跳过」，进入汇报。
- `=== SKIP_NO_DATA ===`：行情抓取失败 → 记「数据缺失未推送」，进入汇报。
- 退出 0 且出现 `=== FETCH_PREMARKET_OK ===`：并行用 `read_file` 读取 `a-share-bot/logs/last_context.txt` 与 `a-share-bot/prompt_premarket.md`，进入步骤 2。

### 步骤 2 — 写稿（严格遵循 `a-share-bot/prompt_premarket.md`）
1. 严格对齐买方量化交易台结构（结论前置 + 255 日量化锚点 + 🚦 早盘状态定档与观察标尺（禁止仓位比例与下单指令） + 三大核心看点），融合：
   - **前一日 A 股收盘复盘**（归档 + State Store 记忆 + 255 日 MA20/50/200 · HV20/HV60 · Z_vol · CLV · RVOL · RSI · 布林 %B）；
   - **上一交易日 15:00 收盘后至今日 09:24 前的国内宏观政策与行业电报**；
   - **实时跨资产先导锚（富时 A50 / 离岸人民币 USDCNH / 伦敦金 / 布油 / BTC）与今早美股日报核心映射**（遇美股休市严格执行防二次计价规则）。
2. 使用 `write_file`（`Overwrite: true`）将纯正文写入 `a-share-bot/logs/report_cn_premarket.txt`。

### 步骤 3 — 发送与核对

写完盘前稿，在调用发送命令前立即复核北京时间（例如 `TZ=Asia/Shanghai date +%H:%M:%S`）。盘前窗口为 08:30 至 09:24:59。09:25:00 起保留草稿，汇报「已过盘前窗口，未发送」并停止本棒。当前发送入口依赖调用方完成此项复核。仅在有效窗口内执行：

```bash
python3 run.py a-share send premarket
```
核对本场投递结果。回执未知时保留原稿与投递记录，停止该棒重发。

━━━━━━━━━━━━━━━
## 汇报格式

```text
早间行情串行流水线（09:05 美股 & 加密 → 09:25 前 A 股开盘前瞻）
  · 1. 美股收盘 & 加密行情日报：{状态}
  · 2. 🇨🇳 A股开盘前瞻：{状态}
```

按本次输出及各 bot 的 `logs/run.jsonl` 核对日期和场次。退出 0 时会回显 `run.log` 末行，无需额外 `tail`；命令若提示已发，汇报跳过。分别列出飞书送达及 Notion 状态，按 `notion_attempt` 匹配后台结果，`notion_ok=true` 报已归档，`false` 报失败，仍在后台则报待归档。

若出现 `SOURCE_ALERT` 或加密恐贪指数双源失败，在状态后单列一句提示；无异常则不提。
