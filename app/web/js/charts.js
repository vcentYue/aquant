const live = new Set();

export const palette = {
  blue: "#4d8dff",
  cyan: "#35d0d8",
  purple: "#a78bfa",
  gold: "#f0b90b",
  red: "#ff5a5f",
  green: "#16c784",
  text: "#9dabc4",
  grid: "rgba(38,58,90,.55)",
  axis: "#22314d",
};

export function initChart(target) {
  const el = typeof target === "string" ? document.getElementById(target) : target;
  if (!el) return null;
  const old = echarts.getInstanceByDom(el);
  if (old) old.dispose();
  const c = echarts.init(el, null, { renderer: "canvas" });
  live.add(c);
  if (window.ResizeObserver) {
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el);
    c.__ro = ro;
  }
  return c;
}

export function disposeCharts() {
  live.forEach((c) => {
    if (c.__ro) c.__ro.disconnect();
    c.dispose();
  });
  live.clear();
}

export function baseTooltip(extra = {}) {
  return {
    trigger: "axis",
    axisPointer: { type: "cross", lineStyle: { color: "#3a527a" } },
    backgroundColor: "rgba(10,17,29,.96)",
    borderColor: "#263a5a",
    borderWidth: 1,
    textStyle: { color: "#e8eef9", fontSize: 11.5 },
    extraCssText: "box-shadow:0 10px 30px rgba(0,0,0,.45);border-radius:8px;",
    ...extra,
  };
}

export function axisLabelStyle() {
  return { color: palette.text, fontSize: 10.5 };
}

export function splitLineStyle() {
  return { lineStyle: { color: palette.grid, type: "dashed" } };
}
