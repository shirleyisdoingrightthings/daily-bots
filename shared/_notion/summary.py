"""Notion archive 30-second summary extraction, market signal parsing, and title builder."""

from __future__ import annotations

import re

from _notion.rich_text import (
    _circled,
    _earliest_mmdd,
    _join_clauses,
    _merge_same_day_events,
    _sort_dated_events,
    _spans_new_year,
    _strip_tags_plain,
    add_cjk_spacing,
)


def _classify_signal_line(s: str) -> str | None:
    if not s:
        return None
    emoji_hits = [
        (s.find(em), label)
        for em, label in (("🟢", "🟢 偏多"), ("🟡", "🟡 震荡分化"), ("🔴", "🔴 防守承压"))
        if em in s
    ]
    if emoji_hits:
        return min(emoji_hits, key=lambda x: x[0])[1]

    head = re.split(r"\s*[—–]\s*", s, maxsplit=1)[0]
    if "偏多" in head or "积极进攻" in head or "高开进攻" in head or "进攻" in head:
        return "🟢 偏多"
    if "震荡" in head or "分化" in head or "观望" in head:
        return "🟡 震荡分化"
    if "防守承压" in head or "防御承压" in head or "偏空" in head or "承压防守" in head or "防守" in head or "谨慎" in head:
        return "🔴 防守承压"
    return None


def extract_market_signal(text: str, source: str = "") -> str | None:
    """仅对金融信源提取市场信号灯状态（🟢 偏多 / 🟡 震荡分化 / 🔴 防守承压）"""
    if "美股" not in source and "A股" not in source:
        return None

    in_target = False
    for raw_line in text.splitlines():
        plain = re.sub(r"^#{1,3}\s*", "", _strip_tags_plain(raw_line)).lstrip("·•-* ").strip()
        if not plain:
            continue
        if plain.startswith(("🎯", "🚦")):
            in_target = True
            continue
        if plain.startswith(("💡", "👀", "🚨")):
            continue
        if re.match(r"^(?:(?:🟢|🟡|🔴|🚦)\s*)?(?:早盘)?信号灯(?:状态|与\s*Regime)?[:：\s]", plain, re.I):
            sig = _classify_signal_line(plain)
            if sig:
                return sig
        elif in_target and plain.startswith(("🟢", "🟡", "🔴")):
            sig = _classify_signal_line(plain)
            if sig:
                return sig
    return None


