"""Exa Agent structured catalyst verification and formatting helpers."""

from __future__ import annotations

import re
import sys
import time

import requests

from _bot_core import bu_attr
from _bot_core.exa import (
    EXA_API_BASE,
    _EXA_WS_RE,
    _exa_headers,
    _exa_request,
    _normalize_exa_effort,
    get_exa_api_key,
)


def _build_catalyst_output_schema(max_items: int) -> dict:
    """构建带三态 verdict 与可空字段的防幻觉 JSON Schema（遵循 Exa Agent 官方验证规范）。"""
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["items"],
        "properties": {
            "items": {
                "type": "array",
                "maxItems": max(1, int(max_items)),
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["symbol", "name", "verdict"],
                    "properties": {
                        "symbol": {"type": "string"},
                        "name": {"type": "string"},
                        "verdict": {
                            "type": "string",
                            "enum": ["confirmed", "absent", "cannot_verify"],
                        },
                        "catalyst_type": {
                            "type": ["string", "null"],
                            "enum": [
                                "earnings",
                                "guidance",
                                "rating",
                                "m_and_a",
                                "regulation",
                                "product_or_deal",
                                "filing_or_offering",
                                "macro_or_sector",
                                "other",
                                None,
                            ],
                        },
                        "catalyst_summary": {
                            "type": ["string", "null"],
                            "maxLength": 280,
                        },
                        "source_title": {"type": ["string", "null"]},
                        "source_url": {"type": ["string", "null"]},
                    },
                },
            }
        },
    }


