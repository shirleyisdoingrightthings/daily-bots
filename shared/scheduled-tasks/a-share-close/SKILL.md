---
name: a-share-close
description: 每周一至周五 16:15 抓取并推送《🇨🇳 A股收盘复盘》（纯 A 股），同时沉淀下一交易日盘前记忆底座
---

若上次同日同场次的飞书卡片仍待核实，保留原稿及投递记录，暂停该栏目的写稿和发送。核对群内卡片后再恢复。

目标：每周一至周五 **16:15**（A 股收盘后），抓取全天收盘行情、全市场真实宽度与涨跌停情绪、大小盘/成长红利风格差、255 日量化技术指标（MA20/50/200、HV20/HV60、Z_vol、CLV、RVOL、Wilder RSI(14)、布林 %B）、股债/期指/宽基 ETF 代理、16 大高纯度机构主线及 Exa 权威催化，写出《🇨🇳 A股收盘复盘》推送至 A 股飞书机器人并同步 Notion，同时更新 `logs/market_memory.json` 与 `logs/archive/YYYY-MM-DD_close.txt` 供下一交易日盘前联动。

> **两条执行铁律**：
> - `fetch` 后使用 `read_file` 读取 `a-share-bot/logs/last_context.txt` 与 `a-share-bot/prompt_close.md`，严禁重复 `fetch`。
> - 写稿落盘一律使用 `write_file`（`Overwrite: true`）写入 `a-share-bot/logs/report_cn_close.txt`，严禁 `cat <<EOF`。

### 步骤 1 — 抓取
执行命令（若当前 Agent 沙盒拦截网络，请放行联网执行，例如在 Antigravity 中传 `BypassSandbox: true`）：
```bash
python3 run.py a-share fetch close
```
从仓库根目录运行，时间为北京时间。按本次 stdout 标记决定；命令失败或缺少成功标记时，汇报原因，勿使用遗留上下文。
- `=== SKIP_ALREADY_RAN ===` / `=== SKIP_NON_TRADING_DAY ===` / `=== SKIP_EXPIRED ===` / `=== SKIP_NO_DATA ===`：立即停止并如实汇报。
- 退出 0 且出现 `=== FETCH_CLOSE_OK ===`：并行读取 `a-share-bot/logs/last_context.txt` 与 `a-share-bot/prompt_close.md`。

### 步骤 2 — 写稿
严格遵循 `a-share-bot/prompt_close.md` 写出《🇨🇳 A股收盘复盘》（结论前置、6 大主线统一三行层级格式、领跌主线严禁混入收涨股、客观状态灯与 🚦 状态定档与观察标尺（禁止仓位比例与下单指令）），用 `write_file`（`Overwrite: true`）写入 `a-share-bot/logs/report_cn_close.txt`。

### 步骤 3 — 发送与核对
```bash
python3 run.py a-share send close
```
按当次输出、交易日和 `close` 场次核对以下四项。退出 0 后入口会回显 `run.log` 末行，无需额外 `tail`。若提示本场已运行，汇报跳过，不能用旧日志判定本次新发。

1. **飞书**。核对本场投递记录。若任一卡片回执未知，保留原稿和 `a-share-bot/logs/delivery_state.json`，停止重发，汇报需核对的群内卡片。
2. **Notion**。在 `a-share-bot/logs/run.jsonl` 核对本场 `notion_ok`，如实汇报成功或失败。异步启动时按 `notion_attempt` 匹配完成记录，仍在后台则报待归档。
3. **收盘正稿**。读取 `a-share-bot/logs/archive/YYYY-MM-DD_close.txt`，确认日期和正文对应本场。
4. **跨日记忆**。读取 `a-share-bot/logs/market_memory.json`，核对 `cn` 含当日收盘条目。快照缺失、盘中快照或写入失败时，单列原因。正稿与记忆均确认后，才汇报下一交易日 09:05 前瞻的材料已就绪；单项缺失时勿重发飞书。
