const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

async function api(path, options = {}) {
  const opt = { ...options };
  if (opt.body && typeof opt.body !== "string") {
    opt.body = JSON.stringify(opt.body);
    opt.headers = { "Content-Type": "application/json", ...(opt.headers || {}) };
  }
  const res = await fetch(path, opt);
  let data;
  try {
    data = await res.json();
  } catch (e) {
    throw new Error(`服务异常（HTTP ${res.status}）`);
  }
  if (!res.ok || (data && data.error)) {
    throw new Error((data && data.error) || `请求失败（HTTP ${res.status}）`);
  }
  return data;
}

const nf = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });

function fmtNum(v, digits = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return "--";
  return Number(v).toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function fmtPct(v, digits = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return "--";
  return `${v > 0 ? "+" : ""}${Number(v).toFixed(digits)}%`;
}

function pctClass(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "flat";
  return v > 0 ? "up" : v < 0 ? "down" : "flat";
}

function fmtMoney(v, digits = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return "--";
  const abs = Math.abs(v);
  if (abs >= 1e12) return `${(v / 1e12).toFixed(digits)}万亿`;
  if (abs >= 1e8) return `${(v / 1e8).toFixed(digits)}亿`;
  if (abs >= 1e4) return `${(v / 1e4).toFixed(digits)}万`;
  return nf.format(v);
}

function fmtHand(v) {
  if (v === null || v === undefined || Number.isNaN(v)) return "--";
  if (Math.abs(v) >= 1e8) return `${(v / 1e8).toFixed(2)}亿手`;
  if (Math.abs(v) >= 1e4) return `${(v / 1e4).toFixed(2)}万手`;
  return `${nf.format(v)}手`;
}

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

let toastTimer = null;
function toast(msg, type = "info") {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.className = `toast show ${type === "err" ? "err" : ""}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.className = "toast"), 3200);
}

function debounce(fn, wait = 220) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), wait);
  };
}

function loadingHTML(text = "数据加载中…") {
  return `<div class="loading"><div class="spinner"></div>${escapeHtml(text)}</div>`;
}

function emptyHTML(text = "暂无数据") {
  return `<div class="empty">${escapeHtml(text)}</div>`;
}

function tagHTML(tags) {
  return (tags || [])
    .map((t) => `<span class="tag ${t.level || "low"}">${escapeHtml(t.text)}</span>`)
    .join(" ");
}

function stockLink(code, name) {
  return `<a href="#/stock/${encodeURIComponent(code)}">${escapeHtml(name || code)}</a>`;
}

function navigate(hash) {
  location.hash = hash;
}

function sourceBadge(source) {
  return source === "sample"
    ? `<span class="tag medium">离线示例</span>`
    : `<span class="tag ok">实时数据</span>`;
}

function fmtDate(d) {
  return d ? String(d).slice(0, 10) : "--";
}

export {
  $, $$, api, nf, fmtNum, fmtPct, pctClass, fmtMoney, fmtHand,
  escapeHtml, toast, debounce, loadingHTML, emptyHTML, tagHTML,
  stockLink, navigate, sourceBadge, fmtDate,
};
