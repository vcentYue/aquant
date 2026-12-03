import { api, fmtNum, fmtPct, pctClass, fmtMoney, fmtHand, escapeHtml, loadingHTML, tagHTML, toast } from "../utils.js";
import { initChart, baseTooltip, axisLabelStyle, splitLineStyle, palette } from "../charts.js";

const HOT = [
  ["600519", "贵州茅台"],
  ["000001", "平安银行"],
  ["300750", "宁德时代"],
  ["601318", "中国平安"],
  ["600036", "招商银行"],
  ["002594", "比亚迪"],
];

const SUB_TABS = [
  ["MACD", "MACD"],
  ["KDJ", "KDJ"],
  ["WR", "WR"],
  ["EXPMA", "EXPMA"],
  ["ARBR", "ARBR"],
  ["DPO", "DPO"],
  ["VR", "VR"],
  ["VOL", "量能"],
];

let state = { data: null, sub: "MACD" };

function line(name, data, color, extra = {}) {
  return {
    name,
    type: "line",
    data,
    symbol: "none",
    smooth: false,
    lineStyle: { width: 1.2, color },
    itemStyle: { color },
    emphasis: { disabled: true },
    ...extra,
  };
}

function subSeries(sub, s) {
  if (sub === "MACD") {
    return [
      line("DIF", s.DIF, "#4d8dff"),
      line("DEA", s.DEA, "#f0b90b"),
      {
        name: "MACD",
        type: "bar",
        data: s.MACD.map((v) => ({
          value: v,
          itemStyle: { color: v >= 0 ? palette.red : palette.green },
        })),
        barWidth: "55%",
      },
    ];
  }
  if (sub === "KDJ") {
    return [
      line("K", s.K, "#4d8dff"),
      line("D", s.D, "#f0b90b"),
      line("J", s.J, "#a78bfa"),
    ];
  }
  if (sub === "WR") return [line("WR", s.WR, "#35d0d8")];
  if (sub === "EXPMA") {
    return [line("EXPMA12", s.EXPMA_FAST, "#4d8dff"), line("EXPMA50", s.EXPMA_SLOW, "#f0b90b")];
  }
  if (sub === "ARBR") return [line("AR", s.AR, "#ff8a5b"), line("BR", s.BR, "#4d8dff")];
  if (sub === "DPO") return [line("DPO", s.DPO, "#35d0d8"), line("MADPO", s.MADPO, "#a78bfa")];
  if (sub === "VR") return [line("VR", s.VR, "#4d8dff"), line("VRMA", s.VRMA, "#f0b90b")];
  if (sub === "VOL") {
    return [
      line("VMA5", s.VMA5, "#4d8dff"),
      line("VMA10", s.VMA10, "#f0b90b"),
      line("VMA20", s.VMA20, "#a78bfa"),
      line("量比", s.VRATIO, "#35d0d8", { yAxisIndex: 1, lineStyle: { width: 1, type: "dashed", color: "#35d0d8" } }),
    ];
  }
  return [];
}

function subMarkLines(sub) {
  if (sub === "KDJ") return [{ yAxis: 80 }, { yAxis: 50 }, { yAxis: 20 }];
  if (sub === "WR") return [{ yAxis: 80 }, { yAxis: 20 }];
  if (sub === "ARBR") return [{ yAxis: 100 }];
  if (sub === "DPO") return [{ yAxis: 0 }];
  if (sub === "VR") return [{ yAxis: 100 }, { yAxis: 250 }];
  return [];
}

