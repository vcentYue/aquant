import { api, fmtNum, escapeHtml, loadingHTML, toast } from "../utils.js";
import { initChart, baseTooltip, axisLabelStyle, palette } from "../charts.js";

let allItems = [];
let summary = null;
let sentimentFilter = "";
let cache = null; // { code, d, ad } 上次加载的数据，用于再次进入页面时直出

function newsHTML(items) {
  if (!items.length) return `<div class="empty">没有匹配的快讯</div>`;
  return items
    .map((n) => {
      const cls = n.sentiment === "利好" ? "up" : n.sentiment === "利空" ? "down" : "";
      const sentiTag =
        n.sentiment === "利好"
          ? '<span class="tag buy">利好</span>'
          : n.sentiment === "利空"
          ? '<span class="tag sell">利空</span>'
          : '<span class="tag info">中性</span>';
      const codes = (n.related_codes || [])
        .slice(0, 3)
        .map((c) => `<a href="#/stock/${c}" class="mono" style="color:#8ab4ff">${c}</a>`)
        .join(" ");
      const title = escapeHtml(n.title);
      return `<div class="news-item">
        <div class="top">
          ${sentiTag}
          <span class="tag low">${escapeHtml(n.event || "其他")}</span>
          ${codes ? `<span class="rel">${codes}${n.related_names?.length ? " · " + escapeHtml(n.related_names.join("/")) : ""}</span>` : ""}
          <span class="tm">${escapeHtml(n.time || "")}</span>
        </div>
        <a ${n.url ? `href="${n.url}" target="_blank" rel="noopener"` : ""}><h4 class="${cls}">${title}</h4></a>
        <p>${escapeHtml(n.summary || "")}</p>
      </div>`;
    })
    .join("");
}

function annHTML(items) {
  if (!items.length) return `<div class="empty">暂无公告</div>`;
  return items
    .slice(0, 12)
    .map(
      (a) => `<div class="signal-item" style="display:block">
        <div class="txt" style="margin-bottom:3px">${a.url ? `<a href="${a.url}" target="_blank" rel="noopener">${escapeHtml(a.title)}</a>` : escapeHtml(a.title)}</div>
        <div class="dt">${(a.time || "").slice(0, 10)} · ${escapeHtml(a.column || a.event || "")}${a.codes?.length ? " · " + a.codes.slice(0, 2).join(",") : ""}</div>
      </div>`
    )
    .join("");
}

function drawSummary(items) {
  const s = summary || { sentiment: {}, events: [] };
  const donut = initChart("newsDonut");
  donut?.setOption({
    backgroundColor: "transparent",
    tooltip: baseTooltip({ trigger: "item", formatter: "{b}：{c} 条（{d}%）" }),
    legend: { bottom: 0, itemWidth: 8, itemHeight: 8, textStyle: { color: palette.text, fontSize: 10.5 } },
    series: [
      {
        type: "pie",
        radius: ["48%", "72%"],
        center: ["50%", "44%"],
        label: { show: false },
        itemStyle: { borderColor: "#0b1220", borderWidth: 2 },
        data: [
          { name: "利好", value: s.sentiment["利好"] || 0, itemStyle: { color: palette.red } },
          { name: "中性", value: s.sentiment["中性"] || 0, itemStyle: { color: "#41567a" } },
          { name: "利空", value: s.sentiment["利空"] || 0, itemStyle: { color: palette.green } },
        ],
      },
    ],
  });

  const events = (s.events || []).slice(0, 6);
  const bar = initChart("newsEvents");
  bar?.setOption({
    backgroundColor: "transparent",
    tooltip: baseTooltip({ trigger: "axis", axisPointer: { type: "shadow" } }),
    grid: { left: 54, right: 18, top: 8, bottom: 18 },
    xAxis: {
      type: "value",
      axisLabel: axisLabelStyle(),
      splitLine: { lineStyle: { color: "rgba(38,58,90,.5)", type: "dashed" } },
    },
    yAxis: {
      type: "category",
      data: events.map((e) => e.event).reverse(),
      axisLabel: axisLabelStyle(),
      axisLine: { lineStyle: { color: palette.axis } },
      axisTick: { show: false },
    },
    series: [
      {
        type: "bar",
        data: events.map((e) => e.count).reverse(),
        barWidth: 9,
        itemStyle: {
          borderRadius: [0, 4, 4, 0],
          color: {
            type: "linear", x: 0, y: 0, x2: 1, y2: 0,
            colorStops: [{ offset: 0, color: "#2f6fe0" }, { offset: 1, color: "#35d0d8" }],
          },
        },
        label: { show: true, position: "right", color: palette.text, fontSize: 10 },
      },
    ],
  });
  void items;
}

