# 🇨🇳 A-Share Stock Bot (`a-share-bot`)

> [← Back to Daily Bots Root README](../README.md) · [简体中文主页](../README.zh-CN.md)

**A 股买方量化与策略决策机器人**，覆盖 **周一至周五 `09:05` 开盘前瞻（`premarket`，紧接美股收盘串行并在 `09:30` 前完成）** 与 **工作日 `16:15` 收盘复盘（`close`）** 双场次。确定性脚本负责行情采集、255 日量化指标计算、交易所级宽度统计、政策电报过滤与 5 日收盘记忆维护；AI Agent 仅按 `prompt_premarket.md` / `prompt_close.md` 撰写精简研报并投递至独立 **A 股飞书群** 与 **Notion 知识库**。

---

## 工作流架构

```mermaid
flowchart TD
    T1["09:05 Mon-Fri 串行第 2 棒<br/>premarket（09:24 前完成）"] --> F1["run.py prefetch morning-catchup<br/>或 run.py render a-share premarket"]
    F1 --> C1["自动融合三路输入<br/>1. 昨日 A 股收盘记忆（market_memory + archive）<br/>2. 15:00 至 09:24 国内宏观政策电报<br/>3. 刚生成的美股日报正稿 + 实时 A50 / 汇率 / 金油"]
    C1 --> G1{"09:25 窗口或非交易日?"}
    G1 -- "是" --> S1["SKIP_EXPIRED / SKIP_NON_TRADING_DAY"]
    G1 -- "有效窗口" --> D1["AI Agent 按 prompt_premarket.md 写稿<br/>-> logs/report_cn_premarket.txt"]
    D1 --> P1["run.py a-share send premarket<br/>飞书加签推送 + Notion (开盘前瞻)"]

    T2["16:15 Mon-Fri 独立棒<br/>close（收盘复盘）"] --> F2["run.py a-share fetch close<br/>a_share_report.py --mode fetch --session close"]
    F2 --> C2["并发采集全盘数据<br/>10 大宽基/风格 + 255 日量化 + 宽度/涨跌停<br/>+ 成交额环比/ETF 折溢价/期指基差 + 16 主线 + Exa 核查"]
    C2 --> D2["AI Agent 按 prompt_close.md 写稿<br/>-> logs/report_cn_close.txt"]
    D2 --> P2["run.py a-share send close<br/>飞书 + Notion (收盘复盘) + 写 market_memory.json"]
```

---

## 数据源与防幻觉护栏

| 维度 | 数据来源与计算 | 核心护栏与说明 |
| :--- | :--- | :--- |
| **宽基指数与风格** | 腾讯行情接口 | 上证、深成指、创业板、科创 50、北证 50、沪深 300、中证 1000、中证红利、上证 50 等，自动计算大小盘差与成长红利差 |
| **255 日量化诊断** | `shared/quant_utils.py` (`fqkline`) | 统一计算 `MA20` / `MA50` / `MA200`、`HV20`（`1σ`/`0.5σ` 波动缓冲）、`Z_vol`、实体半柱位、`CLV`、`RVOL`、Wilder `RSI(14)` 与布林 `%B(20,2)` |
| **全市场宽度与资金** | 交易所宽度 + 东财 25 日成交 + ETF/期指 | 真实涨跌家数、自然涨停/跌停/封板率、沪深成交额真实环比与 20 日均额比、宽基 ETF 成交额及 `\|ETF - 指数\| ≥ 0.8%` 折溢价套利告警、`30Y` 国债 ETF 与 `IF/IC/IM` 基差 |
| **16 大机构主线与轮动** | 自建 16 主线样本池 + 东财补充 | 严格标明「样本龙头成交 X 亿」，不与全行业总成交混淆；16 主线统一三行结构（标题 + 领涨/领跌 Top 3 + 催化分层），领跌严禁混入收涨股 |
| **隔夜电报与跨资产** | 国内财经电报 + 富时 A50 / 离岸人民币 / 金油 | 15:00 至 09:24 政策过滤置顶；若隔夜美股休市则触发防二次计价提示，严禁复用旧美股收盘定性当晚波动 |
| **可选 Exa 核查** | `shared/bot_utils.py` | 仅对未覆盖的异动股发起 1 次 Exa Agent 批量核查（`confirmed` / `absent` / `cannot_verify`），强制区分「盘中驱动」与「盘后增量」 |
| **时效与记忆闸门** | `a_share_report.py` | 开盘前瞻过 `09:24`（进入集合竞价）自动 `SKIP_EXPIRED`；收盘复盘沉淀 5 日 `logs/market_memory.json` 与 `logs/archive/YYYY-MM-DD_close.txt` 供次日盘前联动 |

