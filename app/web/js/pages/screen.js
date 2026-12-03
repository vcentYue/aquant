import { api, fmtNum, fmtPct, pctClass, fmtMoney, escapeHtml, loadingHTML, tagHTML, toast } from "../utils.js";
import { initChart, baseTooltip, palette } from "../charts.js";

const WEIGHTS = [
  ["momentum", "动量", 35],
  ["value", "估值", 20],
  ["liquidity", "流动性", 25],
  ["flow", "资金流", 20],
];

const lockSVG = (locked) =>
  `<svg class="lock-ico ${locked ? "on" : ""}" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
  <rect x="3" y="11" width="18" height="11" rx="2"></rect>
  <path d="${locked ? "M7 11V7a5 5 0 0 1 10 0v4" : "M7 11V7a5 5 0 0 1 9.9-1"}"></path>
</svg>`;

function normalizeWeights(root, changedKey, newValue, oldValues, locked) {
  const keys = WEIGHTS.map((w) => w[0]);
  const changedWasLocked = locked[changedKey];
  // 总和
  const sum = keys.reduce((s, k) => s + (k === changedKey ? newValue : oldValues[k]), 0);
  if (changedWasLocked) {
    // 锁定时拒绝改动，把滑块拉回旧值
    const inp = root.querySelector(`[data-w="${changedKey}"]`);
    if (inp) inp.value = oldValues[changedKey];
    return;
  }
  // 更新被改动的值
  oldValues[changedKey] = newValue;
  // 锁定的总权重（不动）
  const lockedSum = keys.reduce((s, k) => s + (locked[k] ? oldValues[k] : 0), 0);
  // 剩余权重池
  const unlocked = keys.filter((k) => !locked[k]);
  const targetTotal = 100 - lockedSum;
  if (targetTotal <= 0 || unlocked.length === 0) return;

  // 按比例缩放未锁定因子（包括刚改动的那个）
  const unlockedSum = unlocked.reduce((s, k) => s + oldValues[k], 0);
  const scale = targetTotal / unlockedSum;
  unlocked.forEach((k) => {
    oldValues[k] = oldValues[k] * scale;
  });

  // 边界：全部 clamp 到 [0,100]
  keys.forEach((k) => {
    if (!locked[k]) {
      oldValues[k] = Math.max(0, Math.min(100, oldValues[k]));
    }
  });

  // 四舍五入并微调使总和精确 = 100
  keys.forEach((k) => (oldValues[k] = Math.round(oldValues[k])));
  const roundedSum = keys.reduce((s, k) => s + oldValues[k], 0);
  let diff = 100 - roundedSum;
  if (diff !== 0) {
    // 给未锁定里权重最大的加上差额，避免改动太小的
    const cand = unlocked.slice().sort((a, b) => oldValues[b] - oldValues[a]);
    for (const k of cand) {
      const step = diff > 0 ? 1 : -1;
      oldValues[k] += step;
      diff -= step;
      if (diff === 0) break;
    }
  }

  // 写回滑块 & 显示
  keys.forEach((k) => {
    const inp = root.querySelector(`[data-w="${k}"]`);
    const lab = root.querySelector(`[data-v="${k}"]`);
    if (inp) inp.value = oldValues[k];
    if (lab) lab.textContent = `${oldValues[k]}%`;
  });
}

function tableHTML(d) {
  if (!d.candidates.length) return `<div class="empty">当前条件下没有候选股票，请放宽过滤条件</div>`;
  return `<div class="scroll"><table class="tbl">
    <thead><tr>
      <th>#</th><th>标的</th><th>行业</th><th>现价</th><th>涨跌</th><th>换手</th>
      <th>PE</th><th>60日</th><th>主力净流入</th><th>综合评分</th><th>风险标签</th>
    </tr></thead>
    <tbody>${d.candidates
      .map(
        (c, i) => `<tr data-code="${c.code}" style="cursor:pointer">
          <td class="mono muted">${i + 1}</td>
          <td><b>${escapeHtml(c.name)}</b> <span class="code">${c.code}</span></td>
          <td class="muted">${escapeHtml(c.industry)}</td>
          <td class="mono">${fmtNum(c.price, 2)}</td>
          <td class="mono ${pctClass(c.pct)}">${fmtPct(c.pct)}</td>
          <td class="mono">${c.turnover != null ? c.turnover.toFixed(2) + "%" : "--"}</td>
          <td class="mono">${fmtNum(c.pe, 1)}</td>
          <td class="mono ${pctClass(c.momentum_60d)}">${fmtPct(c.momentum_60d)}</td>
          <td class="mono ${pctClass(c.fund_flow_yi)}">${fmtNum(c.fund_flow_yi, 2)}亿</td>
          <td><div class="score-wrap"><div class="score-bar"><i style="width:${c.score}%"></i></div><span class="score-val">${c.score}</span></div></td>
          <td>${tagHTML(c.tags)}</td>
        </tr>`
      )
      .join("")}</tbody></table></div>`;
}

