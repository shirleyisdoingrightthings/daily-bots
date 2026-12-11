(function () {
  "use strict";

  const RANGES = [
    { id: "1D",  label: "1D",  tier: "1d" },
    { id: "5D",  label: "5D",  tier: "5d" },
    { id: "1M",  label: "1M",  tier: "day", days: 22 },
    { id: "6M",  label: "6M",  tier: "day", days: 130 },
    { id: "YTD", label: "YTD", tier: "day", ytd: true },
    { id: "1Y",  label: "1Y",  tier: "day", days: 255 },
    { id: "5Y",  label: "5Y",  tier: "week", bars: 262 },
    { id: "ALL", label: "ALL", tier: "month", bars: 260 }
  ];

  // Bound user-supplied watchlists before creating cards or starting quote requests.
  function parseWatchlist(raw, kind, candidatesFor) {
    if (!raw || raw.length > 4096) return [];
    const items = [];
    const seen = new Set();
    for (const entry of raw.split(",")) {
      const parts = entry.trim().split("|");
      if (parts.length > 2) continue;
      const symbol = parts.pop().trim();
      if (!symbol || symbol.length > 32) continue;
      const candidates = candidatesFor(symbol);
      if (!candidates.length || seen.has(candidates[0])) continue;
      const label = parts[0] && parts[0].trim() || symbol.split(":").pop().toUpperCase();
      if (label.length > 48 || /[\u0000-\u001f\u007f]/.test(label)) continue;
      seen.add(candidates[0]);
      items.push({ label, sym: symbol, kind, candidates });
      if (items.length === 24) break;
    }
    return items;
  }

  async function fetchJson(url) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 7000);
    try {
      const response = await fetch(url, { signal: controller.signal });
      return response.ok ? await response.json() : null;
    } finally {
      clearTimeout(timer);
    }
  }

  function localTimeLabel(date) {
    const pad = n => String(n).padStart(2, "0");
    return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function createDashboard(config) {
    const qs = new URLSearchParams(window.location.search);
    let currentTheme = (qs.get("theme") || "light").toLowerCase() === "dark" ? "dark" : "light";
    const colorScheme = config.colorScheme === "cn" ? "cn" : "us";
    let chartMode = "area";
    let activeRangeId = "1M";

    const tabs = Array.isArray(config.tabs) ? config.tabs : [];
    let activeTabId = qs.get("tab") || (tabs[0] && tabs[0].id) || "";
    if (!tabs.some(t => t.id === activeTabId) && tabs[0]) activeTabId = tabs[0].id;
    let activeItemKey = "";
    let selectSeq = 0;

    const cache = new Map();
    const inflight = new Map();
    const resolvedCode = new Map();
    const prevCloseMap = new Map();
    let jsonpSeq = 0;

    function loadJsonp(url, cbName) {
      return new Promise((resolve) => {
        let settled = false;
        const script = document.createElement("script");
        const finish = (val, timedOut) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          if (script.parentNode) script.parentNode.removeChild(script);
          if (timedOut) {
            // 防止超时后迟到响应在 window 上泄漏全局变量
            setTimeout(() => { try { delete window[cbName]; } catch (_) {} }, 15000);
          } else {
            try { delete window[cbName]; } catch (_) {}
          }
          resolve(val);
        };
        const timer = setTimeout(() => finish(null, true), 7000);
        script.onload = () => finish(window[cbName] || null, false);
        script.onerror = () => finish(null, false);
        script.src = url;
        document.head.appendChild(script);
      });
    }

    async function fetchTencentKline(code, period, count, kind) {
      const endpoints = kind === "us" ? ["usfqkline/get", "fqkline/get"] : ["fqkline/get"];
      for (const ep of endpoints) {
        const cbName = `__db_k_${++jsonpSeq}`;
        const url = `https://web.ifzq.gtimg.cn/appstock/app/${ep}?param=${encodeURIComponent(code)},${period},,,${count},qfq&_var=${cbName}`;
        const payload = await loadJsonp(url, cbName);
        try {
          const node = payload && payload.data && payload.data[code];
          const rows = (node && (node[`qfq${period}`] || node[period])) || [];
          if (rows.length) {
            const bars = rows.map(r => ({
              time: r[0],
              open: parseFloat(r[1]),
              close: parseFloat(r[2]),
              high: parseFloat(r[3]),
              low: parseFloat(r[4]),
              volume: parseFloat(r[5] || "0")
            })).filter(b => !Number.isNaN(b.close));
            if (bars.length) return bars;
          }
        } catch (_) {}
      }
      return null;
    }

    async function fetchTencentIntraday(code, maxDays, kind) {
      const cbName = `__db_m_${++jsonpSeq}`;
      const ep = kind === "us" ? "dayus/query" : "day/query";
      const tzSuffix = kind === "us" ? "ET" : "BJT";
      const url = `https://web.ifzq.gtimg.cn/appstock/app/${ep}?code=${encodeURIComponent(code)}&_var=${cbName}`;
      const payload = await loadJsonp(url, cbName);
      try {
        const node = payload && payload.data && payload.data[code];
        const dayBlocks = node && node.data;
        if (!Array.isArray(dayBlocks) || !dayBlocks.length) return null;
        // 提取昨收价（优先接口 prec 字段，其次用相邻前一日最后价）
        const precRaw = dayBlocks[0] && (dayBlocks[0].prec || (node.qt && node.qt[code] && node.qt[code][4]));
        const precNum = precRaw != null ? parseFloat(precRaw) : NaN;
        const picked = dayBlocks.slice(0, maxDays).reverse();
        const bars = [];
        const seenTs = new Set();
        for (const db of picked) {
          const ds = String(db.date || "");
          if (ds.length !== 8) continue;
          const y = +ds.slice(0, 4), m = +ds.slice(4, 6) - 1, d = +ds.slice(6, 8);
          const pts = db.data || [];
          const step = maxDays > 1 ? 5 : 1;
          for (let i = 0; i < pts.length; i++) {
            if (i % step !== 0 && i !== pts.length - 1) continue;
            const segs = String(pts[i]).split(" ");
            if (segs.length < 2) continue;
            const hhmm = segs[0];
            const price = parseFloat(segs[1]);
            if (Number.isNaN(price) || hhmm.length < 4) continue;
            const hh = +hhmm.slice(0, 2), mm = +hhmm.slice(2, 4);
            const ts = Math.floor(Date.UTC(y, m, d, hh, mm) / 1000);
            if (seenTs.has(ts)) continue;
            seenTs.add(ts);
            bars.push({
              time: ts,
              dayStr: `${ds.slice(0,4)}-${ds.slice(4,6)}-${ds.slice(6,8)}`,
              labelTime: `${ds.slice(4,6)}-${ds.slice(6,8)} ${hhmm.slice(0,2)}:${hhmm.slice(2,4)} ${tzSuffix}`,
              open: price, high: price, low: price, close: price,
              volume: 0,
              intraday: true,
              preClose: !Number.isNaN(precNum) && precNum > 0 ? precNum : null
            });
          }
        }
        return bars.length ? bars : null;
      } catch (_) {
        return null;
      }
    }

    async function fetchOkxBars(item, tier) {
      const barMap = {
        "1d":    { bar: "15m", limit: 96,  intraday: true },
        "5d":    { bar: "1H",  limit: 120, intraday: true },
        "day":   { bar: "1D",  limit: 300, intraday: false },
        "week":  { bar: "1W",  limit: 265, intraday: false },
        "month": { bar: "1M",  limit: 240, intraday: false }
      };
      const cfg = barMap[tier] || barMap.day;
      try {
        const j = await fetchJson(`https://www.okx.com/api/v5/market/candles?instId=${encodeURIComponent(item.okx)}&bar=${cfg.bar}&limit=${cfg.limit}`);
        const rows = j && j.data;
        if (Array.isArray(rows) && rows.length) {
          const out = [];
          const seen = new Set();
          for (const row of rows.slice().reverse()) {
            const ms = parseInt(row[0], 10);
            const d = new Date(ms);
            const timeKey = cfg.intraday
              ? Math.floor(ms / 1000) - d.getTimezoneOffset() * 60
              : d.toISOString().slice(0, 10);
            if (seen.has(timeKey)) continue;
            seen.add(timeKey);
            out.push({
              time: timeKey,
              labelTime: cfg.intraday
                ? localTimeLabel(d)
                : timeKey,
              open: parseFloat(row[1]),
              high: parseFloat(row[2]),
              low: parseFloat(row[3]),
              close: parseFloat(row[4]),
              volume: parseFloat(row[5] || "0"),
              intraday: cfg.intraday
            });
          }
          if (out.length) return out;
        }
      } catch (_) {}

      // CoinGecko 兜底（国内访问 OKX 受限时保障黄金/BTC 可用）
      if (item.cg) {
        try {
          const days = tier === "1d" ? 1 : (tier === "5d" ? 7 : 180);
          const rows = await fetchJson(`https://api.coingecko.com/api/v3/coins/${encodeURIComponent(item.cg)}/ohlc?vs_currency=usd&days=${days}`);
          if (Array.isArray(rows) && rows.length) {
            const isIntra = tier === "1d" || tier === "5d";
            const map = new Map();
            for (const row of rows) {
              const d = new Date(row[0]);
              const tk = isIntra
                ? Math.floor(row[0] / 1000) - d.getTimezoneOffset() * 60
                : d.toISOString().slice(0, 10);
              const bar = {
                time: tk, labelTime: isIntra ? localTimeLabel(d) : tk, open: row[1], high: row[2], low: row[3], close: row[4], volume: 0, intraday: isIntra
              };
              const prev = map.get(tk);
              if (prev && !isIntra) {
                prev.high = Math.max(prev.high, bar.high);
                prev.low = Math.min(prev.low, bar.low);
                prev.close = bar.close;
              } else {
                map.set(tk, bar);
              }
            }
            return Array.from(map.values()).sort((a, b) => (a.time > b.time ? 1 : -1));
          }
        } catch (_) {}
      }
      return null;
    }

    function getBars(item, tier) {
      const cKey = `${item.kind}:${item.sym}:${tier}`;
      if (cache.has(cKey)) return Promise.resolve(cache.get(cKey));
      if (inflight.has(cKey)) return inflight.get(cKey);

      const p = (async () => {
        let bars = null;
        if (item.kind === "okx") {
          bars = await fetchOkxBars(item, tier);
        } else {
          const itemId = `${item.kind}:${item.sym}`;
          const cands = resolvedCode.has(itemId) ? [resolvedCode.get(itemId)] : item.candidates;
          for (const cand of cands) {
            if (tier === "1d") bars = await fetchTencentIntraday(cand, 1, item.kind);
            else if (tier === "5d") bars = await fetchTencentIntraday(cand, 5, item.kind);
            else if (tier === "week") bars = await fetchTencentKline(cand, "week", 265, item.kind);
            else if (tier === "month") bars = await fetchTencentKline(cand, "month", 260, item.kind);
            else bars = await fetchTencentKline(cand, "day", 265, item.kind);
            if (bars && bars.length) {
              resolvedCode.set(itemId, cand);
              break;
            }
          }
        }
        if (bars && bars.length) {
          cache.set(cKey, bars);
          if (tier === "day" && bars.length >= 2) {
            prevCloseMap.set(`${item.kind}:${item.sym}`, {
              lastDate: String(bars[bars.length - 1].time),
              prevClose: bars[bars.length - 2].close,
              lastClose: bars[bars.length - 1].close
            });
          }
        }
        return bars;
      })().finally(() => {
        inflight.delete(cKey);
      });

      inflight.set(cKey, p);
      return p;
    }

    function computeMA(bars, period) {
      const out = [];
      let sum = 0;
      for (let i = 0; i < bars.length; i++) {
        sum += bars[i].close;
        if (i >= period) sum -= bars[i - period].close;
        if (i >= period - 1) {
          out.push({ time: bars[i].time, value: +(sum / period).toFixed(4) });
        }
      }
      return out;
    }

    function fmtNum(v) {
      if (v == null || Number.isNaN(v)) return "--";
      if (v >= 1000) return v.toLocaleString("en-US", { maximumFractionDigits: 2, minimumFractionDigits: 2 });
      if (v >= 10) return v.toFixed(2);
      return v.toFixed(3);
    }

    let chart = null, mainSeries = null, ma20Series = null, volSeries = null;
    let mainSeriesType = "";
    let currentBars = [];
    let currentItem = null;

    function getPalette() {
      const dark = currentTheme === "dark";
      const cn = colorScheme === "cn";
      const upHex = cn ? (dark ? "#ef5350" : "#d93025") : (dark ? "#26a69a" : "#0f9d58");
      const downHex = cn ? (dark ? "#26a69a" : "#0f9d58") : (dark ? "#ef5350" : "#d93025");
      const upRgba = cn
        ? (dark ? "rgba(239,83,80,0.24)" : "rgba(217,48,37,0.20)")
        : (dark ? "rgba(38,166,154,0.24)" : "rgba(15,157,88,0.22)");
      const downRgba = cn
        ? (dark ? "rgba(38,166,154,0.24)" : "rgba(15,157,88,0.20)")
        : (dark ? "rgba(239,83,80,0.24)" : "rgba(217,48,37,0.20)");
      return {
        bg: dark ? "#191919" : "#ffffff",
        text: dark ? "#c7c7c7" : "#4b5563",
        grid: dark ? "#262626" : "#f0f0ec",
        border: dark ? "#333333" : "#e6e6e2",
        up: upHex,
        down: downHex,
        upRgba,
        downRgba
      };
    }

    function initChart(isIntraday) {
      const el = document.getElementById("chart-el");
      const pal = getPalette();
      const options = {
        width: el.clientWidth,
        height: el.clientHeight,
        layout: {
          background: { type: "solid", color: pal.bg },
          textColor: pal.text,
          fontSize: 11.5
        },
        grid: { vertLines: { color: pal.grid }, horzLines: { color: pal.grid } },
        crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
        rightPriceScale: { borderColor: pal.border },
        timeScale: { borderColor: pal.border, timeVisible: !!isIntraday, secondsVisible: false, rightOffset: 4 }
      };
      if (chart) {
        chart.applyOptions(options);
        return;
      }
      chart = LightweightCharts.createChart(el, options);

      chart.subscribeCrosshairMove((param) => {
        if (!param || !param.time || !currentBars.length) {
          if (currentBars.length) updateHeaderStats(currentItem, currentBars, currentBars[currentBars.length - 1]);
          return;
        }
        const bar = currentBars.find(b => b.time === param.time);
        if (bar) updateHeaderStats(currentItem, currentBars, bar);
      });
    }

    function resolveIntradayRefBase(item, bars) {
      const first = bars[0];
      if (item && item.kind === "okx") return first ? first.open : 0;
      if (first && first.preClose) return first.preClose;
      const pc = prevCloseMap.get(`${item.kind}:${item.sym}`);
      if (pc && activeRangeId === "1D") {
        if (first && first.dayStr && first.dayStr === pc.lastDate) return pc.prevClose;
        return pc.lastClose || pc.prevClose;
      }
      return first ? first.open : 0;
    }

    function updateHeaderStats(item, bars, focusBar) {
      if (!item || !bars || !bars.length) return;
      const b = focusBar || bars[bars.length - 1];
      let refBase = 0;
      if (activeRangeId === "1D") {
        refBase = resolveIntradayRefBase(item, bars);
      } else if (activeRangeId === "5D") {
        refBase = bars[0].open;
      } else {
        const idx = bars.indexOf(b);
        refBase = idx > 0 ? bars[idx - 1].close : b.open;
      }
      const pct = refBase ? ((b.close - refBase) / refBase) * 100 : 0;
      const prefix = item.unitPrefix || "";
      const freshTag = item.kind === "okx"
        ? "24/7 实时"
        : (item.kind === "cn"
            ? (b.intraday ? "A 股分时" : "A 股收盘")
            : (b.intraday ? "美股分时" : "美股收盘"));

      document.getElementById("hdr-name").textContent = item.label;
      document.getElementById("hdr-price").textContent = `${prefix}${fmtNum(b.close)}`;
      const chgEl = document.getElementById("hdr-chg");
      chgEl.textContent = `${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%`;
      chgEl.className = "active-chg " + (pct >= 0 ? "up" : "down");

      const tLabel = b.labelTime || String(b.time);
      document.getElementById("hdr-ohlc").textContent = b.intraday
        ? `${tLabel} · ${freshTag}`
        : `${tLabel} 开 ${fmtNum(b.open)} 高 ${fmtNum(b.high)} 低 ${fmtNum(b.low)} 收 ${fmtNum(b.close)} · ${freshTag}`;
    }

    function sliceByRange(bars, rangeCfg) {
      if (!bars || !bars.length) return [];
      if (rangeCfg.ytd) {
        const latestYear = String(bars[bars.length - 1].time).slice(0, 4);
        const ytdBars = bars.filter(b => String(b.time).startsWith(latestYear));
        return ytdBars.length >= 2 ? ytdBars : bars;
      }
      if (rangeCfg.days && bars.length > rangeCfg.days) {
        return bars.slice(bars.length - rangeCfg.days);
      }
      return bars;
    }

    function renderSeries(bars, rangeCfg, fitRange = true) {
      const isIntraday = bars.some(b => b.intraday);
      initChart(isIntraday);
      const pal = getPalette();
      const visibleBars = sliceByRange(bars, rangeCfg);
      const useCandle = chartMode === "candle" && !(isIntraday && currentItem.kind !== "okx");

      const type = useCandle ? "candle" : "area";
      if (mainSeries && type !== mainSeriesType) {
        chart.removeSeries(mainSeries);
        mainSeries = null;
      }
      mainSeriesType = type;

      if (useCandle) {
        const options = {
          upColor: pal.up, downColor: pal.down,
          borderVisible: false,
          wickUpColor: pal.up, wickDownColor: pal.down
        };
        if (mainSeries) mainSeries.applyOptions(options);
        else mainSeries = chart.addCandlestickSeries(options);
        mainSeries.setData(bars.map(b => ({
          time: b.time, open: b.open, high: b.high, low: b.low, close: b.close
        })));
      } else {
        const refBase = activeRangeId === "1D"
          ? resolveIntradayRefBase(currentItem, visibleBars)
          : (visibleBars[0] || bars[0]).close;
        const last = visibleBars[visibleBars.length - 1] || bars[bars.length - 1];
        const isUp = last.close >= refBase;
        const options = {
          lineColor: isUp ? pal.up : pal.down,
          topColor: isUp ? pal.upRgba : pal.downRgba,
          bottomColor: "rgba(0,0,0,0)",
          lineWidth: 2
        };
        if (mainSeries) mainSeries.applyOptions(options);
        else mainSeries = chart.addAreaSeries(options);
        mainSeries.setData(bars.map(b => ({ time: b.time, value: b.close })));
      }

      if (!isIntraday && bars.length >= 20) {
        if (!ma20Series) ma20Series = chart.addLineSeries({
          color: "#2962FF",
          lineWidth: 1.5,
          priceLineVisible: false,
          lastValueVisible: false
        });
        ma20Series.setData(computeMA(bars, 20));
      } else if (ma20Series) {
        ma20Series.setData([]);
      }

      if (!isIntraday && bars.some(b => b.volume > 0)) {
        if (!volSeries) volSeries = chart.addHistogramSeries({
          priceFormat: { type: "volume" },
          priceScaleId: "",
          lastValueVisible: false,
          priceLineVisible: false
        });
        volSeries.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
        volSeries.setData(bars.map(b => ({
          time: b.time,
          value: b.volume,
          color: b.close >= b.open ? pal.upRgba : pal.downRgba
        })));
      } else if (volSeries) {
        volSeries.setData([]);
      }

      if (!fitRange) return;
      if (visibleBars.length && visibleBars.length < bars.length) {
        chart.timeScale().setVisibleRange({
          from: visibleBars[0].time,
          to: visibleBars[visibleBars.length - 1].time
        });
      } else {
        chart.timeScale().fitContent();
      }
    }

    async function selectItem(item) {
      const mySeq = ++selectSeq;
      currentBars = [];
      currentItem = item;
      document.getElementById("hdr-name").textContent = item.label;
      for (const id of ["hdr-price", "hdr-chg", "hdr-ohlc"]) {
        document.getElementById(id).textContent = "";
      }
      for (const series of [mainSeries, ma20Series, volSeries]) {
        if (series) series.setData([]);
      }
      activeItemKey = item.kind + ":" + item.sym;
      highlightTickerCards();
      const rangeCfg = RANGES.find(r => r.id === activeRangeId) || RANGES[2];
      const ov = document.getElementById("status-overlay");
      ov.textContent = `正在加载 ${item.label} (${rangeCfg.label})...`;
      ov.classList.add("show");

      const bars = await getBars(item, rangeCfg.tier);
      // 严防快速切换标的或时间区间时旧请求覆盖新状态
      if (mySeq !== selectSeq) return;
      if (!bars || !bars.length) {
        ov.textContent = `暂未获取到 ${item.label} (${rangeCfg.label}) 数据，可切换其他时间区间`;
        return;
      }
      currentBars = bars;
      ov.classList.remove("show");
      updateHeaderStats(item, bars);
      renderSeries(bars, rangeCfg);
    }

    function highlightTickerCards() {
      document.querySelectorAll(".ticker-card").forEach(el => {
        el.classList.toggle("active", el.dataset.key === activeItemKey);
      });
    }

    function renderTickerStrip(tab) {
      const strip = document.getElementById("ticker-strip");
      strip.textContent = "";
      tab.items.forEach((item, idx) => {
        const key = item.kind + ":" + item.sym;
        const card = document.createElement("div");
        card.className = "ticker-card" + (idx === 0 ? " active" : "");
        card.dataset.key = key;

        // 严禁拼接 innerHTML（消除 URL 查询参数反射型 DOM XSS）
        const symSpan = document.createElement("span");
        symSpan.className = "t-sym";
        symSpan.textContent = item.label;
        const priceSpan = document.createElement("span");
        priceSpan.className = "t-price";
        priceSpan.textContent = "...";
        const pctSpan = document.createElement("span");
        pctSpan.className = "t-pct";
        card.append(symSpan, priceSpan, pctSpan);

        card.onclick = () => selectItem(item);
        strip.appendChild(card);

        getBars(item, "day").then(bars => {
          if (!bars || !bars.length) {
            priceSpan.textContent = "--";
            return;
          }
          const last = bars[bars.length - 1];
          const prev = bars.length > 1 ? bars[bars.length - 2].close : last.open;
          const pct = prev ? ((last.close - prev) / prev) * 100 : 0;
          const prefix = item.unitPrefix || "";
          priceSpan.textContent = `${prefix}${fmtNum(last.close)}`;
          pctSpan.textContent = `${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%`;
          pctSpan.className = "t-pct " + (pct >= 0 ? "up" : "down");
        });
      });
      if (tab.items.length) selectItem(tab.items[0]);
    }

    function renderRangeBar() {
      const bar = document.getElementById("range-bar");
      bar.textContent = "";
      for (const r of RANGES) {
        const btn = document.createElement("button");
        btn.className = "ctrl-btn" + (activeRangeId === r.id ? " active" : "");
        btn.textContent = r.label;
        btn.onclick = () => {
          activeRangeId = r.id;
          renderRangeBar();
          if (currentItem) selectItem(currentItem);
        };
        bar.appendChild(btn);
      }
      const modeBtn = document.createElement("button");
      modeBtn.className = "ctrl-btn";
      modeBtn.textContent = chartMode === "candle" ? "折线" : "K线";
      modeBtn.onclick = () => {
        chartMode = chartMode === "candle" ? "area" : "candle";
        renderRangeBar();
        if (currentBars.length) renderSeries(currentBars, RANGES.find(r => r.id === activeRangeId), false);
      };
      bar.appendChild(modeBtn);
    }

    function renderTabs() {
      const bar = document.getElementById("tabs-bar");
      bar.textContent = "";
      for (const t of tabs) {
        const btn = document.createElement("button");
        btn.className = "tab-btn" + (t.id === activeTabId ? " active" : "");
        btn.textContent = t.label;
        btn.onclick = () => {
          activeTabId = t.id;
          renderTabs();
          renderTickerStrip(t);
        };
        bar.appendChild(btn);
      }
      const spacer = document.createElement("div");
      spacer.className = "spacer";
      bar.appendChild(spacer);

      const themeBtn = document.createElement("button");
      themeBtn.className = "ctrl-btn";
      themeBtn.textContent = currentTheme === "dark" ? "☀️ 浅色" : "🌙 深色";
      themeBtn.onclick = () => {
        currentTheme = currentTheme === "dark" ? "light" : "dark";
        document.documentElement.setAttribute("data-theme", currentTheme);
        renderTabs();
        if (currentBars.length) renderSeries(currentBars, RANGES.find(r => r.id === activeRangeId), false);
      };
      bar.appendChild(themeBtn);
    }

    function resizeChart() {
      if (!chart) return;
      const el = document.getElementById("chart-el");
      if (el.clientWidth > 0 && el.clientHeight > 0) {
        chart.applyOptions({ width: el.clientWidth, height: el.clientHeight });
      }
    }

    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(resizeChart).observe(document.getElementById("chart-el"));
    }
    window.addEventListener("resize", resizeChart);

    document.documentElement.setAttribute("data-theme", currentTheme);
    document.documentElement.setAttribute("data-color-scheme", colorScheme);
    if (qs.get("compact") === "1") {
      document.documentElement.setAttribute("data-compact", "1");
    }

    if (typeof window.LightweightCharts === "undefined") {
      const ov = document.getElementById("status-overlay");
      ov.textContent = "图表库加载失败（请检查网络对 jsDelivr CDN 的访问后刷新）";
      ov.classList.add("show");
      return;
    }

    renderTabs();
    renderRangeBar();
    const initialTab = tabs.find(t => t.id === activeTabId);
    if (initialTab) renderTickerStrip(initialTab);
  }

  window.DailyBotsDashboard = { create: createDashboard, parseWatchlist };
})();
