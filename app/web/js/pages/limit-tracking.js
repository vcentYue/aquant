import { escapeHtml, fmtNum, fmtPct, fmtMoney, pctClass } from "../utils.js";
import { initChart, baseTooltip, axisLabelStyle, palette } from "../charts.js";

/* ---------------------------------------------------------------- Mock 数据 */
const DATES = ["20261127", "20261126", "20261125", "20261124", "20261121", "20261120"];
const INDUSTRIES = [
  "半导体", "证券", "软件开发", "电池", "光伏设备", "化学制品", "汽车零部件",
  "医疗器械", "通信设备", "电力设备", "消费电子", "专用设备", "航空装备",
  "IT服务", "有色金属", "食品加工", "环保设备", "房地产开发",
];
// 名称与真实代码一一对应，点击后能进入对应个股分析页
const STOCKS = [
  ["新易盛", "300502"], ["东山精密", "002384"], ["沪电股份", "002463"], ["克来机电", "603960"],
  ["证通电子", "002197"], ["鹿山新材", "603051"], ["宏川智慧", "002930"], ["利君股份", "002651"],
  ["天圣制药", "002872"], ["盛剑科技", "603324"], ["真视通", "002771"], ["华胜天成", "600410"],
  ["东方通信", "600776"], ["中科曙光", "603019"], ["浪潮信息", "000977"], ["光迅科技", "002281"],
  ["太辰光", "300570"], ["天孚通信", "300394"], ["剑桥科技", "603083"], ["华工科技", "000988"],
  ["光库科技", "300620"], ["仕佳光子", "688313"], ["源杰科技", "688498"], ["长光华芯", "688048"],
  ["炬光科技", "688167"], ["德科立", "688205"], ["金信诺", "300252"], ["通宇通讯", "002792"],
  ["盛路通信", "002446"], ["武汉凡谷", "002194"], ["大富科技", "300134"], ["福蓉科技", "603327"],
  ["和胜股份", "002824"], ["亚太科技", "002540"], ["万顺新材", "300057"], ["云铝股份", "000807"],
  ["神火股份", "000933"], ["天山铝业", "002532"], ["中际旭创", "300308"], ["天齐锂业", "002466"],
  ["赣锋锂业", "002460"], ["立讯精密", "002475"], ["歌尔股份", "002241"], ["北方华创", "002371"],
  ["紫光国微", "002049"], ["士兰微", "600460"], ["兆易创新", "603986"], ["三安光电", "600703"],
];

