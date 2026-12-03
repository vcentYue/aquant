import { api, fmtNum, fmtPct, pctClass, escapeHtml, loadingHTML } from "../utils.js";

function gauge(score, label) {
  const color = score >= 70 ? "#ff5a5f" : score <= 35 ? "#16c784" : "#4d8dff";
  return `<div class="gauge" style="--p:${score};--c:${color}">
      <div class="gauge-inner">
        <div class="gv">${score}</div>
        <div class="gl">${escapeHtml(label)}</div>
      </div>
    </div>`;
}

function indexCards(list) {
  return list
    .map(
      (i) => `<div class="index-card">
        <div class="nm">${escapeHtml(i.name)}<span>${i.code}</span></div>
        <div class="val ${pctClass(i.pct)}">${fmtNum(i.price, 2)}</div>
        <div class="pct ${pctClass(i.pct)}">${fmtPct(i.pct)}</div>
      </div>`
    )
    .join("");
}

function industryRows(items) {
  if (!items?.length) return `<div class="empty">暂无行业数据</div>`;
  const max = Math.max(...items.map((i) => Math.abs(i.avg_pct)), 1);
  return items
    .map((i) => {
      const w = Math.max(4, (Math.abs(i.avg_pct) / max) * 100);
      const color = i.avg_pct >= 0 ? "linear-gradient(90deg,#ff5a5f,#ff9a6a)" : "linear-gradient(90deg,#16c784,#35d0d8)";
      return `<div class="ind-row">
        <div class="nm" title="${escapeHtml(i.industry)}">${escapeHtml(i.industry)}</div>
        <div class="bar"><i style="width:${w}%;background:${color}"></i></div>
        <div class="v ${pctClass(i.avg_pct)}">${fmtPct(i.avg_pct)}</div>
      </div>`;
    })
    .join("");
}

function newsRows(items) {
  if (!items?.length) return `<div class="empty">暂无快讯</div>`;
  return items
    .map(
      (n) => `<div class="item">
        <div class="t">${escapeHtml(n.title)}</div>
        <div class="tm">${(n.time || "").slice(5, 16)}</div>
      </div>`
    )
    .join("");
}

const modules = [
  ["涨停追踪", "涨停 / 炸板 / 连板梯队追踪", "#/market/limit-tracking"],
  ["个股分析", "10 类技术指标 + 趋势画像 + 风险面板", "#/stock"],
  ["回测实验室", "真实成本、涨跌停与 T+1 约束", "#/backtest"],
  ["多因子选股", "动量 / 估值 / 流动性 / 资金流打分", "#/screen"],
  ["新闻事件", "利好利空判定与事件分类", "#/news"],
  ["时间校准", "多格式解析与五大时区换算", "#/time"],
  ["Skill 文档库", "28 篇社区技能原文可检索", "#/docs"],
];

let cache = null;