---

## 输出效果预览

### `09:05` 开盘前瞻（`premarket`）

| Notion 归档（首屏预览） | 飞书卡片 2.0（首屏预览） |
| :---: | :---: |
| <img src="../docs/assets/screenshots/a-share-premarket-notion-preview.webp" alt="A 股开盘前瞻 Notion 归档预览" width="100%"> | <img src="../docs/assets/screenshots/a-share-premarket-feishu-preview.webp" alt="A 股开盘前瞻飞书卡片预览" width="100%"> |

<details>
<summary>查看完整长图（Notion 归档 &amp; 飞书卡片 2.0）</summary>

| Notion 完整长图 | 飞书完整长图 |
| :---: | :---: |
| <img src="../docs/assets/screenshots/a-share-premarket-notion-full.webp" alt="A 股开盘前瞻 Notion 完整长图" width="100%"> | <img src="../docs/assets/screenshots/a-share-premarket-feishu-full.webp" alt="A 股开盘前瞻飞书完整长图" width="100%"> |

</details>

### `16:15` 收盘复盘（`close`）

| Notion 归档（首屏预览） | 飞书卡片 2.0（首屏预览） |
| :---: | :---: |
| <img src="../docs/assets/screenshots/a-share-close-notion-preview.webp" alt="A 股收盘复盘 Notion 归档预览" width="100%"> | <img src="../docs/assets/screenshots/a-share-close-feishu-preview.webp" alt="A 股收盘复盘飞书卡片预览" width="100%"> |

<details>
<summary>查看完整长图（Notion 归档 &amp; 飞书卡片 2.0）</summary>

| Notion 完整长图 | 飞书完整长图 |
| :---: | :---: |
| <img src="../docs/assets/screenshots/a-share-close-notion-full.webp" alt="A 股收盘复盘 Notion 完整长图" width="100%"> | <img src="../docs/assets/screenshots/a-share-close-feishu-full.webp" alt="A 股收盘复盘飞书完整长图" width="100%"> |

</details>

---

## 交互式 Notion 行情看板

配套红涨绿跌配色的零依赖静态看板位于 [`docs/cn-dashboard.html`](../docs/cn-dashboard.html)（开启 GitHub Pages `main / docs` 即可托管访问）。配置 `A_SHARE_NOTION_EMBED_URL` 后，每次同步 Notion 时会自动在页面 H1 标题下方内嵌默认折叠的实时交互行情看板 Toggle。

---

## 命令行用法

```bash
# 早间 09:05 流水线模式（并发预抓 + 美股发送后 <50ms 本地组装 A 股盘前）
python3 run.py prefetch morning-catchup
python3 run.py render a-share premarket
python3 run.py a-share send premarket

# 单场次抓取与推送（开盘前瞻 premarket / 收盘复盘 close）
python3 run.py a-share fetch premarket
python3 run.py a-share send premarket

python3 run.py a-share fetch close
python3 run.py a-share send close

# 健康检查（工作日 17:15 自动巡检）
python3 run.py health a-share --session close

# 终端快捷查看（自动按时段选场次，或用 -pre / -close；加 --full 展开风控）
dbot cn [-pre|-close]
```

---

## 关键文件与环境变量

- `a_share_report.py` — 双场次数据采集器、255 日量化计算、16 主线汇总、T+1 时效闸门与双端投递引擎
- `prompt_premarket.md` — `09:05` 开盘前瞻写稿规范（1,800–2,300 字增量策略与 `09:15–10:00` 执行纪律）
- `prompt_close.md` — `16:15` 收盘复盘写稿规范（2,300–2,800 字量化复盘与 6 大主线统一三行格式）
- **必填环境变量**：`FEISHU_WEBHOOK_CN`（专用 A 股群 Webhook，不会回退至 `FEISHU_WEBHOOK`）
- **可选环境变量**：`FEISHU_SECRET_CN`、`A_SHARE_NOTION_EMBED_URL`、`ENABLE_EXA_ENRICH`（`0`/`1`）、`EXA_API_KEY`、`EXA_AGENT_EFFORT`（`medium`）、`NOTION_ARCHIVE_API_KEY`、`NOTION_ARCHIVE_DATABASE_ID`、`HTTPS_PROXY`。