function applyFilter() {
  const listEl = document.getElementById("newsList");
  const cntEl = document.getElementById("newsCount");
  if (!listEl || !cntEl) return;
  const list = sentimentFilter ? allItems.filter((i) => i.sentiment === sentimentFilter) : allItems;
  listEl.innerHTML = newsHTML(list);
  cntEl.textContent = `${list.length} 条`;
}

function paint(d, ad) {
  allItems = d.items;
  summary = d.summary;
  applyFilter();
  drawSummary(allItems);
  const annEl = document.getElementById("annList");
  if (annEl) annEl.innerHTML = annHTML(ad.items);
}

export async function render(el, params, force) {
  el.innerHTML = `
    <div class="page-head">
      <div><h1>新闻事件</h1><p>7×24 快讯 · 情感判定 · 事件分类 · 公告速览</p></div>
      <div class="head-actions">
        <input id="newsCode" class="input" style="width:150px" placeholder="按股票代码过滤" value="${escapeHtml(cache?.code || "")}">
        <button class="btn ghost sm" id="newsCodeBtn">筛选</button>
        <button class="btn ghost sm" id="newsRefresh">刷新</button>
      </div>
    </div>
    <div class="news-layout">
      <div class="card">
        <div class="card-title">
          <h3>市场快讯</h3>
          <div class="tabs">
            ${[["", "全部"], ["利好", "利好"], ["利空", "利空"], ["中性", "中性"]]
              .map(([v, t]) => `<span class="tab ${sentimentFilter === v ? "active" : ""}" data-senti="${v}">${t}</span>`)
              .join("")}
          </div>
        </div>
        <div class="muted small mb10" id="newsCount"></div>
        <div id="newsList">${loadingHTML("正在获取财经快讯…")}</div>
      </div>
      <div>
        <div class="card">
          <div class="card-title"><h3>情感分布</h3><span class="sub">规则判定</span></div>
          <div id="newsDonut" class="chart-sm" style="height:170px"></div>
        </div>
        <div class="card mt16">
          <div class="card-title"><h3>事件类型</h3><span class="sub">Top 6</span></div>
          <div id="newsEvents" class="chart-sm" style="height:190px"></div>
        </div>
        <div class="card mt16">
          <div class="card-title"><h3>公告速览</h3><span class="sub">最新披露</span></div>
          <div id="annList">${loadingHTML("加载公告…")}</div>
        </div>
      </div>
    </div>`;

  const load = async (code = "", refresh = false) => {
    // 非刷新且同代码时直出上次内容，不重复请求
    if (!refresh && cache && cache.code === code) {
      paint(cache.d, cache.ad);
      return;
    }
    const listEl = document.getElementById("newsList");
    const annEl = document.getElementById("annList");
    const prevAd = cache && cache.code === code ? cache.ad : null;
    const q = code ? `&code=${encodeURIComponent(code)}` : "";
    const fq = refresh ? "&refresh=1" : "";
    listEl.innerHTML = loadingHTML("正在获取财经快讯…");
    annEl.innerHTML = loadingHTML("加载公告…");
    let d;
    try {
      d = await api(`/api/news?limit=60${q}${fq}`);
    } catch (e) {
      listEl.innerHTML = `<div class="empty">${escapeHtml(e.message)}</div>`;
      annEl.innerHTML = annHTML(prevAd?.items || []);
      toast(e.message, "err");
      return;
    }
    // 快讯先渲染，公告单独加载，互不阻塞
    allItems = d.items;
    summary = d.summary;
    applyFilter();
    drawSummary(allItems);
    let ad = prevAd || { items: [] };
    try {
      ad = await api(`/api/announcements?limit=20${q}${fq}`);
      annEl.innerHTML = annHTML(ad.items);
    } catch (e) {
      annEl.innerHTML = `<div class="empty">公告加载失败：${escapeHtml(e.message)}</div>`;
    }
    cache = { code, d, ad };
  };

  el.querySelectorAll("[data-senti]").forEach((tab) =>
    tab.addEventListener("click", () => {
      el.querySelectorAll("[data-senti]").forEach((t) => t.classList.toggle("active", t === tab));
      sentimentFilter = tab.dataset.senti;
      applyFilter();
    })
  );
  const codeInput = el.querySelector("#newsCode");
  const doFilter = () => {
    const v = codeInput.value.trim();
    load(v);
  };
  el.querySelector("#newsCodeBtn").addEventListener("click", doFilter);
  el.querySelector("#newsRefresh").addEventListener("click", () => load(codeInput.value.trim(), true));
  codeInput.addEventListener("keydown", (e) => e.key === "Enter" && doFilter());

  await load(cache?.code || "", !!force);
}
