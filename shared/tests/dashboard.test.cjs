const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const docs = path.join(__dirname, "../../docs");
const core = fs.readFileSync(path.join(docs, "dashboard-core.js"), "utf8");
const flush = () => new Promise(resolve => setImmediate(resolve));

function loadPageConfig(page, search) {
  const html = fs.readFileSync(path.join(docs, page), "utf8");
  const window = { location: { search } };
  const context = vm.createContext({ window, URLSearchParams });
  vm.runInContext(core, context);
  let result;
  window.DailyBotsDashboard.create = config => { result = config; };
  vm.runInContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], context);
  return result;
}

test("embed links accept supported aliases and enforce watchlist limits", () => {
  const us = loadPageConfig("tv-dashboard.html",
    "?l1=" + encodeURIComponent("Alias|NASDAQ:NVDA,INVALID:ABC,SP:SPX,NYSE:BRK.B,NASDAQ:NVDA"));
  assert.equal(us.tabs.at(-1).items.map(item => item.candidates[0]).join(","), "usNVDA.OQ,us.INX,usBRK.B.N");
  const list = Array.from({ length: 50 }, (_, i) => "sh" + String(600000 + i));
  const cn = loadPageConfig("cn-dashboard.html", "?wl=bad,Alias%7C600000," + list.join(","));
  assert.equal(cn.tabs.at(-1).items.length, 24);
  assert.equal(cn.tabs.at(-1).items[0].label, "Alias");
  assert.equal(cn.tabs.at(-1).items[1].sym, "sh600001");
});

class Element {
  constructor() {
    this.children = [];
    this.dataset = {};
    this.classList = { add() {}, remove() {}, toggle() {} };
  }
  set textContent(value) {
    this.text = value;
    this.children.length = 0;
  }
  get textContent() { return this.text; }
  append(...children) { this.children.push(...children); }
  appendChild(child) { this.append(child); }
  setAttribute() {}
}

function mount(items, { fetch, jsonp } = {}) {
  const byId = new Map();
  const el = id => {
    if (!byId.has(id)) byId.set(id, new Element());
    return byId.get(id);
  };
  const series = [];
  const charts = [];
  function addSeries() {
    const s = {
      setData(data) { this.data = data; },
      applyOptions() {},
      priceScale() { return { applyOptions() {} }; }
    };
    series.push(s);
    return s;
  }
  const LightweightCharts = {
    CrosshairMode: { Normal: 0 },
    createChart() {
      const chart = {
        subscribeCrosshairMove(handler) { this.hover = handler; },
        addCandlestickSeries: addSeries, addAreaSeries: addSeries,
        addHistogramSeries: addSeries, addLineSeries: addSeries,
        removeSeries(s) { series.splice(series.indexOf(s), 1); },
        applyOptions() {},
        timeScale() { return { setVisibleRange() {}, fitContent() {} }; }
      };
      charts.push(chart);
      return chart;
    }
  };
  const window = { LightweightCharts, location: { search: "" }, addEventListener() {} };
  const document = {
    getElementById: el, createElement: () => new Element(),
    documentElement: new Element(), querySelectorAll: () => [],
    head: {
      appendChild(script) {
        queueMicrotask(() => {
          const url = new URL(script.src);
          window[url.searchParams.get("_var")] = jsonp(url);
          script.onload();
        });
      }
    }
  };
  // Explicitly advance request deadlines without wall-clock delays.
  const timers = new Map();
  let nextTimer = 0;
  vm.runInNewContext(core, {
    window, document, fetch, LightweightCharts, AbortController, URLSearchParams,
    setTimeout(fn, delay) { timers.set(++nextTimer, { fn, delay }); return nextTimer; },
    clearTimeout(id) { timers.delete(id); }
  });
  window.DailyBotsDashboard.create({ tabs: [{ id: "test", label: "Test", items }] });
  const click = (id, label) => el(id).children.find(btn => btn.textContent === label).onclick();
  return { charts, series, el, click, timers };
}

const coin = sym => ({ label: sym, kind: "okx", sym, cg: sym, okx: sym });
const ms = Date.UTC(2026, 5, 1, 12);
const ok = payload => ({ ok: true, json: async () => payload });