function portfolioHTML(d) {
  if (!d.portfolio.length) return `<div class="empty">暂无组合建议</div>`;
  return `<div class="risk-list">${d.portfolio
    .map(
      (p) => `<div class="kv" style="padding:7px 0;border-bottom:1px dashed rgba(38,58,90,.55)">
        <span>${escapeHtml(p.name)} <span class="mono muted">${p.code}</span></span>
        <b>${(p.weight * 100).toFixed(0)}% · ${p.score}分</b></div>`
    )
    .join("")}</div>
    <div class="muted small mt10">等权建议，单票上限 20%；仅为研究示例，不构成投资建议。</div>`;
}

function drawIndustry(d) {
  const chart = initChart("indChart");
  if (!chart) return;
  chart.setOption({
    backgroundColor: "transparent",
    tooltip: baseTooltip({ trigger: "item", formatter: "{b}<br/>候选 {c} 只（{d}%）" }),
    legend: {
      orient: "vertical",
      right: 4,
      top: "middle",
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { color: palette.text, fontSize: 10.5 },
    },
    series: [
      {
        type: "pie",
        radius: ["46%", "70%"],
        center: ["36%", "50%"],
        avoidLabelOverlap: true,
        itemStyle: { borderColor: "#0b1220", borderWidth: 2 },
        label: { show: false },
        data: d.industry.map((i, idx) => ({
          name: i.industry,
          value: i.count,
          itemStyle: { color: ["#4d8dff", "#35d0d8", "#a78bfa", "#f0b90b", "#ff8a5b", "#16c784", "#5b76a8", "#d084ff", "#3ea6a0", "#c7b06a"][idx % 10] },
        })),
      },
    ],
  });
}

let lastResult = null;
let lastParams = null;

function renderResult(out, d) {
  out.innerHTML = `
    <div class="card">
      <div class="card-title">
        <h3>候选股票清单</h3>
        <span class="sub">有效样本 ${fmtNum(d.count, 0)} · 市场样本 ${fmtNum(d.market_count || 0, 0)} · 更新 ${escapeHtml((d.updated || "").slice(11, 19))}
        ${d.source === "sample" ? '<span class="tag medium" style="margin-left:6px">离线示例</span>' : ""}</span>
      </div>
      ${tableHTML(d)}
    </div>
    <div class="grid grid-2 mt16">
      <div class="card">
        <div class="card-title"><h3>行业分布</h3><span class="sub">Top 10 候选</span></div>
        <div id="indChart" class="chart-sm"></div>
      </div>
      <div class="card">
        <div class="card-title"><h3>组合建议</h3><span class="sub">Top 5 等权</span></div>
        ${portfolioHTML(d)}
      </div>
    </div>`;
  drawIndustry(d);
  out.querySelectorAll("tr[data-code]").forEach((tr) =>
    tr.addEventListener("click", () => (location.hash = `#/stock/${tr.dataset.code}`))
  );
}