def exa_agent_verify_catalysts(
    entities: list[dict],
    *,
    market_label: str,
    session_date: str,
    effort: str | None = None,
    max_entities: int = 6,
    timeout_sec: int = 180,
    poll_interval: float = 3.0,
    session: requests.Session | None = None,
) -> list[dict]:
    """调用 Exa Agent 批量核查无新闻覆盖的异动股真实催化，仅返回 verdict == 'confirmed' 的条目。

    entities 每项建议含: {"symbol": "...", "name": "...", "pct_change": "...", "sector": "..."}。
    超时或接口错误时静默降级返回 []，绝不阻断 fetch 主流程。
    """
    time_mod = bu_attr("time", time)
    api_key = bu_attr("get_exa_api_key", get_exa_api_key)()
    batch = [e for e in (entities or []) if isinstance(e, dict) and (e.get("symbol") or e.get("name"))][:max_entities]
    if not api_key or not batch:
        return []

    eff = bu_attr("_normalize_exa_effort", _normalize_exa_effort)(effort)
    headers = _exa_headers(api_key)

    entity_desc = ", ".join(
        f"{e.get('name', '')}({e.get('symbol', '')} {e.get('pct_change', '')})"
        for e in batch
    )
    is_a_share_market = ("A股" in market_label or "中国" in market_label)
    if is_a_share_market:
        query = (
            f"Verify whether there is a concrete, verifiable company-specific announcement or authoritative news catalyst "
            f"explaining the China A-share stock price movement for each listed company in input.data around trading date "
            f"{session_date} ({market_label}, within +/- 36 hours). Companies to check: {entity_desc}. "
            f"Prioritize ONLY official exchange filings (cninfo.com.cn / sse.com.cn / szse.cn), official investor Q&A platforms "
            f"(irm.cninfo.com.cn / sns.sseinfo.com), and tier-1 licensed Chinese financial media "
            f"(cls.cn, stcn.com, cs.com.cn, cnstock.com, yicai.com, caixin.com, eastmoney.com official notices). "
            f"STRICTLY IGNORE unofficial third-party scraper/Q&A mirror sites (e.g. igu888.com, stockask, guba, xueqiu user posts, baijiahao, sohu) "
            f"and generic broad-market sector moves."
        )
        system_prompt = (
            "You are a strict China A-share financial fact-verification agent. Evaluate ONLY the companies in input.data "
            f"for authoritative filings or tier-1 media reports published around {session_date} (within 36 hours). "
            "Use verdict='confirmed' ONLY when an official exchange filing (CNINFO/SSE/SZSE), official irm/sseinfo disclosure, "
            "or tier-1 Chinese financial outlet (CLS, STCN, CS, CNStock, Yicai, Caixin) directly explains the SPECIFIC company's move, "
            "and write catalyst_summary in concise Simplified Chinese (<= 110 Chinese characters) with concrete numbers/dates/entities. "
            "NEVER cite third-party Q&A scraper sites (igu888, stockask), retail forums (guba, xueqiu), or unverified social posts — return verdict='absent' if only those exist. "
            "Use verdict='absent' for generic sector/index moves without company-specific news. "
            "Use verdict='cannot_verify' when sources are inaccessible or inconclusive. Leave optional fields null when verdict != 'confirmed'."
        )
    else:
        query = (
            f"Verify whether there is a concrete, verifiable company-specific news catalyst explaining the stock price movement "
            f"for each listed company in input.data around trading date {session_date} ({market_label}, within +/- 36 hours). "
            f"Companies to check: {entity_desc}. "
            f"Prioritize authoritative financial reports, earnings releases & earnings call transcripts, "
            f"SEC/exchange filings (8-K/6-K/10-Q), credit rating agency actions (S&P/Moody's/Fitch CreditWatch) or CDS spread spikes / bond debt concerns, "
            f"guidance revisions, analyst upgrades/downgrades, M&A/divestitures, share offerings/buybacks, regulatory/legal actions, "
            f"or major contracts/product launches. Ignore routine small 10b5-1 insider sales (<$5M for mega-caps) and generic broad-market sector selloffs."
        )
        system_prompt = (
            "You are a strict financial fact-verification agent. Evaluate ONLY the companies in input.data "
            f"for news published around {session_date} (within 36 hours). "
            "Use verdict='confirmed' ONLY when an authoritative financial news report, exchange filing (SEC/SSE/SZSE), "
            "credit rating/CDS alert, earnings release/transcript, or broker research report directly explains the SPECIFIC company's move, "
            "and write catalyst_summary in concise Simplified Chinese (<= 110 Chinese characters) including concrete "
            "numbers/dates/entities from the source. "
            "Use verdict='absent' when you found ONLY broad-market or generic sector moves (e.g., 'tech stocks fell on inflation/AI worries' with no company-specific news) "
            "or routine immaterial 10b5-1 executive sales. "
            "Use verdict='cannot_verify' when sources are inaccessible or inconclusive. "
            "NEVER fabricate numbers, rumors, or outdated news from prior weeks. Leave optional fields null when verdict != 'confirmed'."
        )

    payload = {
        "query": query,
        "systemPrompt": system_prompt,
        "effort": eff,
        "input": {"data": batch},
        "outputSchema": bu_attr("_build_catalyst_output_schema", _build_catalyst_output_schema)(len(batch)),
    }

    req_fn = bu_attr("_exa_request", _exa_request)
    create_resp = req_fn(
        "POST",
        f"{EXA_API_BASE}/agent/runs",
        headers=headers,
        json_body=payload,
        timeout=30,
        session=session,
        # Never replay post-send failures (may have created a billable run);
        # allow 1 retry only for proven pre-send connect/TLS-handshake failures.
        retries=0,
        connect_retries=1,
        allow_redirects=False,
        op_name="Exa Agent 创建任务",
    )
    if create_resp is None:
        return []
    try:
        run_obj = create_resp.json() or {}
    except Exception as exc:
        print(f"[WARN] Exa Agent 创建响应 JSON 解析失败: {exc}", file=sys.stderr)
        return []

    run_id = run_obj.get("id")
    status = run_obj.get("status")
    if not run_id:
        print(f"[WARN] Exa Agent 未返回 run id: {str(run_obj)[:200]}", file=sys.stderr)
        return []

    print(
        f"  🤖 Exa Agent 已启动 (id={run_id}, effort={eff}, 标的={len(batch)} 只)...",
        file=sys.stderr,
    )

    deadline = time_mod.monotonic() + max(20, int(timeout_sec))
    consecutive_poll_errs = 0
    while status not in ("completed", "failed", "cancelled"):
        if time_mod.monotonic() >= deadline:
            print(f"[WARN] Exa Agent 轮询超时 ({timeout_sec}s, id={run_id})，平滑降级跳过", file=sys.stderr)
            return []
        time_mod.sleep(poll_interval)
        poll_resp = req_fn(
            "GET",
            f"{EXA_API_BASE}/agent/runs/{run_id}",
            headers=headers,
            timeout=20,
            session=session,
            retries=1,
            op_name=f"Exa Agent 轮询({run_id[:8]})",
        )
        if poll_resp is None:
            consecutive_poll_errs += 1
            if consecutive_poll_errs >= 3:
                print(f"[WARN] Exa Agent 连续 3 次轮询失败 (id={run_id})，平滑降级跳过", file=sys.stderr)
                return []
            continue
        try:
            run_obj = poll_resp.json() or {}
            status = run_obj.get("status")
            consecutive_poll_errs = 0
        except Exception as exc:
            consecutive_poll_errs += 1
            print(f"[WARN] Exa Agent 轮询 JSON 解析异常 (id={run_id}): {exc}", file=sys.stderr)
            if consecutive_poll_errs >= 3:
                return []

    cost = run_obj.get("costDollars")
    cost_str = ""
    if isinstance(cost, dict) and cost.get("total") is not None:
        cost_str = f", cost=${cost['total']}"
    elif isinstance(cost, (int, float)):
        cost_str = f", cost=${cost:.4f}"

    if status != "completed":
        err = run_obj.get("error") or {}
        print(f"[WARN] Exa Agent 未完成 (status={status}{cost_str}): {err}", file=sys.stderr)
        return []

    output = run_obj.get("output") or {}
    structured = output.get("structured") or {}
    raw_items = structured.get("items") if isinstance(structured, dict) else []
    if not isinstance(raw_items, list):
        return []

    meta_by_sym = {
        str(e.get("symbol") or "").upper(): e for e in batch if e.get("symbol")
    }
    _UNTRUSTED_EXA_URL_RE = re.compile(
        r"(?:igu888\.com|stockask|guba\.eastmoney\.com|xueqiu\.com|baijiahao\.baidu\.com|"
        r"sohu\.com|163\.com/dy/|analystmarkets\.com|newser\.ai|newser\.com|"
        r"marketbeat\.com|fool\.com)",
        re.IGNORECASE,
    )
    confirmed: list[dict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        if item.get("verdict") != "confirmed":
            continue
        src_url = str(item.get("source_url") or "").strip()
        if src_url and _UNTRUSTED_EXA_URL_RE.search(src_url):
            continue
        summary = _EXA_WS_RE.sub(" ", str(item.get("catalyst_summary") or "").strip())
        if len(summary) < 8:
            continue
        ctype_raw = str(item.get("catalyst_type") or "other").strip()
        # 过滤假阳性：摘要自身承认无公司个别公告/纯属板块跟随的 macro_or_sector 条目直接丢弃
        if ctype_raw == "macro_or_sector" and re.search(
            r"未指向(?:当日)?公司个别公告|无公司(?:独立|个别)(?:消息|公告)|仅属(?:大盘|板块)(?:抛售|跟随|轮动)",
            summary,
        ):
            continue
        sym = str(item.get("symbol") or "").strip()
        orig = meta_by_sym.get(sym.upper(), {})
        confirmed.append({
            "symbol": sym or orig.get("symbol", ""),
            "name": str(item.get("name") or orig.get("name") or "").strip(),
            "pct_change": str(orig.get("pct_change") or "").strip(),
            "sector": str(orig.get("sector") or "").strip(),
            "catalyst_type": str(item.get("catalyst_type") or "other").strip(),
            "catalyst_summary": summary,
            "source_title": str(item.get("source_title") or "").strip(),
            "source_url": src_url,
        })

    print(
        f"  ✓ Exa Agent 核查完成 (id={run_id}{cost_str})：核查 {len(batch)} 只 → 确认真实催化 {len(confirmed)} 只",
        file=sys.stderr,
    )
    return confirmed


_CATALYST_TYPE_CN = {
    "earnings": "财报业绩",
    "guidance": "业绩指引",
    "rating": "评级/目标价",
    "m_and_a": "并购/剥离",
    "regulation": "监管/诉讼",
    "product_or_deal": "产品/订单",
    "filing_or_offering": "公告/增发回购",
    "macro_or_sector": "宏观/大宗催化",
    "other": "公司动态",
}


def format_exa_catalyst_block(
    items: list[dict],
    title: str = "【🔍 Exa Agent 异动个股定向催化核查（仅保留经交叉验证的真实催化）】",
) -> str:
    """将 Exa Agent 核实后的异动催化格式化为可注入 last_context.txt 的文本块。"""
    if not items:
        return ""
    lines = [
        title,
        "（写稿说明：以下条目由 Exa Agent 定向交叉核实并确认，可直接作为对应板块与焦点异动股的催化归因；未列于此的个股须以其他素材为依据，并按对应市场的写稿规范处理缺失消息。）",
    ]
    for it in items:
        sym = it.get("symbol", "")
        name = it.get("name", "")
        pct = it.get("pct_change", "")
        ctype = _CATALYST_TYPE_CN.get(it.get("catalyst_type", ""), "公司动态")
        summary = it.get("catalyst_summary", "")
        src_title = it.get("source_title", "")
        src_url = it.get("source_url", "")
        head = f"{name}({sym} {pct})" if pct else f"{name}({sym})"
        src_part = ""
        if src_title and src_url:
            src_part = f" [来源: {src_title} | {src_url}]"
        elif src_url:
            src_part = f" [来源: {src_url}]"
        elif src_title:
            src_part = f" [来源: {src_title}]"
        lines.append(f"· {head} [{ctype}]：{summary}{src_part}")
    return "\n".join(lines)