test("both providers time out, including stalled response bodies; fallback has a time label", async () => {
  let stallFallback = false;
  const calls = [];
  const app = mount([coin("BTC")], {
    fetch: async (url, { signal }) => {
      calls.push({ url, signal });
      if (url.includes("coingecko") && !stallFallback) return ok([[ms, 1, 2, 1, 2]]);
      return { ok: true, json: () => new Promise((_, reject) => signal.addEventListener("abort", reject)) };
    }
  });
  const expire = () => {
    assert.equal(app.timers.size, 1);
    const [{ fn, delay }] = [...app.timers.values()];
    assert.ok(delay > 0 && delay <= 10000);
    fn();
  };
  await flush();
  expire();
  await flush();
  assert.match(calls[1].url, /coingecko/);
  app.click("range-bar", "1D");
  await flush();
  expire();
  await flush();
  assert.match(app.el("hdr-ohlc").textContent, /^\d\d-\d\d \d\d:\d\d ·/);
  stallFallback = true;
  app.click("range-bar", "5D");
  await flush();
  expire();
  await flush();
  expire();
  await flush();
  assert.match(app.el("status-overlay").textContent, /暂未获取/);
  assert.equal(app.timers.size, 0);
});

test("keep session close in sampled intraday data and reuse chart across controls", async () => {
  const code = "sh600001";
  const app = mount([{ label: code, kind: "cn", sym: code, candidates: [code] }], {
    jsonp: url => ({
      data: { [code]: url.pathname.endsWith("day/query")
        ? { data: [{ date: "20260601", data: ["1453 1", "1454 2", "1455 3", "1456 4", "1457 5", "1458 6", "1459 7", "1500 8"] }] }
        : { day: [["2026-06-01", 1, 2, 3, 1, 9]] } }
    })
  });
  await flush();
  app.click("range-bar", "5D");
  await flush();
  assert.match(app.el("hdr-ohlc").textContent, /15:00 BJT/);
  assert.equal(app.series[0].data.map(bar => bar.value).join(","), "1,6,8");
  app.click("tabs-bar", "🌙 深色");
  app.click("range-bar", "1M");
  await flush();
  app.click("range-bar", "K线");
  assert.equal(app.charts.length, 1);
  assert.equal(app.series.at(-1).data[0].close, 2);
});

test("old data never appears under a pending or failed ticker after rapid switches", async () => {
  let finishSlow;
  const slow = new Promise(resolve => { finishSlow = resolve; });
  const app = mount([coin("first"), coin("slow"), coin("empty")], {
    fetch: async url => {
      if (url.includes("first")) return ok({ data: [[ms, 10, 20, 10, 15, 0]] });
      if (url.includes("slow")) return slow;
      return { ok: false };
    }
  });
  await flush();
  assert.equal(app.el("hdr-price").textContent, "15.00");
  const [, second, third] = app.el("ticker-strip").children;
  second.onclick();
  third.onclick();
  await flush();
  app.charts[0].hover({ time: "2026-06-01" });
  app.click("tabs-bar", "🌙 深色");
  finishSlow(ok({ data: [[ms, 4, 6, 2, 5, 0]] }));
  await flush();
  assert.equal(app.el("hdr-name").textContent, "empty");
  assert.equal(app.el("hdr-price").textContent, "");
  assert.match(app.el("status-overlay").textContent, /暂未获取到 empty/);
  assert.ok(app.series.every(s => !s.data.length));
});

test("OKX 1D uses first intraday candle open instead of prevCloseMap.lastClose and merges daily CG bars", async () => {
  const app = mount([coin("BTC")], {
    fetch: async url => {
      if (url.includes("candles") && url.includes("bar=1D")) {
        return ok({ data: [[ms - 86400000, "90", "105", "88", "100", "10"]] });
      }
      if (url.includes("candles") && url.includes("bar=15m")) {
        return ok({ data: [
          [ms, "112", "125", "111", "121", "5"],
          [ms - 3600000, "110", "115", "109", "112", "4"],
        ] });
      }
      return { ok: false };
    }
  });
  await flush();
  assert.equal(app.el("hdr-price").textContent, "100.00");
  app.click("range-bar", "1D");
  await flush();
  assert.equal(app.el("hdr-price").textContent, "121.00");
  assert.equal(app.el("hdr-chg").textContent, "+10.00%");

  const cgApp = mount([coin("BTC")], {
    fetch: async url => {
      if (url.includes("coingecko") && url.includes("days=180")) {
        return ok([
          [ms, 10, 12, 9, 11],
          [ms + 3600000, 11, 15, 8, 14],
        ]);
      }
      return { ok: false };
    }
  });
  await flush();
  cgApp.click("range-bar", "K线");
  const kBars = cgApp.series.at(-1).data;
  assert.equal(kBars.length, 1);
  assert.equal(kBars[0].open, 10);
  assert.equal(kBars[0].high, 15);
  assert.equal(kBars[0].low, 8);
  assert.equal(kBars[0].close, 14);
});