def _extract_us_market_brief(market_text: str) -> str:
    """从美股收盘消息①提取前置信号灯、核心跨资产指数、BTC/恐贪情绪、AI 五层强弱与近期事件摘要"""
    plain_lines = [
        re.sub(r"^#{1,3}\s*", "", _strip_tags_plain(l)).strip()
        for l in market_text.splitlines()
        if l.strip()
    ]
    std_sig = extract_market_signal(market_text, source="美股与加密")
    signal_str = ""
    indices_str = ""
    crypto_line = ""
    crypto_str = ""
    fear_str = ""
    ai_wl_line = ""
    events_line = ""
    for line in plain_lines:
        clean = re.sub(r"^(?:[\U0001F1E6-\U0001F1FF]{2}|[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\s])+", "", line).strip()
        if not indices_str and re.match(r"^核心指数[:：\s]", clean):
            indices_str = clean
        if not crypto_line and line.startswith("🪙"):
            crypto_line = clean
            m_btc = re.search(r"(BTC\s+[^|｜\n]+)", clean)
            crypto_str = m_btc.group(1).strip() if m_btc else clean
        if not fear_str and "恐贪指数" in clean:
            m_fg = re.search(r"(恐贪指数\s*[^|｜\n]+)", clean)
            if m_fg:
                fear_str = m_fg.group(1).strip()
        if not ai_wl_line and line.startswith("🍰") and ("：" in clean or ":" in clean):
            ai_wl_line = re.sub(r"^[^：:]+[：:]\s*", "", clean).strip()
        if not events_line and line.startswith("📅") and ("：" in clean or ":" in clean):
            events_line = re.sub(r"^[^：:]+[：:]\s*", "", clean).strip()
        if not signal_str and not line.lstrip("·•-* ").strip().startswith(("💡", "👀", "🚨")):
            cand = line.lstrip("·•-* ").strip()
            if re.match(r"^(?:(?:🟢|🟡|🔴|🚦)\s*)?信号灯", cand):
                sig = re.split(r"\s*[—–]\s*", cand, maxsplit=1)[0].strip()
                sig = re.sub(r"^(?:🚦\s*)?信号灯(?:状态)?[:：]\s*", "", sig).strip()
                signal_str = re.sub(r"^([🟢🟡🔴])(\S)", r"\1 \2", sig)

    sig_final = std_sig or signal_str
    is_upgraded = any(
        k in market_text
        for k in ("伦敦金", "黄金", "布伦特原油", "Financial Events", "AI 自选股", "AI 五层自选股", "加密货币")
    )

    if is_upgraded:
        core_items: list[str] = []
        idx_body = re.sub(r"^核心指数[:：\s]*", "", indices_str)

        def _pick_pct(label_re: str, alias: str) -> str:
            m = re.search(rf"{label_re}(?:\s*[\(（][^()（）]{{1,16}}[\)）])?\s+[\d,.$%]+\s*\(([^)]+)\)", idx_body)
            if not m:
                return ""
            pct_only = m.group(1).split("·", 1)[0].strip()
            return f"{alias} {pct_only}" if pct_only else ""

        def _pick_val(label_re: str, alias: str) -> str:
            m = re.search(rf"{label_re}\s+([\d,.]+%?)", idx_body)
            return f"{alias} {m.group(1)}" if m else ""

        gold_item = _pick_pct(r"伦敦金", "伦敦金") or _pick_pct(r"黄金", "伦敦金")
        for item in (
            _pick_pct(r"标普\s*500", "标普"),
            _pick_pct(r"纳斯达克", "纳指"),
            _pick_val(r"10\s*年期美债", "10Y 美债"),
            _pick_val(r"VIX", "VIX"),
            gold_item,
            _pick_pct(r"布伦特原油", "布油"),
        ):
            if item:
                core_items.append(item)

        btc_short = ""
        m_btc = re.search(r"BTC\s+(\$?[\d,]+(?:\.\d+)?)\s*\(([^)]+)\)", crypto_line or idx_body)
        if m_btc:
            price_num = m_btc.group(1).split(".")[0]
            btc_short = f"BTC {price_num} ({m_btc.group(2)})"
        elif crypto_str:
            btc_short = crypto_str
        m_fg_num = re.search(r"恐贪指数\s*(\d+)", fear_str)
        if btc_short and m_fg_num:
            core_items.append(f"{btc_short} 恐贪 {m_fg_num.group(1)}")
        elif btc_short:
            core_items.append(btc_short)

        ai_short = ""
        if ai_wl_line:
            layer_hits = re.findall(r"[⚡🔌🏗️🧠🚀\uFE0F]+\s*([^\s·|：:]+)\s*([+-]?\d+(?:\.\d+)?%)", ai_wl_line)
            parsed_layers = []
            for lname, lpct in layer_hits:
                try:
                    parsed_layers.append((lname, lpct, float(lpct.rstrip("%"))))
                except ValueError:
                    pass
            if len(parsed_layers) >= 2:
                parsed_layers.sort(key=lambda x: x[2], reverse=True)
                top_l, bot_l = parsed_layers[0], parsed_layers[-1]
                top_verb = "领涨" if top_l[2] > 0 else "抗跌"
                bot_verb = "承压" if bot_l[2] < 0 else "相对滞涨"
                ai_short = f"{top_l[0]}{top_verb} ({top_l[1]})、{bot_l[0]}{bot_verb} ({bot_l[1]})"
            else:
                ai_short = ai_wl_line[:80]

        ev_short = ""
        if events_line:
            _DATA_RELEASE_RE = re.compile(
                r"(?:CPI|PCE|PPI|GDP|PMI|非农|失业率|零售销售|消费者信心)",
                re.I,
            )
            _HAS_ACTION_RE = re.compile(
                r"(?:公布|发布|数据|讲话|演讲|会议|决议|拍卖|休市|提前收盘|Speaks|Auction|Decision)",
                re.I,
            )
            _ITEM_DT_RE = re.compile(
                r"^(?P<dt>(?:\d{1,2}-\d{1,2})|(?:\d{1,2}\s*月\s*\d{1,2}\s*日))\s*(?P<sess>盘前|盘后)?\s*(?P<body>.+)$"
            )

            def _clarify_macro_item(txt: str) -> str:
                s = re.sub(
                    r"\bFOMC\s+Member\s+([A-Za-z.\- ]+?)\s+Speaks\b",
                    lambda m: f"FOMC 票委 {m.group(1).strip()} 讲话",
                    txt,
                    flags=re.I,
                )
                s = re.sub(
                    r"\bFed\s+Chair\s+([A-Za-z.\- ]+?)\s+Speaks\b",
                    lambda m: f"美联储主席 {m.group(1).strip()} 讲话",
                    s,
                    flags=re.I,
                )
                if _DATA_RELEASE_RE.search(s) and not _HAS_ACTION_RE.search(s):
                    s = f"{s} 公布"
                return s

            def _expand_dated_items(
                raw_seg: str,
                strip_pat: str,
                *,
                split_slash: bool = False,
                clarify_macro: bool = False,
            ) -> list[str]:
                out_items: list[str] = []
                last_dt = ""
                last_sess = ""
                for tok in re.split(r"\s*[|｜·、;；]\s*", raw_seg):
                    t_clean = re.sub(strip_pat, "", tok).strip()
                    if not t_clean:
                        continue
                    sub_tokens = [x.strip() for x in t_clean.split("/") if x.strip()] if split_slash else [t_clean]
                    for sub in sub_tokens:
                        m_dt = _ITEM_DT_RE.match(sub)
                        if m_dt:
                            last_dt = m_dt.group("dt").strip()
                            last_sess = (m_dt.group("sess") or "").strip()
                            body = m_dt.group("body").strip()
                            if clarify_macro:
                                body = _clarify_macro_item(body)
                            dt_sep = "" if (last_dt.endswith("日") and last_sess) else " "
                            sess_part = f"{last_sess} " if last_sess else ""
                            out_items.append(f"{last_dt}{dt_sep}{sess_part}{body}".strip())
                        else:
                            m_sess = re.match(r"^(盘前|盘后)\s+(.+)$", sub) if split_slash else None
                            if m_sess:
                                last_sess = m_sess.group(1)
                                body = m_sess.group(2).strip()
                            else:
                                body = sub
                            if clarify_macro:
                                body = _clarify_macro_item(body)
                            if last_dt:
                                dt_sep = "" if (last_dt.endswith("日") and last_sess) else " "
                                sess_part = f"{last_sess} " if last_sess else ""
                                out_items.append(f"{last_dt}{dt_sep}{sess_part}{body}".strip())
                            else:
                                out_items.append(body)
                return _sort_dated_events(out_items)

            _ev_next = r"(?=\s*\|\s*(?:当日宏观实际|宏观日程|财报预告)[:：]|$)"
            earn_m = re.search(rf"财报预告[:：]\s*(.+?){_ev_next}", events_line)
            macro_m = re.search(rf"宏观日程[:：]\s*(.+?){_ev_next}", events_line)

            macro_items: list[str] = []
            if macro_m:
                m_raw = macro_m.group(1).strip()
                if m_raw and "暂无" not in m_raw and "无重磅" not in m_raw:
                    macro_items = _expand_dated_items(
                        m_raw,
                        r"\s*[\(（][^()（）]{1,28}[\)）]",
                        clarify_macro=True,
                    )[:3]

            earn_items: list[str] = []
            if earn_m:
                e_raw = earn_m.group(1).strip()
                if e_raw and "暂无" not in e_raw:
                    e_all = _expand_dated_items(
                        e_raw,
                        r"\s*[\(（]\$[\d.,]+[BMT][\)）]",
                        split_slash=True,
                    )
                    if e_all:
                        star_e = [x for x in e_all if "★" in x]
                        non_star_e = [x for x in e_all if "★" not in x]
                        earn_items = _sort_dated_events((star_e + non_star_e)[:3])

            spans_new_year = _spans_new_year(events_line)

            def _render_ev_groups(m_list: list[str], e_list: list[str]) -> str:
                dated_parts: list[tuple[tuple[int, int], int, str]] = []
                if m_list:
                    dated_parts.append((
                        _earliest_mmdd(m_list[0], spans_new_year=spans_new_year),
                        0,
                        "宏观/央行：" + _merge_same_day_events(m_list),
                    ))
                if e_list:
                    dated_parts.append((
                        _earliest_mmdd(e_list[0], spans_new_year=spans_new_year),
                        1,
                        "财报发布：" + _merge_same_day_events(e_list),
                    ))
                dated_parts.sort(key=lambda x: (x[0], x[1]))
                return " ｜ ".join(txt for _, _, txt in dated_parts)

            ev_budget = 180
            m_cur, e_cur = list(macro_items), list(earn_items)
            ev_short = _render_ev_groups(m_cur, e_cur)
            while len(ev_short) > ev_budget and (len(m_cur) > 1 or len(e_cur) > 1):
                if len(e_cur) >= len(m_cur) and len(e_cur) > 1:
                    drop_idx = next((i for i in range(len(e_cur) - 1, -1, -1) if "★" not in e_cur[i]), len(e_cur) - 1)
                    e_cur.pop(drop_idx)
                elif len(m_cur) > 1:
                    m_cur.pop()
                else:
                    break
                ev_short = _render_ev_groups(m_cur, e_cur)

            if not ev_short and "暂无" not in events_line and "无重磅" not in events_line:
                fallback_items = [x.strip() for x in re.split(r"\s*[|｜·;；]\s*", events_line) if x.strip()]
                picked_fb: list[str] = []
                for it in fallback_items:
                    cand = "、".join([*picked_fb, it])
                    if picked_fb and len(cand) > ev_budget:
                        break
                    picked_fb.append(it)
                ev_short = "、".join(picked_fb)

        segs: list[str] = []
        if sig_final:
            segs.append(f"信号灯：{sig_final}")
        if core_items:
            segs.append("核心资产：" + " ｜ ".join(core_items))
        if ai_short:
            segs.append(f"AI 自选股：{ai_short}")
        if ev_short:
            segs.append(f"近期预告：{ev_short}")
        if segs:
            return "\n".join(f"{_circled(idx)} {s}" for idx, s in enumerate(segs))

    parts = [p for p in (indices_str,) if p]
    if crypto_str and fear_str and "恐贪" not in crypto_str:
        parts.append(f"{crypto_str} ({fear_str})")
    elif crypto_str:
        parts.append(crypto_str)
    elif fear_str:
        parts.append(fear_str)
    if not parts and not sig_final:
        return ""
    body_str = "｜".join(p.rstrip("；;。") for p in parts)
    if sig_final and body_str:
        return f"信号灯：{sig_final}｜【美股盘面】{body_str}"
    if sig_final:
        return f"信号灯：{sig_final}"
    return f"【美股盘面】{body_str}"