async function run(root) {
  const out = root.querySelector("#scResult");
  const btn = root.querySelector("#scRun");
  const weights = {};
  root.querySelectorAll("[data-w]").forEach((inp) => (weights[inp.dataset.w] = Number(inp.value) / 100));
  const filters = {
    exclude_st: root.querySelector("#scST").checked,
    min_turnover: Number(root.querySelector("#scMinTurn").value || 0.5),
    max_turnover: Number(root.querySelector("#scMaxTurn").value || 30),
    max_pe: Number(root.querySelector("#scMaxPE").value || 200),
    min_mcap: Number(root.querySelector("#scMinCap").value || 30),
  };
  const top_n = Number(root.querySelector("#scTopN").value || 20);
  btn.disabled = true;
  btn.textContent = "筛选中…";
  out.innerHTML = loadingHTML("正在对全市场样本做因子打分…");
  try {
    const d = await api("/api/screen", { method: "POST", body: { weights, filters, top_n } });
    lastResult = d;
    lastParams = { weights, filters, top_n };
    renderResult(out, d);
    toast(`筛选完成：${d.count} 只有效样本，输出 ${d.candidates.length} 只候选`);
  } catch (e) {
    out.innerHTML = `<div class="card"><div class="empty">${escapeHtml(e.message)}</div></div>`;
    toast(e.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "运行选股";
  }
}

export async function render(el, params, force) {
  const locked = Object.fromEntries(WEIGHTS.map(([k]) => [k, false]));
  // 有上次结果时，把表单恢复到上次的参数
  const values = Object.fromEntries(
    WEIGHTS.map(([k, , dv]) => [
      k,
      lastParams && lastParams.weights[k] != null ? Math.round(lastParams.weights[k] * 100) : dv,
    ])
  );
  let sumV = WEIGHTS.reduce((s, [k]) => s + values[k], 0);
  if (lastParams && sumV !== 100) {
    values[WEIGHTS[0][0]] += 100 - sumV;
    sumV = 100;
  }
  const f = lastParams ? lastParams.filters : null;
  const topN = lastParams ? lastParams.top_n : 20;

  el.innerHTML = `
    <div class="page-head">
      <div><h1>多因子选股</h1><p>动量 / 估值 / 流动性 / 资金流加权打分 · 风险标注 · 组合建议</p></div>
    </div>
    <div class="screen-layout">
      <div class="card">
        <div class="card-title"><h3>因子权重</h3><span class="sub">自动归一 · 锁定的因子不参与分摊</span></div>
        ${WEIGHTS.map(
          ([k, label]) => `<div class="weight-row">
            <div class="lb">${label}</div>
            <button class="w-lock" data-lock="${k}" title="锁权重（锁定后滑块不动，其他因子自动归一）">${lockSVG(locked[k])}</button>
            <input type="range" min="0" max="100" value="${values[k]}" data-w="${k}">
            <div class="vv" data-v="${k}">${values[k]}%</div>
          </div>`
        ).join("")}
        <div class="weight-total">合计 <b data-total>${sumV}%</b> · 点击锁图标可锁定单个因子权重</div>

        <div class="card-title mt16" style="margin-bottom:10px"><h3>过滤条件</h3></div>
        <div class="form-row" style="grid-template-columns:1fr 1fr;gap:10px">
          <label class="field">换手率下限 %<input id="scMinTurn" class="input" type="number" value="${f ? f.min_turnover : 0.5}" step="0.1"></label>
          <label class="field">换手率上限 %<input id="scMaxTurn" class="input" type="number" value="${f ? f.max_turnover : 30}" step="1"></label>
          <label class="field">PE 上限<input id="scMaxPE" class="input" type="number" value="${f ? f.max_pe : 200}" step="10"></label>
          <label class="field">市值下限 亿<input id="scMinCap" class="input" type="number" value="${f ? f.min_mcap : 30}" step="10"></label>
          <label class="field">输出数量<input id="scTopN" class="input" type="number" value="${topN}" min="5" max="100"></label>
          <label class="field" style="flex-direction:row;align-items:center;gap:8px;padding-top:18px">
            <input id="scST" type="checkbox" ${!f || f.exclude_st ? "checked" : ""} style="accent-color:#4d8dff"><span>排除 ST / 退市</span>
          </label>
        </div>
        <button class="btn mt16" id="scRun" style="width:100%;height:40px">运行选股</button>
        <div class="muted small mt10">样本为成交额前列 1200 只A股；动量取 60 日涨跌幅，估值取 PE/PB 分位，资金流取主力净流入占成交额比。</div>
      </div>
      <div id="scResult"></div>
    </div>`;

  el.querySelectorAll(".w-lock").forEach((btn) => {
    btn.addEventListener("click", () => {
      const k = btn.dataset.lock;
      locked[k] = !locked[k];
      btn.innerHTML = lockSVG(locked[k]);
      btn.classList.toggle("is-locked", locked[k]);
      const inp = el.querySelector(`[data-w="${k}"]`);
      if (inp) inp.classList.toggle("is-locked", locked[k]);
    });
  });

  el.querySelectorAll("[data-w]").forEach((inp) =>
    inp.addEventListener("input", () => {
      const k = inp.dataset.w;
      const next = Number(inp.value);
      const lab = el.querySelector(`[data-v="${k}"]`);
      const totalEl = el.querySelector("[data-total]");
      normalizeWeights(el, k, next, values, locked);
      if (lab) lab.textContent = `${values[k]}%`;
      if (totalEl) {
        const sum = WEIGHTS.reduce((s, [kk]) => s + values[kk], 0);
        totalEl.textContent = `${sum}%`;
      }
    })
  );
  el.querySelector("#scRun").addEventListener("click", () => run(el));
  // 再次进入页面时直接展示上次结果，不重复请求；首次进入或点刷新才跑
  if (lastResult && !force) {
    renderResult(el.querySelector("#scResult"), lastResult);
  } else {
    await run(el);
  }
}