function buildOption(d, sub) {
  const bars = d.bars;
  const s = d.series;
  const dates = bars.map((b) => b.date);
  const k = bars.map((b) => [b.open, b.close, b.low, b.high]);
  const vols = bars.map((b, i) => ({
    value: b.volume,
    itemStyle: { color: b.close >= b.open ? "rgba(255,90,95,.72)" : "rgba(22,199,132,.72)" },
  }));
  const show = Math.min(170, bars.length);
  const start = ((bars.length - show) / bars.length) * 100;
  const subSeriesList = subSeries(sub, s);

  const series = [
    {
      name: "K线",
      type: "candlestick",
      data: k,
      itemStyle: {
        color: palette.red,
        color0: palette.green,
        borderColor: palette.red,
        borderColor0: palette.green,
      },
    },
    line("MA5", s.MA5, "#f0b90b", { lineStyle: { width: 1, color: "#f0b90b" } }),
    line("MA20", s.MA20, "#4d8dff", { lineStyle: { width: 1, color: "#4d8dff" } }),
    line("MA60", s.MA60, "#a78bfa", { lineStyle: { width: 1, color: "#a78bfa" } }),
    line("BOLL上轨", s.BOLL_UP, "rgba(53,208,216,.55)", { lineStyle: { width: 0.8, color: "rgba(53,208,216,.55)", type: "dashed" } }),
    line("BOLL下轨", s.BOLL_LOW, "rgba(53,208,216,.55)", { lineStyle: { width: 0.8, color: "rgba(53,208,216,.55)", type: "dashed" } }),
    {
      name: "成交量",
      type: "bar",
      xAxisIndex: 1,
      yAxisIndex: 1,
      data: vols,
      barWidth: "62%",
    },
    ...subSeriesList.map((x) => ({ ...x, xAxisIndex: 2, yAxisIndex: x.yAxisIndex === 1 ? 4 : 2 })),
  ];

  const mark = subMarkLines(sub).map((m) => ({
    silent: true,
    symbol: "none",
    lineStyle: { color: "rgba(148,170,200,.28)", type: "dashed", width: 0.8 },
    label: { show: false },
    ...m,
  }));

  return {
    backgroundColor: "transparent",
    animation: false,
    legend: {
      top: 0,
      left: 0,
      itemWidth: 12,
      itemHeight: 7,
      textStyle: { color: palette.text, fontSize: 10.5 },
      data: ["MA5", "MA20", "MA60", "BOLL上轨", "BOLL下轨"],
    },
    tooltip: baseTooltip(),
    axisPointer: { link: [{ xAxisIndex: "all" }], label: { backgroundColor: "#22314d" } },
    grid: [
      { left: 58, right: 48, top: 26, height: "47%" },
      { left: 58, right: 48, top: "62%", height: "12%" },
      { left: 58, right: 48, top: "78%", height: "15%" },
    ],
    xAxis: [0, 1, 2].map((i) => ({
      type: "category",
      data: dates,
      gridIndex: i,
      boundaryGap: true,
      axisLine: { lineStyle: { color: palette.axis } },
      axisTick: { show: false },
      axisLabel: { show: i === 2, ...axisLabelStyle() },
      splitLine: { show: false },
      min: "dataMin",
      max: "dataMax",
    })),
    yAxis: [
      {
        scale: true,
        gridIndex: 0,
        position: "left",
        axisLabel: axisLabelStyle(),
        splitLine: splitLineStyle(),
        axisLine: { show: false },
      },
      {
        scale: true,
        gridIndex: 1,
        position: "left",
        axisLabel: { ...axisLabelStyle(), formatter: (v) => (v >= 1e4 ? (v / 1e4).toFixed(0) + "万" : v) },
        splitLine: { show: false },
        axisLine: { show: false },
      },
      {
        scale: true,
        gridIndex: 2,
        position: "left",
        axisLabel: axisLabelStyle(),
        splitLine: splitLineStyle(),
        axisLine: { show: false },
        name: SUB_TABS.find((t) => t[0] === sub)?.[1] || sub,
        nameTextStyle: { color: "#64748b", fontSize: 10, align: "left" },
      },
      { gridIndex: 2, show: false },
      { scale: true, gridIndex: 2, position: "right", axisLabel: axisLabelStyle(), splitLine: { show: false }, axisLine: { show: false } },
    ],
    dataZoom: [
      { type: "inside", xAxisIndex: [0, 1, 2], start, end: 100 },
      {
        type: "slider",
        xAxisIndex: [0, 1, 2],
        start,
        end: 100,
        bottom: 4,
        height: 16,
        borderColor: "transparent",
        backgroundColor: "#0c1626",
        fillerColor: "rgba(77,141,255,.14)",
        handleStyle: { color: "#2f4c7d", borderColor: "#3f6399" },
        moveHandleStyle: { color: "#2f4c7d" },
        textStyle: { color: "#64748b", fontSize: 9 },
        dataBackground: { lineStyle: { color: "#22314d" }, areaStyle: { color: "rgba(77,141,255,.08)" } },
      },
    ],
    series: series.map((x, idx) =>
      idx >= 7 && mark.length ? { ...x, markLine: { silent: true, data: mark } } : x
    ),
  };
}

