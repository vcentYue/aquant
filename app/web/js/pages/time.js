import { api, escapeHtml, loadingHTML, toast } from "../utils.js";

function zoneHTML(zones) {
  return zones
    .map(
      (z) => `<div class="zone">
        <div class="n">${escapeHtml(z.name)}<span>${escapeHtml(z.zone)}</span></div>
        <div class="v">${escapeHtml(z.datetime)}</div>
        <div class="d">${escapeHtml(z.date)}</div>
      </div>`
    )
    .join("");
}

export async function render(el) {
  const now = new Date().toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).replace(/\//g, "-");

  el.innerHTML = `
    <div class="page-head">
      <div><h1>时间校准</h1><p>时间戳 / ISO / 中式 / Tushare / Yahoo 多格式解析 · 五时区换算 · A股交易时段</p></div>
    </div>
    <div class="card">
      <div class="card-title"><h3>输入时间</h3><span class="sub">自动识别格式</span></div>
      <div style="display:flex;gap:10px;flex-wrap:wrap">
        <input id="timeInput" class="input" style="flex:1;min-width:260px;height:42px" value="${now}" placeholder="如 1795759436、2026-11-27T14:03:56+08:00、20261127">
        <button class="btn" id="timeBtn" style="height:42px;padding:0 22px">转换</button>
      </div>
      <div class="muted small mt10" id="timeHint">支持秒/毫秒/微秒时间戳，ISO 8601、RFC 3339、中式日期、Tushare/东方财富、Yahoo 等格式。</div>
    </div>
    <div id="timeResult" class="mt16">${loadingHTML("正在校准…")}</div>
    <div class="card mt16">
      <div class="card-title"><h3>支持的格式</h3><span class="sub">点击样例直接转换</span></div>
      <div id="fmtList" class="grid grid-3" style="gap:8px"></div>
    </div>`;

  const input = el.querySelector("#timeInput");
  const out = el.querySelector("#timeResult");

  const convert = async (value) => {
    out.innerHTML = loadingHTML("正在校准…");
    try {
      const d = await api("/api/time/convert", { method: "POST", body: { value } });
      const m = d.market;
      out.innerHTML = `
        <div class="time-layout">
          <div class="card">
            <div class="card-title"><h3>时区换算</h3><span class="sub">识别格式：${escapeHtml(d.format)}</span></div>
            <div class="zone-grid">${zoneHTML(d.zones)}</div>
            <div class="kv mt16"><span>Unix 时间戳</span><b>${d.epoch}</b></div>
            <div class="kv"><span>交易日 / 星期</span><b>${d.trading_day} · ${d.weekday}</b></div>
          </div>
          <div class="card">
            <div class="card-title"><h3>A股交易时段</h3><span class="sub">北京时间</span></div>
            <div class="status-card ${m.open ? "open" : "closed"}">
              <div class="st ${m.open ? "up" : ""}">${escapeHtml(m.status)}</div>
              <div class="dt">${escapeHtml(m.detail)}</div>
            </div>
            <div class="panel-section mt16">
              <div class="kv"><span>开盘集合竞价</span><b>09:15 - 09:25</b></div>
              <div class="kv"><span>上午连续竞价</span><b>09:30 - 11:30</b></div>
              <div class="kv"><span>下午连续竞价</span><b>13:00 - 15:00</b></div>
              <div class="kv"><span>盘后固定价格</span><b>15:05 - 15:30</b></div>
            </div>
            <div class="muted small mt10">交易日判断基于周一至周五，未剔除法定节假日。</div>
          </div>
        </div>`;
    } catch (e) {
      out.innerHTML = `<div class="card"><div class="empty">${escapeHtml(e.message)}</div></div>`;
      toast(e.message, "err");
    }
  };

  el.querySelector("#timeBtn").addEventListener("click", () => convert(input.value.trim()));
  input.addEventListener("keydown", (e) => e.key === "Enter" && convert(input.value.trim()));

  try {
    const f = await api("/api/time/formats");
    const box = el.querySelector("#fmtList");
    box.innerHTML = f.items
      .map(
        (it) => `<div class="kv" style="border:1px solid var(--border);border-radius:8px;padding:8px 10px;cursor:pointer" data-sample="${escapeHtml(it.sample)}">
          <span>${escapeHtml(it.label)}</span><b class="mono" style="font-size:11px">${escapeHtml(it.sample)}</b></div>`
      )
      .join("");
    box.querySelectorAll("[data-sample]").forEach((n) =>
      n.addEventListener("click", () => {
        input.value = n.dataset.sample;
        convert(input.value);
      })
    );
  } catch (e) {
    /* ignore */
  }

  await convert(input.value.trim());
}
