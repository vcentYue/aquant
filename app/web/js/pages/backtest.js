import { api, fmtNum, fmtPct, pctClass, escapeHtml, loadingHTML, toast } from "../utils.js";
import { initChart, baseTooltip, axisLabelStyle, splitLineStyle, palette } from "../charts.js";

let strategies = [];
let currentStrategy = "ma_cross";

function today() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function yearAgo() {
  const d = new Date();
  d.setFullYear(d.getFullYear() - 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function paramsHTML(strategy) {
  const ps = strategy?.params || [];
  return ps
    .map((p) => {
      if (p.type === "bool") {
        return `<label class="field" style="flex-direction:row;align-items:center;gap:8px">
          <input type="checkbox" data-pkey="${p.key}" ${p.default ? "checked" : ""} style="accent-color:#4d8dff">
          <span>${p.label}</span></label>`;
      }
      return `<label class="field">${p.label}
        <input class="input" type="number" data-pkey="${p.key}" value="${p.default}" min="${p.min}" max="${p.max}" step="${p.step || 1}">
      </label>`;
    })
    .join("");
}

function readParams(root) {
  const out = {};
  root.querySelectorAll("[data-pkey]").forEach((inp) => {
    const k = inp.dataset.pkey;
    if (inp.type === "checkbox") out[k] = inp.checked;
    else out[k] = Number(inp.value);
  });
  return out;
}

function metricsHTML(metrics) {
  return `<div class="metric-grid">${metrics
    .map((m) => {
      let cls = "";
      if (["总收益率", "年化收益率", "累计盈亏"].includes(m.name)) cls = m.raw > 0 ? "up" : m.raw < 0 ? "down" : "";
      if (m.name === "最大回撤") cls = "down";
      if (m.name === "夏普比率" || m.name === "卡玛比率") cls = m.raw >= 1 ? "up" : "";
      return `<div class="metric"><div class="k">${m.name}</div>
        <div class="v ${cls}">${m.value}</div>
        <div class="hint">${m.hint || ""}</div></div>`;
    })
    .join("")}</div>`;
}

function tradesHTML(trades) {
  if (!trades.length) return `<div class="empty">区间内没有产生完整交易</div>`;
  return `<div class="scroll" style="max-height:320px"><table class="tbl">
    <thead><tr><th>买入</th><th>卖出</th><th>买入价</th><th>卖出价</th><th>股数</th><th>持有</th><th>盈亏</th><th>收益率</th><th>原因</th></tr></thead>
    <tbody>${trades
      .slice()
      .reverse()
      .map(
        (t) => `<tr>
          <td class="mono">${t.buy_date}</td>
          <td class="mono">${t.sell_date}</td>
          <td class="mono">${fmtNum(t.buy_price, 2)}</td>
          <td class="mono">${fmtNum(t.sell_price, 2)}</td>
          <td class="mono">${fmtNum(t.shares, 0)}</td>
          <td class="mono">${t.hold_days}天</td>
          <td class="mono ${pctClass(t.pnl)}">${fmtNum(t.pnl, 0)}</td>
          <td class="mono ${pctClass(t.pnl_pct)}">${fmtPct(t.pnl_pct)}</td>
          <td class="muted">${escapeHtml(t.reason)}</td>
        </tr>`
      )
      .join("")}</tbody></table></div>`;
}

function renderResult(d) {
  const stats = d.stats;

  return `
    <div class="card">
      <div class="card-title">
        <h3>回测结果</h3>
        <span class="sub">${escapeHtml(d.name)} ${d.code} · ${d.range.start} ~ ${d.range.end} · ${escapeHtml(d.strategy)}</span>
      </div>
      ${d.warnings.length ? `<div class="risk-list mb10">${d.warnings
        .map((w) => `<div class="risk-item"><i class="risk-dot medium"></i><div>${escapeHtml(w)}</div></div>`)
        .join("")}</div>` : ""}
      ${metricsHTML(d.metrics)}
      <div class="grid grid-2 mt16">
        <div>
          <div class="muted small mb10">资金曲线（初始 ${fmtNum(d.capital, 0)} 元）</div>
          <div id="eqChart" class="chart-md"></div>
        </div>
        <div>
          <div class="muted small mb10">回撤曲线</div>
          <div id="ddChart" class="chart-md"></div>
        </div>
      </div>
    </div>

    <div class="card mt16">
      <div class="card-title"><h3>风险与归因</h3><span class="sub">尾部风险 · 分布特征 · 基准对比</span></div>
      <div class="grid grid-4" style="gap:8px">
        ${[
          ["Beta", stats.beta ?? "--"],
          ["基准收益", stats.benchmark_return ?? "--"],
          ["年化超额", stats.excess_annual ?? "--"],
          ["VaR 95%", stats.var95],
          ["CVaR 95%", stats.cvar95],
          ["极端下跌日", stats.extreme_days],
          ["偏度", stats.skew],
          ["峰度", stats.kurtosis],
        ]
          .map(
            ([k, v]) => `<div class="kv" style="border:1px solid var(--border);border-radius:8px;padding:8px 10px">
              <span>${k}</span><b>${v}</b></div>`
          )
          .join("")}
      </div>
    </div>

    <div class="card mt16">
      <div class="card-title"><h3>交易明细</h3><span class="sub">共 ${d.trade_count} 笔（展示最近 80 笔）</span></div>
      ${tradesHTML(d.trades)}
    </div>`;
}

function drawCharts(d) {
  const dates = d.equity.map((r) => r.date);
  const eq = d.equity.map((r) => r.strategy);
  const bench = d.equity.map((r) => r.benchmark);
  const eqChart = initChart("eqChart");
  eqChart?.setOption({
    backgroundColor: "transparent",
    animation: false,
    tooltip: baseTooltip(),
    legend: { top: 0, right: 0, itemWidth: 12, itemHeight: 7, textStyle: { color: palette.text, fontSize: 10.5 } },
    grid: { left: 58, right: 14, top: 28, bottom: 22 },
    xAxis: {
      type: "category",
      data: dates,
      boundaryGap: false,
      axisLabel: { ...axisLabelStyle(), formatter: (v) => String(v).slice(2) },
      axisLine: { lineStyle: { color: palette.axis } },
      axisTick: { show: false },
    },
    yAxis: {
      scale: true,
      axisLabel: { ...axisLabelStyle(), formatter: (v) => (v >= 10000 ? (v / 10000).toFixed(0) + "万" : v) },
      splitLine: splitLineStyle(),
      axisLine: { show: false },
    },
    series: [
      {
        name: "策略",
        type: "line",
        data: eq,
        symbol: "none",
        lineStyle: { color: palette.blue, width: 1.6 },
        areaStyle: {
          color: {
            type: "linear", x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [{ offset: 0, color: "rgba(77,141,255,.28)" }, { offset: 1, color: "rgba(77,141,255,0)" }],
          },
        },
      },
      { name: "沪深300", type: "line", data: bench, symbol: "none", lineStyle: { color: "#64748b", width: 1, type: "dashed" } },
    ],
  });

  let peak = -Infinity;
  const dd = eq.map((v) => {
    peak = Math.max(peak, v);
    return Number(((v / peak - 1) * 100).toFixed(2));
  });
  const ddChart = initChart("ddChart");
  ddChart?.setOption({
    backgroundColor: "transparent",
    animation: false,
    tooltip: baseTooltip({ valueFormatter: (v) => `${v}%` }),
    grid: { left: 48, right: 14, top: 16, bottom: 22 },
    xAxis: {
      type: "category",
      data: dates,
      boundaryGap: false,
      axisLabel: { ...axisLabelStyle(), formatter: (v) => String(v).slice(2) },
      axisLine: { lineStyle: { color: palette.axis } },
      axisTick: { show: false },
    },
    yAxis: {
      max: 0,
      axisLabel: { ...axisLabelStyle(), formatter: "{value}%" },
      splitLine: splitLineStyle(),
      axisLine: { show: false },
    },
    series: [
      {
        name: "回撤",
        type: "line",
        data: dd,
        symbol: "none",
        lineStyle: { color: palette.green, width: 1.2 },
        areaStyle: {
          color: {
            type: "linear", x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [{ offset: 0, color: "rgba(22,199,132,.05)" }, { offset: 1, color: "rgba(22,199,132,.3)" }],
          },
        },
      },
    ],
  });
}

function bindForm(el) {
  const sel = el.querySelector("#btStrategy");
  const desc = el.querySelector("#btDesc");
  const params = el.querySelector("#btParams");
  const sync = () => {
    const s = strategies.find((x) => x.id === sel.value);
    currentStrategy = sel.value;
    desc.textContent = s?.desc || "";
    params.innerHTML = paramsHTML(s);
  };
  sel?.addEventListener("change", sync);
  sync();

  el.querySelector("#btRun")?.addEventListener("click", async () => {
    const btn = el.querySelector("#btRun");
    const out = el.querySelector("#btResult");
    const payload = {
      code: el.querySelector("#btCode").value.trim(),
      strategy: sel.value,
      params: readParams(params),
      start: el.querySelector("#btStart").value,
      end: el.querySelector("#btEnd").value,
      capital: Number(el.querySelector("#btCapital").value) || 100000,
      commission: Number(el.querySelector("#btCommission").value || 2.5) / 10000,
      slippage_bp: Number(el.querySelector("#btSlip").value || 3),
    };
    if (!/^\d{6}$/.test(payload.code)) return toast("请输入 6 位股票代码", "err");
    btn.disabled = true;
    btn.textContent = "回测中…";
    out.innerHTML = loadingHTML("正在逐日撮合，计算成本与绩效…");
    try {
      const d = await api("/api/backtest", { method: "POST", body: payload });
      out.innerHTML = renderResult(d);
      drawCharts(d);
      toast(`回测完成：${d.trade_count} 笔交易`);
    } catch (e) {
      out.innerHTML = `<div class="card"><div class="empty">${escapeHtml(e.message)}</div></div>`;
      toast(e.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "开始回测";
    }
  });
}

export async function render(el) {
  el.innerHTML = `
    <div class="page-head">
      <div><h1>回测实验室</h1><p>真实交易成本 · 涨跌停/停牌约束 · T+1 · 绩效与稳健性</p></div>
    </div>
    <div class="bt-layout">
      <div class="card">
        <div class="card-title"><h3>参数配置</h3><span class="sub">A股规则</span></div>
        <div class="form-row">
          <label class="field">股票代码<input id="btCode" class="input" value="600000" placeholder="600000"></label>
          <label class="field">策略模板<select id="btStrategy" class="select"></select></label>
          <div class="strategy-desc" id="btDesc"></div>
          <div id="btParams" class="form-row" style="grid-template-columns:1fr 1fr"></div>
          <div class="form-row" style="grid-template-columns:1fr 1fr">
            <label class="field">开始日期<input id="btStart" class="input" type="date" value="${yearAgo()}"></label>
            <label class="field">结束日期<input id="btEnd" class="input" type="date" value="${today()}"></label>
          </div>
          <label class="field">初始资金（元）<input id="btCapital" class="input" type="number" value="100000" min="10000" step="10000"></label>
          <div class="form-row" style="grid-template-columns:1fr 1fr">
            <label class="field">佣金（万分之）<input id="btCommission" class="input" type="number" value="2.5" step="0.1" min="0"></label>
            <label class="field">滑点（bp）<input id="btSlip" class="input" type="number" value="3" step="1" min="0"></label>
          </div>
          <button class="btn" id="btRun" style="height:40px">开始回测</button>
          <div class="muted small">佣金最低 5 元；卖出印花税 0.05%（2023-08-28 后）；过户费 0.002%。</div>
        </div>
      </div>
      <div id="btResult">
        <div class="card"><div class="empty" style="padding:80px 20px">
          <div style="font-size:15px;color:#9dabc4;margin-bottom:6px">选择策略并点击「开始回测」</div>
          系统会按 T+1 与真实费用逐日撮合，输出资金曲线、最大回撤、夏普、交易明细与尾部风险。
        </div></div>
      </div>
    </div>`;

  try {
    const d = await api("/api/strategies");
    strategies = d.items;
    const sel = el.querySelector("#btStrategy");
    sel.innerHTML = strategies.map((s) => `<option value="${s.id}">${s.name}</option>`).join("");
  } catch (e) {
    toast("策略列表加载失败", "err");
  }
  bindForm(el);
}