function renderQuote(d) {
  const q = d.quote || {};
  const pct = q.pct ?? 0;
  return `
    <div class="quote-head">
      <div class="quote-name">
        <div class="n">${escapeHtml(d.name || q.name || d.code)}
          <span class="tag ${d.source === "sample" ? "medium" : "ok"}">${d.source === "sample" ? "示例数据" : "实时行情"}</span>
        </div>
        <div class="c">${d.code} · ${escapeHtml(d.industry || "—")} · 更新 ${escapeHtml((d.updated || "").slice(11, 19))}</div>
      </div>
      <div class="quote-price">
        <div class="p ${pctClass(pct)}">${fmtNum(q.price, 2)}</div>
        <div class="chg ${pctClass(pct)}">${fmtPct(pct)} <span class="muted">${q.change > 0 ? "+" : ""}${fmtNum(q.change, 2)}</span></div>
      </div>
      <div class="quote-meta">
        <div class="qm"><span>今开</span><b>${fmtNum(q.open, 2)}</b></div>
        <div class="qm"><span>最高</span><b class="up">${fmtNum(q.high, 2)}</b></div>
        <div class="qm"><span>最低</span><b class="down">${fmtNum(q.low, 2)}</b></div>
        <div class="qm"><span>成交量</span><b>${fmtHand(q.volume)}</b></div>
        <div class="qm"><span>成交额</span><b>${fmtMoney(q.amount)}</b></div>
        <div class="qm"><span>换手率</span><b>${q.turnover != null ? q.turnover.toFixed(2) + "%" : "--"}</b></div>
        <div class="qm"><span>市盈率</span><b>${fmtNum(q.pe, 1)}</b></div>
        <div class="qm"><span>总市值</span><b>${fmtMoney(q.total_mcap)}</b></div>
      </div>
    </div>`;
}

