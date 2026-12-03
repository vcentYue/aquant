import { api, escapeHtml, fmtNum, loadingHTML, debounce, toast } from "../utils.js";

let cache = null;

function groupHTML(items, activeId) {
  const groups = {};
  items.forEach((it) => {
    (groups[it.category] = groups[it.category] || []).push(it);
  });
  return Object.entries(groups)
    .map(
      ([cat, list]) => `<div class="doc-cat">${escapeHtml(cat)} · ${list.length}</div>
        ${list
          .map(
            (it) => `<a class="doc-link ${it.id === activeId ? "active" : ""}" href="#/docs/${it.id}" title="${escapeHtml(it.title)}">
              ${it.id.toString().padStart(2, "0")}. ${escapeHtml(it.title)}
            </a>`
          )
          .join("")}`
    )
    .join("");
}

function renderMarkdown(md) {
  const clean = String(md || "")
    .replace(/<script[\s\S]*?<\/script>/gi, "")
    .replace(/\son\w+\s*=\s*"[^"]*"/gi, "")
    .replace(/\son\w+\s*=\s*'[^']*'/gi, "");
  if (window.marked) {
    marked.setOptions({ gfm: true, breaks: false });
    return marked.parse(clean);
  }
  return `<pre>${escapeHtml(clean)}</pre>`;
}

async function openDoc(el, id) {
  const pane = el.querySelector("#docPane");
  pane.innerHTML = loadingHTML("正在载入文档…");
  try {
    const d = await api(`/api/docs/${id}`);
    const html = renderMarkdown(d.content);
    pane.innerHTML = `
      <div class="card">
        <div class="doc-meta">
          <span class="tag low">${escapeHtml(d.category)}</span>
          <span>${fmtNum(d.chars, 0)} 字符</span>
          <span>约 ${d.read_minutes} 分钟</span>
          <span>topic ${d.topic_id}</span>
          <span>${escapeHtml(d.created)}</span>
          <a href="${d.url}" target="_blank" rel="noopener" style="color:#8ab4ff;margin-left:auto">论坛原文 →</a>
        </div>
        <div class="prose" id="docProse">${html}</div>
      </div>`;
    const prose = pane.querySelector("#docProse");
    prose.querySelectorAll("a").forEach((a) => {
      if (/^https?:/.test(a.getAttribute("href") || "")) {
        a.target = "_blank";
        a.rel = "noopener";
      }
    });
    const headings = Array.from(prose.querySelectorAll("h2"));
    if (headings.length > 1) {
      const toc = document.createElement("div");
      toc.className = "card pad-sm";
      toc.style.marginBottom = "16px";
      toc.innerHTML = `<div class="muted small mb10">目录</div><div class="tabs">${headings
        .map((h, i) => {
          const anchor = `doc-h-${i}`;
          h.id = anchor;
          return `<span class="tab" data-anchor="${anchor}">${escapeHtml(h.textContent.slice(0, 22))}</span>`;
        })
        .join("")}</div>`;
      pane.insertBefore(toc, pane.firstChild);
      toc.querySelectorAll("[data-anchor]").forEach((b) =>
        b.addEventListener("click", () => {
          document.getElementById(b.dataset.anchor)?.scrollIntoView({ behavior: "smooth", block: "start" });
        })
      );
    }
    const list = el.querySelector("#docList");
    list?.querySelectorAll(".doc-link").forEach((a) => {
      a.classList.toggle("active", a.getAttribute("href") === `#/docs/${d.id}`);
    });
    const idx = cache.items.findIndex((x) => x.id === d.id);
    const prev = cache.items[idx - 1];
    const next = cache.items[idx + 1];
    const nav = document.createElement("div");
    nav.className = "card mt16";
    nav.innerHTML = `<div style="display:flex;justify-content:space-between;gap:12px">
      ${prev ? `<a class="btn ghost sm" href="#/docs/${prev.id}">← ${escapeHtml(prev.title)}</a>` : "<span></span>"}
      ${next ? `<a class="btn ghost sm" href="#/docs/${next.id}">${escapeHtml(next.title)} →</a>` : "<span></span>"}
    </div>`;
    pane.appendChild(nav);
  } catch (e) {
    pane.innerHTML = `<div class="card"><div class="empty">${escapeHtml(e.message)}</div></div>`;
    toast(e.message, "err");
  }
}

export async function render(el, params) {
  const active = params[0] ? Number(params[0]) : 1;
  el.innerHTML = `
    <div class="page-head">
      <div><h1>Skill 文档库</h1><p>社区「A股量化投研一条龙」主 Skill 与 27 套配套原文，可全文检索</p></div>
      <div class="head-actions">
        <input id="docSearch" class="input" style="width:230px" placeholder="搜索文档标题 / 内容">
      </div>
    </div>
    <div class="docs-layout">
      <div class="card doc-side">
        <div id="docList">${loadingHTML("加载文档索引…")}</div>
      </div>
      <div id="docPane"></div>
    </div>`;

  if (!cache) cache = await api("/api/docs");
  el.querySelector("#docList").innerHTML = groupHTML(cache.items, active);
  await openDoc(el, active);

  const search = el.querySelector("#docSearch");
  const run = debounce(async () => {
    const q = search.value.trim();
    const list = el.querySelector("#docList");
    if (!q) {
      list.innerHTML = groupHTML(cache.items, active);
      return;
    }
    const d = await api(`/api/docs-search?q=${encodeURIComponent(q)}`);
    list.innerHTML = d.items.length
      ? `<div class="doc-cat">搜索结果 · ${d.items.length}</div>` +
        d.items
          .map(
            (it) => `<a class="doc-link" href="#/docs/${it.id}">
              <b style="display:block;color:#c9d8ef">${escapeHtml(it.title)}</b>
              <span class="muted" style="font-size:11px">${escapeHtml(it.snippet || "")}</span>
            </a>`
          )
          .join("")
      : `<div class="empty">没有匹配的文档</div>`;
  }, 300);
  search.addEventListener("input", run);
}