function hash(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function buildPool(date) {
  const r = rng(hash(date));
  const count = 36 + Math.floor(r() * 13);
  const out = [];
  for (let i = 0; i < count; i++) {
    const p = r();
    const boards = p > 0.93 ? 5 : p > 0.87 ? 4 : p > 0.78 ? 3 : p > 0.6 ? 2 : 1;
    const [name, code] = STOCKS[i % STOCKS.length];
    const statDays = boards + Math.floor(r() * 4);
    out.push({
      code,
      name,
      industry: INDUSTRIES[Math.floor(r() * INDUSTRIES.length)],
      boards,
      stat: `${statDays}/${boards}`,
      pct: 9.9 + r() * 0.2,
      turnover: 1 + r() * 24,
      amount: (1 + r() * 28) * 1e8,
      seal: (0.1 + r() * 12) * 1e8,
      open_times: Math.floor(r() * 4),
    });
  }
  return out;
}

function trackOf(stock, date, days) {
  const r = rng(hash(`${stock.code}-${date}-${days}`));
  const next = -3 + r() * 12.5; // 次日涨跌幅
  const drift = (r() - 0.42) * 3.2; // 后续日均漂移
  const cum = next + (days - 1) * drift;
  const maxdd = Math.min(cum, 0) - r() * 4;
  return {
    next: next,
    cum: cum,
    maxdd: maxdd,
    vr: 0.5 + r() * 3.5,
  };
}

function decorate(rows, date, days) {
  return rows.map((s) => ({ ...s, t: trackOf(s, date, days) }));
}

/* ---------------------------------------------------------------- 计算 */
function metrics(rows) {
  const n = rows.length || 1;
  const lianban = rows.filter((r) => r.boards >= 2).length;
  const avg = (k) => rows.reduce((s, r) => s + (r.t[k] || 0), 0) / n;
  const wins = rows.filter((r) => r.t.cum > 0).length;
  return {
    count: rows.length,
    lianban,
    lianbanRate: (lianban / n) * 100,
    next: avg("next"),
    cum: avg("cum"),
    winRate: (wins / n) * 100,
    maxdd: avg("maxdd"),
  };
}

const bucketOf = (b) => (b >= 5 ? "5板+" : `${b}板`);
const BUCKETS = ["1板", "2板", "3板", "4板", "5板+"];

function groupBy(rows, key, valFn) {
  const map = {};
  rows.forEach((r) => {
    const k = key(r);
    (map[k] = map[k] || []).push(valFn(r));
  });
  return map;
}

function cardHTML(label, sub, value, note, cls = "") {
  return `<div class="index-card">
    <div class="nm">${label}<span>${sub}</span></div>
    <div class="val ${cls}">${value}</div>
    <div class="pct ${cls}">${note}</div>
  </div>`;
}

/* ---------------------------------------------------------------- 页面 */
export async function render(el) {
  const state = {
    date: DATES[0],
    days: 5,
    boards: "all",
    industry: "all",
    sortKey: "cum",
    sortDir: -1,
  };
  let all = decorate(buildPool(state.date), state.date, state.days);

  el.innerHTML = `
    <div class="page-head">
      <div><h1>涨停追踪</h1><p>涨停 / 炸板 / 连板梯队 · 实时追踪</p></div>
      <div class="head-actions">
        <select id="ltDate" class="select">
          ${DATES.map((d) => `<option value="${d}">${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6)}</option>`).join("")}
        </select>
        <select id="ltDays" class="select">
          ${[1, 3, 5, 10].map((d) => `<option value="${d}" ${d === 5 ? "selected" : ""}>追踪 ${d} 日</option>`).join("")}
        </select>
        <select id="ltBoards" class="select">
          <option value="all">全部连板</option>
          <option value="1">1板</option>
          <option value="2">2板</option>
          <option value="3">3板</option>
          <option value="4">4板及以上</option>
        </select>
        <select id="ltIndustry" class="select">
          <option value="all">全部题材</option>
          ${INDUSTRIES.map((i) => `<option value="${i}">${i}</option>`).join("")}
        </select>
        <span class="tag info">Mock 演示</span>
      </div>
    </div>

    <div class="index-grid" id="ltMetrics"></div>

    <div class="grid overview-three mt16">
      <div class="card">
        <div class="card-title"><h3>连板梯队</h3><span class="sub" id="ltLadderSub"></span></div>
        <div id="ltLadder" class="chart-sm" style="height:200px"></div>
      </div>
      <div class="card">
        <div class="card-title"><h3>题材表现</h3><span class="sub">按平均累计收益</span></div>
        <div id="ltTheme" class="chart-sm" style="height:200px"></div>
      </div>
      <div class="card">
        <div class="card-title"><h3>收益与回撤</h3><span class="sub">分连板梯队</span></div>
        <div id="ltCompare" class="chart-sm" style="height:200px"></div>
      </div>
    </div>

    <div class="card mt16">
      <div class="card-title"><h3>个股明细</h3><span class="sub" id="ltTableSub"></span></div>
      <div id="ltTable" class="scroll-y"></div>
    </div>`;

  const chLadder = initChart("ltLadder");
  const chTheme = initChart("ltTheme");
  const chCompare = initChart("ltCompare");

  const filtered = () => {
    let rows = all;
    if (state.boards !== "all") {
      const b = Number(state.boards);
      rows = rows.filter((r) => (b === 4 ? r.boards >= 4 : r.boards === b));
    }
    if (state.industry !== "all") rows = rows.filter((r) => r.industry === state.industry);
    return rows;
  };

  const sortRows = (rows) => {
    const dir = state.sortDir;
    const key = state.sortKey;
    const val = (r) =>
      key === "cum" ? r.t.cum : key === "next" ? r.t.next : key === "maxdd" ? r.t.maxdd : r[key] || 0;
    return rows.slice().sort((a, b) => (val(a) - val(b)) * dir);
  };

  const tableHTML = (rows) => {
    if (!rows.length) return `<div class="empty">当前筛选条件下暂无涨停个股</div>`;
    const arrow = (k) =>
      state.sortKey === k ? `<span class="muted">${state.sortDir > 0 ? "▲" : "▼"}</span>` : "";
    const th = (k, label) => `<th data-sort="${k}" style="cursor:pointer">${label} ${arrow(k)}</th>`;
    return `<div class="scroll"><table class="tbl">
      <thead><tr>
        <th>#</th><th>标的</th><th>题材</th>${th("boards", "连板")}<th>涨停统计</th>
        ${th("turnover", "换手率")}${th("amount", "成交额")}${th("seal", "封板资金")}${th("open_times", "炸板")}
        ${th("next", "次日")}${th("cum", `${state.days}日累计`)}${th("maxdd", "最大回撤")}<th>信号</th>
      </tr></thead>
      <tbody>${sortRows(rows)
        .map((r, i) => {
          const tags = [];
          if (r.t.next >= 9.8) tags.push('<span class="tag buy">涨停</span>');
          else if (r.t.next <= -9.8) tags.push('<span class="tag sell">跌停</span>');
          if (r.t.cum > 5) tags.push('<span class="tag high">强势</span>');
          else if (r.t.cum <= -5) tags.push('<span class="tag ok">走弱</span>');
          return `<tr data-code="${r.code}" style="cursor:pointer">
            <td class="mono muted">${i + 1}</td>
            <td><a href="#/stock/${r.code}" style="color:inherit"><b>${escapeHtml(r.name)}</b></a> <span class="code">${r.code}</span></td>
            <td class="muted">${escapeHtml(r.industry)}</td>
            <td><span class="chip">${r.boards}板</span></td>
            <td class="mono muted">${escapeHtml(r.stat)}</td>
            <td class="mono">${r.turnover.toFixed(2)}%</td>
            <td class="mono">${fmtMoney(r.amount, 1)}</td>
            <td class="mono">${fmtMoney(r.seal, 1)}</td>
            <td class="mono muted">${r.open_times} 次</td>
            <td class="mono ${pctClass(r.t.next)}">${fmtPct(r.t.next)}</td>
            <td class="mono ${pctClass(r.t.cum)}">${fmtPct(r.t.cum)}</td>
            <td class="mono ${pctClass(r.t.maxdd)}">${fmtPct(r.t.maxdd)}</td>
            <td>${tags.length ? tags.join(" ") : '<span class="tag info">中性</span>'}</td>
          </tr>`;
        })
        .join("")}</tbody></table></div>`;
  };

  const paintMetrics = (rows) => {
    const m = metrics(rows);
    el.querySelector("#ltMetrics").innerHTML = [
      cardHTML("涨停家数", "当日", fmtNum(m.count, 0), `成交额合计 ${fmtMoney(rows.reduce((s, r) => s + r.amount, 0), 0)}`),
      cardHTML("连板家数", "≥2板", fmtNum(m.lianban, 0), `连板率 ${m.lianbanRate.toFixed(1)}%`),
      cardHTML("平均次日涨幅", "T+1", fmtPct(m.next), "按等权计算", pctClass(m.next)),
      cardHTML(`平均${state.days}日累计`, "等权", fmtPct(m.cum), "含次日", pctClass(m.cum)),
      cardHTML("胜率", "累计>0", `${m.winRate.toFixed(1)}%`, `${rows.filter((r) => r.t.cum > 0).length} / ${rows.length} 只`),
      cardHTML("平均最大回撤", `${state.days}日`, fmtPct(m.maxdd), "相对涨停日收盘", pctClass(m.maxdd)),
    ].join("");
  };

  const paintCharts = (rows) => {
    const groups = groupBy(rows, (r) => bucketOf(r.boards), (r) => r);
    const counts = BUCKETS.map((b) => (groups[b] || []).length);

    chLadder?.setOption(
      {
        backgroundColor: "transparent",
        grid: { left: 36, right: 12, top: 14, bottom: 22 },
        tooltip: baseTooltip({ trigger: "axis", axisPointer: { type: "shadow" } }),
        xAxis: { type: "category", data: BUCKETS, axisLabel: axisLabelStyle(), axisLine: { lineStyle: { color: palette.axis } }, axisTick: { show: false } },
        yAxis: { type: "value", axisLabel: axisLabelStyle(), splitLine: { lineStyle: { color: "rgba(38,58,90,.5)", type: "dashed" } } },
        series: [
          {
            type: "bar",
            data: counts,
            barWidth: 16,
            itemStyle: {
              borderRadius: [4, 4, 0, 0],
              color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: "#ff6b70" }, { offset: 1, color: "rgba(255,90,95,.35)" }] },
            },
            label: { show: true, position: "top", color: palette.text, fontSize: 10 },
          },
        ],
      },
      true
    );

    const themeMap = groupBy(rows, (r) => r.industry, (r) => r.t.cum);
    const themes = Object.entries(themeMap)
      .map(([k, v]) => ({ name: k, avg: v.reduce((a, b) => a + b, 0) / v.length }))
      .sort((a, b) => b.avg - a.avg)
      .slice(0, 8)
      .reverse();

    chTheme?.setOption(
      {
        backgroundColor: "transparent",
        grid: { left: 76, right: 40, top: 8, bottom: 8 },
        tooltip: baseTooltip({ trigger: "axis", axisPointer: { type: "shadow" } }),
        xAxis: { type: "value", axisLabel: axisLabelStyle(), splitLine: { lineStyle: { color: "rgba(38,58,90,.45)", type: "dashed" } } },
        yAxis: { type: "category", data: themes.map((t) => t.name), axisLabel: axisLabelStyle(), axisLine: { lineStyle: { color: palette.axis } }, axisTick: { show: false } },
        series: [
          {
            type: "bar",
            data: themes.map((t) => ({ value: Number(t.avg.toFixed(2)), itemStyle: { color: t.avg >= 0 ? palette.red : palette.green, borderRadius: [0, 4, 4, 0] } })),
            barWidth: 9,
            label: { show: true, position: "right", color: palette.text, fontSize: 9.5, formatter: "{c}%" },
          },
        ],
      },
      true
    );

    const cmp = BUCKETS.map((b) => {
      const g = groups[b] || [];
      if (!g.length) return { next: 0, cum: 0 };
      return {
        next: g.reduce((s, r) => s + r.t.next, 0) / g.length,
        cum: g.reduce((s, r) => s + r.t.cum, 0) / g.length,
      };
    });

    chCompare?.setOption(
      {
        backgroundColor: "transparent",
        legend: { top: 0, itemWidth: 9, itemHeight: 9, textStyle: { color: palette.text, fontSize: 10.5 } },
        grid: { left: 40, right: 12, top: 30, bottom: 22 },
        tooltip: baseTooltip({ trigger: "axis", axisPointer: { type: "shadow" } }),
        xAxis: { type: "category", data: BUCKETS, axisLabel: axisLabelStyle(), axisLine: { lineStyle: { color: palette.axis } }, axisTick: { show: false } },
        yAxis: { type: "value", axisLabel: axisLabelStyle(), splitLine: { lineStyle: { color: "rgba(38,58,90,.5)", type: "dashed" } } },
        series: [
          { name: "次日", type: "bar", data: cmp.map((c) => Number(c.next.toFixed(2))), barWidth: 10, itemStyle: { color: "#ff8a5b", borderRadius: [3, 3, 0, 0] } },
          { name: `${state.days}日累计`, type: "bar", data: cmp.map((c) => Number(c.cum.toFixed(2))), barWidth: 10, itemStyle: { color: "#4d8dff", borderRadius: [3, 3, 0, 0] } },
        ],
      },
      true
    );

    el.querySelector("#ltLadderSub").textContent = `共 ${rows.length} 只`;
  };

  const refresh = () => {
    const rows = filtered();
    paintMetrics(rows);
    paintCharts(rows);
    el.querySelector("#ltTable").innerHTML = tableHTML(rows);
    el.querySelector("#ltTableSub").textContent = `${rows.length} 只 · 点击表头排序，点击名称进入个股分析`;
  };

  // 筛选栏联动
  el.querySelector("#ltDate").addEventListener("change", (e) => {
    state.date = e.target.value;
    all = decorate(buildPool(state.date), state.date, state.days);
    refresh();
  });
  el.querySelector("#ltDays").addEventListener("change", (e) => {
    state.days = Number(e.target.value);
    all = decorate(all, state.date, state.days);
    refresh();
  });
  el.querySelector("#ltBoards").addEventListener("change", (e) => {
    state.boards = e.target.value;
    refresh();
  });
  el.querySelector("#ltIndustry").addEventListener("change", (e) => {
    state.industry = e.target.value;
    refresh();
  });

  // 表头排序 + 行跳转（事件委托，表格重绘后仍有效）
  el.querySelector("#ltTable").addEventListener("click", (e) => {
    const th = e.target.closest("th[data-sort]");
    if (th) {
      const k = th.dataset.sort;
      if (state.sortKey === k) state.sortDir *= -1;
      else {
        state.sortKey = k;
        state.sortDir = -1;
      }
      refresh();
      return;
    }
    const tr = e.target.closest("tr[data-code]");
    if (tr) location.hash = `#/stock/${tr.dataset.code}`;
  });

  refresh();
}
