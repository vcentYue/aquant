import { api, $, debounce, toast } from "./utils.js";
import { disposeCharts } from "./charts.js";
import * as overviewPage from "./pages/overview.js";
import * as limitTrackingPage from "./pages/limit-tracking.js";
import * as stockPage from "./pages/stock.js";
import * as backtestPage from "./pages/backtest.js";
import * as screenPage from "./pages/screen.js";
import * as newsPage from "./pages/news.js";
import * as timePage from "./pages/time.js";
import * as docsPage from "./pages/docs.js";

const routes = {
  overview: overviewPage,
  limitTracking: limitTrackingPage,
  stock: stockPage,
  backtest: backtestPage,
  screen: screenPage,
  news: newsPage,
  time: timePage,
  docs: docsPage,
};

const titles = {
  overview: "市场总览",
  limitTracking: "涨停追踪",
  stock: "个股分析",
  backtest: "回测实验室",
  screen: "多因子选股",
  news: "新闻事件",
  time: "时间校准",
  docs: "Skill 文档库",
};

let current = null;

function parseHash() {
  const raw = (location.hash || "#/overview").replace(/^#\/?/, "");
  // 涨停追踪使用二级路径 /market/limit-tracking
  if (raw === "market/limit-tracking") return { name: "limitTracking", params: [] };
  const [name, ...rest] = raw.split("/");
  return { name: routes[name] ? name : "overview", params: rest };
}

async function render(force = false) {
  const { name, params } = parseHash();
  current = name;
  document.querySelectorAll(".nav-item").forEach((a) => {
    a.classList.toggle("active", a.dataset.route === name);
  });
  document.title = `${titles[name]} · ASQ 量化投研`;
  disposeCharts();
  const view = document.getElementById("view");
  view.scrollTop = 0;
  try {
    await routes[name].render(view, params, force);
  } catch (e) {
    console.error(e);
    view.innerHTML = `<div class="card"><div class="empty">页面加载失败：${e.message || e}<br><br><button class="btn ghost sm" onclick="location.reload()">重新加载</button></div></div>`;
    toast(e.message || "页面加载失败", "err");
  }
}

/* ---------------- 全局搜索 ---------------- */
function setupSearch() {
  const input = document.getElementById("globalSearch");
  const drop = document.getElementById("searchDrop");
  if (!input || !drop) return;

  const run = debounce(async () => {
    const q = input.value.trim();
    if (!q) {
      drop.classList.remove("show");
      return;
    }
    try {
      const d = await api(`/api/search?q=${encodeURIComponent(q)}`);
      if (!d.items.length) {
        drop.innerHTML = `<div class="sd-empty">未找到匹配标的</div>`;
      } else {
        drop.innerHTML = d.items
          .map(
            (it) => `<div class="sd-item" data-code="${it.code}">
              <span>${it.name} <span class="code">${it.code}</span></span>
              <span class="muted small">${it.type}</span>
            </div>`
          )
          .join("");
      }
      drop.classList.add("show");
    } catch (e) {
      drop.innerHTML = `<div class="sd-empty">搜索失败：${e.message}</div>`;
      drop.classList.add("show");
    }
  }, 260);

  input.addEventListener("input", run);
  input.addEventListener("focus", () => input.value.trim() && run());
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const q = input.value.trim();
    if (!q) return;
    const first = drop.querySelector(".sd-item");
    if (first) {
      location.hash = `#/stock/${first.dataset.code}`;
    } else if (/^\d{6}$/.test(q)) {
      location.hash = `#/stock/${q}`;
    }
    drop.classList.remove("show");
    input.blur();
  });
  drop.addEventListener("click", (e) => {
    const item = e.target.closest(".sd-item");
    if (item) {
      location.hash = `#/stock/${item.dataset.code}`;
      drop.classList.remove("show");
      input.value = "";
    }
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".search-wrap")) drop.classList.remove("show");
  });
}

/* ---------------- 数据源状态 ---------------- */
async function pollStatus() {
  const pill = document.getElementById("sourcePill");
  if (!pill) return;
  try {
    const s = await api("/api/status");
    const online = s.online;
    pill.className = `source-pill ${online ? "online" : "sample"}`;
    pill.querySelector("span").textContent = online ? "在线 · AKShare" : "离线 · 示例数据";
    pill.title = `数据目录：${s.data_dir}`;
  } catch (e) {
    pill.className = "source-pill";
    pill.querySelector("span").textContent = "数据源异常";
  }
}

function setupClock() {
  const el = document.getElementById("clock");
  const tick = () => {
    const now = new Date().toLocaleString("zh-CN", {
      timeZone: "Asia/Shanghai",
      hour12: false,
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
    if (el) el.textContent = now.replace(/\//g, "-");
  };
  tick();
  setInterval(tick, 1000);
}

window.addEventListener("hashchange", () => render(false));
window.addEventListener("DOMContentLoaded", () => {
  setupSearch();
  setupClock();
  pollStatus();
  setInterval(pollStatus, 60000);
  document.getElementById("refreshBtn")?.addEventListener("click", () => {
    render(true);
    toast("正在刷新当前页面数据…");
  });
  if (!location.hash) location.hash = "#/overview";
  render();
});