def _extract_summary_bullets(section_text: str) -> list[str]:
    """抽取 30秒速览 区块中的要点列表"""
    m = re.search(
        r"(?:⚡\s*30秒速览|30秒速览)[\s\S]*?(?=\n\s*(?:<(?:b|strong)\b[^>]*>\s*)*(?:[#🚀🔥❄️⚡🔭🎯🚦📰📎📈🗽🤖🐦🛠️⭐]|<a\s+[^>]*href=|\*\*(?!\s)|---|\d+\.\s*(?:</(?:b|strong)>\s*)?(?:<a\s+[^>]*href=|<(?:b|strong)\b|\*\*))|\Z)",
        section_text,
        re.IGNORECASE,
    )
    if not m:
        return []
    summary_block = m.group().strip()
    lines = [line.strip() for line in summary_block.splitlines() if line.strip()]
    return [
        _strip_tags_plain(l).lstrip("-*•> ").strip()
        for l in lines
        if not re.search(r"30秒速览", l)
    ]


def extract_summary(text: str, source: str = "", report_type: str = "") -> str:
    """从稿件中抽取 30 秒速览或完整结构化要点（金融市场报告首部直出信号灯，保证绝不半句截断）"""
    if "A股" in source or any(k in text for k in ("A股开盘前瞻", "A股收盘复盘")):
        head_lines = "\n".join(l.strip() for l in text.splitlines()[:4] if l.strip())
        is_pre = (report_type == "开盘前瞻") or (report_type != "收盘复盘" and bool(re.search(r"A\s*股开盘前瞻", head_lines)))
        plain_lines = [re.sub(r"^#{1,3}\s*", "", _strip_tags_plain(l)).strip() for l in text.splitlines()]
        plain_lines = [l for l in plain_lines if l]
        sig_cn = extract_market_signal(text, source=source)
        overseas_line, prev_or_idx_line, width_line, vol_line, ev_line = "", "", "", "", ""
        watch_bullets, core_points, gainers, losers = [], [], [], []
        mode_sec = ""
        for line in plain_lines:
            clean_l = re.sub(r"^(?:[\U0001F1E6-\U0001F1FF]{2}|[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\s])+", "", line).strip()
            if line.startswith("🌍") and re.search(r"[:：]", clean_l):
                overseas_line = re.split(r"[:：]", clean_l, maxsplit=1)[1].strip()
            elif line.startswith(("📊", "📈")) and re.search(r"[:：]", clean_l) and not prev_or_idx_line:
                prev_or_idx_line = re.split(r"[:：]", clean_l, maxsplit=1)[1].strip()
            elif line.startswith("🧭") and re.search(r"[:：]", clean_l):
                width_line = re.split(r"[:：]", clean_l, maxsplit=1)[1].strip()
            elif line.startswith("💰") and re.search(r"[:：]", clean_l):
                vol_line = re.split(r"[:：]", clean_l, maxsplit=1)[1].strip()
            elif line.startswith("📅") and re.search(r"[:：]", clean_l):
                ev_line = re.split(r"[:：]", clean_l, maxsplit=1)[1].strip()
            elif line.startswith("⚡"):
                mode_sec = "watch"
            elif line.startswith("🔭"):
                mode_sec = "narrative"
            elif line.startswith("🔥") and "❄️" in line:
                mode_sec = "combined_gl"
            elif line.startswith("🔥"):
                mode_sec = "gain"
            elif line.startswith("❄️"):
                mode_sec = "loss"
            elif line.startswith(("🎯", "🚦")):
                mode_sec = ""
            elif mode_sec == "narrative" and re.match(r"^\d+\.\s+", line) and len(core_points) < 2:
                sent = re.split(r"[。；;]", re.sub(r"^\d+\.\s+", "", line).strip(), maxsplit=1)[0].strip()
                if sent:
                    core_points.append(sent)
            elif mode_sec == "watch" and re.match(r"^[·•-]\s*", line) and len(watch_bullets) < 3:
                sent = re.split(r"[。；;]", re.sub(r"^[·•-]\s*", "", line).strip(), maxsplit=1)[0].strip()
                if sent:
                    watch_bullets.append(sent)
            elif mode_sec == "combined_gl" and re.match(r"^(\d+)\.\s+", line):
                num_i = int(re.match(r"^(\d+)\.", line).group(1))
                sec_head = re.sub(r"^\d+\.\s+", "", line).split("：", 1)[0].split("—", 1)[0].strip()
                sec_head = re.sub(r"\s*·\s*[^()（）]*成交[^()（）]*亿", "", sec_head).strip()
                if num_i <= 3 and len(gainers) < 3:
                    gainers.append(sec_head)
                elif num_i >= 4 and len(losers) < 3:
                    losers.append(sec_head)
            elif mode_sec == "gain" and re.match(r"^\d+\.\s+", line) and len(gainers) < 3:
                sh = re.sub(r"^\d+\.\s+", "", line).split("：", 1)[0].split("—", 1)[0].strip()
                gainers.append(re.sub(r"\s*·\s*[^()（）]*成交[^()（）]*亿", "", sh).strip())
            elif mode_sec == "loss" and re.match(r"^\d+\.\s+", line) and len(losers) < 3:
                sh = re.sub(r"^\d+\.\s+", "", line).split("：", 1)[0].split("—", 1)[0].strip()
                losers.append(re.sub(r"\s*·\s*[^()（）]*成交[^()（）]*亿", "", sh).strip())

        def _budget_join(raw_pipe: str, budget: int = 165) -> str:
            items = [p.strip() for p in raw_pipe.split("|") if p.strip()]
            picked: list[str] = []
            cur_len = 0
            for it in items:
                add_len = len(it) + (3 if picked else 0)
                if picked and cur_len + add_len > budget:
                    break
                picked.append(it)
                cur_len += add_len
            return " ｜ ".join(picked)

        segs: list[str] = []
        if sig_cn:
            segs.append(f"{'早盘信号灯' if is_pre else '信号灯'}：{sig_cn}")
        if is_pre:
            if overseas_line:
                segs.append("海外映射：" + _budget_join(overseas_line, 165))
            if prev_or_idx_line:
                segs.append("前日收盘：" + _budget_join(prev_or_idx_line, 165))
            if core_points or watch_bullets:
                pts = core_points if core_points else watch_bullets
                segs.append("盘前核心：" + _budget_join(" | ".join(pts[:2]), 180))
            if ev_line and not (ev_line.startswith("今日暂无") and "|" not in ev_line and "｜" not in ev_line):
                segs.append("盘前事件：" + _budget_join(ev_line, 120))
        else:
            if prev_or_idx_line:
                segs.append("核心指数：" + _budget_join(prev_or_idx_line, 165))
            if vol_line or width_line:
                vol_first = vol_line.split("—", 1)[0].split("|", 1)[0].strip() if vol_line else ""
                vol_first = re.sub(r"\s*·\s*含北交所[^()（）]*", "", vol_first).strip()
                w_items = [p.strip() for p in width_line.split("—", 1)[0].split("|") if p.strip()] if width_line else []
                width_compact = " · ".join(w_items[:2]) if w_items else ""
                wv_parts = [x for x in (vol_first, width_compact) if x]
                if wv_parts:
                    segs.append("量能与宽度：" + " ｜ ".join(wv_parts))
            if gainers or losers:
                gl = []
                if gainers:
                    gl.append("领涨 " + "、".join(gainers))
                if losers:
                    gl.append("领跌 " + "、".join(losers))
                segs.append("板块轮动：" + " ｜ ".join(gl))
            if ev_line and not (ev_line.startswith("暂无") and "|" not in ev_line):
                segs.append("近期日程：" + _budget_join(ev_line, 110))
        if segs:
            return add_cjk_spacing("\n".join(f"{_circled(i)} {s}" for i, s in enumerate(segs)))

    if "美股" in source or "美股收盘" in text:
        if re.search(r"(?:#{1,3}\s*|<b>|\*\*)*📋\s*美股要闻", text):
            secs = re.split(r"(?=\n\s*(?:#{1,3}\s*)?(?:<b>|\*\*)?📋\s*美股要闻)", text, maxsplit=1)
            market_part = re.sub(r"\n\s*---+\s*$", "", secs[0]).strip()
            market_brief = _extract_us_market_brief(market_part) if (len(secs) > 1 or "美股收盘" in market_part) else ""
            news_sec = secs[1] if len(secs) > 1 else text
        else:
            secs = re.split(r"\n\s*---+\s*\n", text, maxsplit=1)
            market_brief = _extract_us_market_brief(secs[0]) if ("美股收盘" in secs[0] or len(secs) > 1) else ""
            news_sec = secs[1] if len(secs) > 1 else text
        content_lines = _extract_summary_bullets(news_sec)
        if market_brief and market_brief.startswith("① ") and content_lines:
            existing_cnt = len(market_brief.splitlines())
            news_items = []
            budget = min(380, max(240, 1750 - len(market_brief)))
            used = 0
            for item in content_lines[:3]:
                c = item.strip().rstrip("。；;")
                if not c:
                    continue
                sep_len = 3 if news_items else 0
                if news_items and used + sep_len + len(c) > budget:
                    break
                news_items.append(c)
                used += sep_len + len(c)
            if news_items:
                news_num = _circled(existing_cnt)
                return add_cjk_spacing(f"{market_brief}\n{news_num} 核心要闻：" + " ｜ ".join(news_items))
            return add_cjk_spacing(market_brief)
        if market_brief and market_brief.startswith("① "):
            return add_cjk_spacing(market_brief)
        clauses = ([market_brief] if market_brief else []) + content_lines
        if clauses:
            joined = _join_clauses(clauses, max_chars=1600)
            if joined:
                return add_cjk_spacing(joined)

    content_lines = _extract_summary_bullets(text)
    if content_lines:
        bullet_lines = []
        used = 0
        for item in content_lines:
            c = item.strip().rstrip("；;")
            if not c:
                continue
            b_line = f"{_circled(len(bullet_lines))} {c}"
            if bullet_lines and used + len(b_line) + 1 > 1500:
                break
            bullet_lines.append(b_line)
            used += len(b_line) + 1
        if bullet_lines:
            return add_cjk_spacing("\n".join(bullet_lines))

    if "X 热点" in source or "AI Builder" in source or re.search(r"^(?:#+\s*)?(?:<b>)?(?:🔥\s*X\s*热点\s*&\s*AI\s*Builder|🛠\uFE0F?\s*AI\s*Builder)", text.strip()):
        plain_lines = [re.sub(r"^#{1,3}\s*", "", _strip_tags_plain(l)).strip() for l in text.splitlines()]
        plain_lines = [l for l in plain_lines if l]
        topics: list[str] = []
        for line in plain_lines:
            if re.match(r"^(?:🔥\s*X\s*热点\s*&\s*AI\s*Builder|🛠\uFE0F?\s*AI\s*Builder)", line):
                continue
            if re.match(r"^\d+\.\s+", line) and len(line) <= 100:
                topics.append(line)
        out_lines = []
        for t in topics[:7]:
            clean_t = re.sub(r"^\d+\.\s+", "", t).strip()
            if clean_t:
                out_lines.append(f"{_circled(len(out_lines))} {clean_t}")
        if out_lines:
            res = "\n".join(out_lines)
            if len(res) > 1500:
                cut = res[:1500]
                sep_idx = max(cut.rfind("\n"), cut.rfind("。"))
                res = cut[:sep_idx].rstrip() if sep_idx >= 300 else cut
            return add_cjk_spacing(res)

    clean = _strip_tags_plain(text).replace("\n", " ")
    clean = re.sub(r"\s+", " ", clean).strip()
    if len(clean) <= 600:
        return clean
    cut = clean[:600]
    for sep in ("。", "！", "？", "；", ". "):
        idx = cut.rfind(sep)
        if idx >= 180:
            return cut[: idx + 1].strip()
    return cut


def build_clean_title(source: str, date_str: str, report_type: str = "日报") -> str:
    """构建去冗余括号的清晰 Notion 页面标题"""
    if "GitHub & HN" in source:
        return f"{date_str} GitHub & HN 本周趋势榜" if report_type == "周盘点" else f"{date_str} GitHub & HN 早报"
    if "美股" in source:
        return f"{date_str} 美股收盘 & 加密行情"
    if "A股" in source:
        suffix = report_type if report_type in ("开盘前瞻", "收盘复盘") else "决策复盘"
        return f"{date_str} A股{suffix}"
    if "AI 产业日报" in source:
        return f"{date_str} AI 产业日报"
    if "AI Builder" in source or "X 热点" in source:
        return f"{date_str} X 热点 & AI Builder"
    return f"{date_str} {source} {report_type}".strip()