function paint(el, d) {
  const b = d.breadth;
  const total = b.up + b.down + (b.flat || 0) || 1;
  const upPct = (b.up / total) * 100;
  const flatPct = ((b.flat || 0) / total) * 100;
  const downPct = (b.down / total) * 100;
  const risk = d.risk;
  const riskLevel = risk.score >= 70 ? "偏热" : risk.score <= 35 ? "偏冷" : "中性";

  el.innerHTML = `
    <div class="page-head">
      <div><h1>市场总览</h1><p>实时行情 · 涨跌分布 · 行业热度 · 风险面板</p></div>
      <div class="head-actions">
        <span class="muted small">全市场样本 ${fmtNum(d.market_count, 0)} 只 · 更新 ${escapeHtml((d.market_updated || "").slice(11, 19))}</span>
        ${d.market_source === "sample" ? '<span class="tag medium">离线示例</span>' : '<span class="tag ok">实时</span>'}
      </div>
    </div>

    <div class="index-grid">${indexCards(d.indices)}</div>

    <div class="grid overview-three mt16">
      <div class="card">
        <div class="card-title"><h3>市场温度</h3><span class="sub">沪深300 波动 · 涨跌比 · 跌停数</span></div>
        <div class="temp-wrap">
          ${gauge(risk.score, riskLevel)}
          <div class="temp-info">
            <div class="temp-score ${risk.score >= 70 ? "up" : risk.score <= 35 ? "down" : ""}">${risk.score}<span class="muted" style="font-size:12px">/100</span></div>
            <div class="lbl">趋势判断：<b>${escapeHtml(risk.trend)}</b> · 年化波动 ${(risk.vol20 * 100).toFixed(1)}%</div>
            <div class="breadth-bar">
              <i class="u" style="width:${upPct}%"></i>
              <i class="f" style="width:${flatPct}%"></i>
              <i class="d" style="width:${downPct}%"></i>
            </div>
            <div class="breadth-nums">
              <span class="up">上涨 ${b.up}</span>
              <span>平盘 ${b.flat || 0}</span>
              <span class="down">下跌 ${b.down}</span>
            </div>
            <div class="breadth-nums" style="margin-top:4px">
              <span class="up">涨停 ${b.limit_up}</span>
              <span class="down">跌停 ${b.limit_down}</span>
              <span class="muted">波动分位 ${(risk.vol_percentile * 100).toFixed(0)}%</span>
            </div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-title"><h3>风险面板</h3><span class="sub">系统级提示</span></div>
        <div class="risk-list">
          ${risk.warnings
            .map(
              (w) => `<div class="risk-item"><i class="risk-dot ${w.level}"></i><div>${escapeHtml(w.text)}</div></div>`
            )
            .join("")}
        </div>
        <div class="panel-section" style="margin-top:6px">
          <div class="kv"><span>沪深300 20日均线</span><b>${fmtNum(risk.ma20, 2)}</b></div>
          <div class="kv"><span>沪深300 60日均线</span><b>${fmtNum(risk.ma60, 2)}</b></div>
          <div class="kv"><span>上涨家数占比</span><b>${(risk.up_ratio * 100).toFixed(1)}%</b></div>
        </div>
      </div>

      <div class="card">
        <div class="card-title"><h3>行业热度</h3><span class="sub">按行业平均涨跌幅</span></div>
        <div class="industries">${industryRows(d.industries)}</div>
        <div class="muted small mt10">数据基于成交额前列 ${fmtNum(d.market_count, 0)} 只样本，仅供参考。</div>
      </div>
    </div>

    <div class="grid grid-2 mt16">
      <div class="card">
        <div class="card-title">
          <h3>热点快讯</h3>
          <a class="sub" href="#/news" style="color:#8ab4ff">查看全部 →</a>
        </div>
        <div class="news-mini">${newsRows(d.news.slice(0, 8))}</div>
      </div>
      <div class="card">
        <div class="card-title"><h3>平台模块</h3><span class="sub">27 套 Skill 能力整合</span></div>
        <div class="modules">
          ${modules
            .map(
              ([t, s, href]) => `<a class="mod-item" href="${href}"><b>${t}</b><span>${s}</span></a>`
            )
            .join("")}
        </div>
        <div class="news-summary mt16">
          <div class="kv"><span>今日快讯情感</span><b>利好 ${d.news_summary.sentiment["利好"] || 0} · 中性 ${d.news_summary.sentiment["中性"] || 0} · 利空 ${d.news_summary.sentiment["利空"] || 0}</b></div>
          <div class="kv"><span>事件预警</span><b>${d.news_summary.alerts.length} 条</b></div>
        </div>
      </div>
    </div>

    <div class="muted small mt16" style="text-align:center;line-height:1.7">
      数据来源：AKShare 开源数据接口（行情/快讯/公告）；断网时自动切换为内置示例数据。本平台仅用于学习研究，不构成任何投资建议。
    </div>`;
}

export async function render(el, params, force) {
  // 再次进入时直接展示上次内容，只有首次进入或点刷新才请求新数据
  if (cache && !force) {
    paint(el, cache);
    return;
  }
  el.innerHTML = `<div class="page-head">
      <div><h1>市场总览</h1><p>实时行情 · 涨跌分布 · 行业热度 · 风险面板</p></div>
    </div>${loadingHTML("正在拉取全市场行情…")}`;
  const d = await api("/api/overview");
  cache = d;
  paint(el, d);
}