function renderSide(d) {
  const p = d.profile;
  const t = p.trend;
  const v = p.volatility;
  const val = p.valuation;
  const color = t.direction === "上升" ? "up" : t.direction === "下降" ? "down" : "";
  const warnHtml = p.warnings.length
    ? p.warnings
        .map(
          (w) => `<div class="warn-item"><i class="risk-dot ${w.level}" style="margin-top:6px"></i>
            <div class="txt"><b>${escapeHtml(w.title)}</b><span>${escapeHtml(w.text)}</span></div></div>`
        )
        .join("")
    : `<div class="muted small">暂无显著风险提示</div>`;
  const sigHtml = d.signals.length
    ? d.signals
        .slice(0, 7)
        .map(
          (s) => `<div class="signal-item">
            <span class="tag ${s.direction === "buy" ? "buy" : s.direction === "sell" ? "sell" : "info"}">${s.direction === "buy" ? "买" : s.direction === "sell" ? "卖" : "注"}</span>
            <div class="txt">${escapeHtml(s.text)}</div>
            <div class="dt">${(s.date || "").slice(5)}</div>
          </div>`
        )
        .join("")
    : `<div class="muted small">近期无交叉信号</div>`;
  const annHtml = (d.announcements || []).length
    ? d.announcements
        .map(
          (a) => `<div class="signal-item" style="display:block">
            <div class="txt" style="margin-bottom:2px">${a.url ? `<a href="${a.url}" target="_blank" rel="noopener">${escapeHtml(a.title)}</a>` : escapeHtml(a.title)}</div>
            <div class="dt">${(a.time || "").slice(0, 10)} · ${escapeHtml(a.event || "")}</div>
          </div>`
        )
        .join("")
    : `<div class="muted small">暂无公告</div>`;

  return `
    <div class="card">
      <div class="card-title"><h3>单股画像</h3><span class="sub">技术 + 估值</span></div>
      <div class="panel-section">
        <h4>趋势</h4>
        <div class="kv"><span>方向 / 强度</span><b class="${color}">${t.direction} · ${t.strength}</b></div>
        <div class="score-bar" style="width:100%;margin:6px 0 8px"><i style="width:${t.strength}%"></i></div>
        <div class="kv"><span>MA20 / MA60</span><b>${fmtNum(t.ma20, 2)} / ${fmtNum(t.ma60, 2)}</b></div>
        <div class="kv"><span>支撑 / 压力</span><b>${fmtNum(t.support, 2)} / ${fmtNum(t.resistance, 2)}</b></div>
      </div>
      <div class="panel-section">
        <h4>波动率</h4>
        <div class="kv"><span>20日年化</span><b>${(v.vol20 * 100).toFixed(1)}% · ${v.regime}</b></div>
        <div class="kv"><span>历史分位</span><b>${(v.percentile * 100).toFixed(0)}%</b></div>
        <div class="kv"><span>波动趋势</span><b>${v.trend}</b></div>
      </div>
      <div class="panel-section">
        <h4>估值与位置</h4>
        <div class="kv"><span>PE / PB</span><b>${fmtNum(val.pe, 1)} / ${fmtNum(val.pb, 2)}</b></div>
        <div class="kv"><span>价格分位</span><b>${(val.price_percentile * 100).toFixed(0)}%</b></div>
        <div class="kv"><span>60日回撤</span><b class="down">${val.drawdown60}%</b></div>
        <div class="kv"><span>20日涨幅</span><b class="${pctClass(val.return20)}">${fmtPct(val.return20)}</b></div>
      </div>
    </div>

    <div class="card mt16">
      <div class="card-title"><h3>风险面板</h3><span class="sub">${p.warnings.length} 项提示</span></div>
      ${warnHtml}
    </div>

    <div class="card mt16">
      <div class="card-title"><h3>近期信号</h3><span class="sub">最近 8 个交易日</span></div>
      ${sigHtml}
    </div>

    <div class="card mt16">
      <div class="card-title"><h3>最新公告</h3><span class="sub">交易所披露</span></div>
      ${annHtml}
    </div>`;
}

function snapshotRows(d) {
  const l = d.latest;
  const items = [
    ["K / D / J", `${fmtNum(l.K, 1)} / ${fmtNum(l.D, 1)} / ${fmtNum(l.J, 1)}`],
    ["MACD (DIF/DEA)", `${fmtNum(l.DIF, 2)} / ${fmtNum(l.DEA, 2)}`],
    ["WR(14)", fmtNum(l.WR, 1)],
    ["AR / BR", `${fmtNum(l.AR, 1)} / ${fmtNum(l.BR, 1)}`],
    ["DPO / MADPO", `${fmtNum(l.DPO, 2)} / ${fmtNum(l.MADPO, 2)}`],
    ["VR / VRMA", `${fmtNum(l.VR, 1)} / ${fmtNum(l.VRMA, 1)}`],
    ["量比", fmtNum(l.VRATIO, 2)],
    ["MFI(14)", fmtNum(l.MFI, 1)],
    ["CMF(20)", fmtNum(l.CMF, 3)],
    ["ATR(14)", fmtNum(l.ATR, 2)],
    ["ADX(14)", fmtNum(l.ADX, 1)],
    ["换手率", l.TURNOVER != null ? l.TURNOVER.toFixed(2) + "%" : "--"],
  ];
  return `<div class="grid grid-4" style="gap:8px">
    ${items
      .map(
        ([k, v]) => `<div class="kv" style="border:1px solid var(--border);border-radius:8px;padding:8px 10px;background:rgba(255,255,255,.012)">
          <span>${k}</span><b>${v}</b></div>`
      )
      .join("")}
  </div>`;
}

function bindSearch(el, code) {
  const input = el.querySelector("#stockSearch");
  const go = () => {
    const v = (input.value || "").trim();
    const m = v.match(/\d{6}/);
    if (!m) return toast("请输入 6 位股票代码", "err");
    if (m[0] === code) return;
    location.hash = `#/stock/${m[0]}`;
  };
  el.querySelector("#stockSearchBtn")?.addEventListener("click", go);
  input?.addEventListener("keydown", (e) => e.key === "Enter" && go());
  el.querySelectorAll("[data-hot]").forEach((b) =>
    b.addEventListener("click", () => (location.hash = `#/stock/${b.dataset.hot}`))
  );
}

let last = { code: null, data: null };

export async function render(el, params, force) {
  const code = params[0] || localStorage.getItem("lastCode") || "600519";
  localStorage.setItem("lastCode", code);
  el.innerHTML = `
    <div class="page-head">
      <div><h1>个股分析</h1><p>10 类技术指标 · 趋势画像 · 风险面板 · 公告关联</p></div>
      <div class="head-actions">
        <input id="stockSearch" class="input" style="width:180px" placeholder="输入 6 位股票代码" value="${escapeHtml(code)}">
        <button class="btn" id="stockSearchBtn">分析</button>
      </div>
    </div>
    <div class="tabs mb10">
      ${HOT.map(([c, n]) => `<span class="chip click" data-hot="${c}">${n} <span class="muted">${c}</span></span>`).join("")}
    </div>
    <div id="stockBody">${loadingHTML("正在计算指标与画像…")}</div>`;
  bindSearch(el, code);

  const body = el.querySelector("#stockBody");
  // 同一只股票且非强制刷新时直接用上次结果，换代码才重新请求
  let d = !force && last.data && last.code === code ? last.data : null;
  if (!d) {
    try {
      d = await api(`/api/analysis?code=${encodeURIComponent(code)}`);
      last = { code, data: d };
    } catch (e) {
      body.innerHTML = `<div class="card"><div class="empty">加载失败：${escapeHtml(e.message)}<br><br><button class="btn ghost sm" onclick="location.reload()">重试</button></div></div>`;
      return;
    }
  }
  state = { data: d, sub: "MACD" };
  body.innerHTML = `
    ${renderQuote(d)}
    <div class="stock-layout">
      <div>
        <div class="card">
          <div class="ind-head">
            <div class="tabs">
              ${SUB_TABS.map(([k, n]) => `<span class="tab ${k === "MACD" ? "active" : ""}" data-sub="${k}">${n}</span>`).join("")}
            </div>
            <div class="muted small">前复权 · 日线 · ${d.bars.length} 根K线</div>
          </div>
          <div id="mainChart" class="chart-main"></div>
        </div>
        <div class="card mt16">
          <div class="card-title"><h3>指标快照</h3><span class="sub">最新交易日</span></div>
          ${snapshotRows(d)}
          <div class="muted small mt10">数据区间 ${d.profile.data_quality.start} ~ ${d.profile.data_quality.end} · 异常记录 ${d.profile.data_quality.anomalies} 条</div>
        </div>
      </div>
      <div>${renderSide(d)}</div>
    </div>`;

  const chart = initChart("mainChart");
  chart.setOption(buildOption(d, "MACD"));

  body.querySelectorAll("[data-sub]").forEach((tab) => {
    tab.addEventListener("click", () => {
      body.querySelectorAll("[data-sub]").forEach((t) => t.classList.toggle("active", t === tab));
      state.sub = tab.dataset.sub;
      chart.setOption(buildOption(state.data, state.sub), true);
    });
  });
}
