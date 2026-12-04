/* Shared kit: one line-icon set, formatters, growth chart (with hover), share bar. */

/* All icons: 24px grid drawn at 16px (1.5px stroke on screen), round caps and joins, currentColor. One family, no emoji. */
const ICONS = {
  check: '<path d="M5 12.5l4.2 4.2L19 7"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2.5"/><path d="M8 11V8a4 4 0 018 0v3"/>',
  arrowRight: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  arrowLeft: '<path d="M19 12H5M11 6l-6 6 6 6"/>',
  undo: '<path d="M9 14L4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 010 11H11"/>',
  history: '<path d="M3 12a9 9 0 103-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>',
  edit: '<path d="M4 20h4L19 9a2.8 2.8 0 00-4-4L4 16v4z"/><path d="M13.5 6.5l4 4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 8h.01"/>',
  alert: '<path d="M12 3.5l9.5 16.5h-19z"/><path d="M12 10v4"/><path d="M12 17h.01"/>',
  shield: '<path d="M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6z"/><path d="M9 12l2 2 4-4"/>',
  scale: '<path d="M12 4v16M8 20h8M5 8h14"/><path d="M5 8l-2.5 6a3 3 0 005 0z"/><path d="M19 8l-2.5 6a3 3 0 005 0z"/>',
  layers: '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
  sigma: '<path d="M18 5H6l6 7-6 7h12"/>',
  sparkle: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M19 16l.7 1.8 1.8.7-1.8.7L19 21l-.7-1.8-1.8-.7 1.8-.7z"/>',
  chevronDown: '<path d="M6 9l6 6 6-6"/>',
  trendUp: '<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  wallet: '<rect x="3" y="6" width="18" height="14" rx="3"/><path d="M3 10h18"/><path d="M16 15h2"/>',
  refresh: '<path d="M20 11a8 8 0 00-14.9-3.5L3 10"/><path d="M3 4v6h6"/><path d="M4 13a8 8 0 0014.9 3.5L21 14"/><path d="M21 20v-6h-6"/>',
};
function Icon(name, size = 16, cls = "") {
  return `<svg class="ic ${cls}" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;
}
/* The check badge used for answered questions and finished steps. */
const CheckBadge = (size = 24) => `<span class="check-badge" style="width:${size}px;height:${size}px">${Icon("check", Math.round(size * 0.62))}</span>`;

const Fmt = {
  money(v, opts = {}) {
    if (v === null || v === undefined || isNaN(v)) return "–";
    const a = Math.abs(v), sign = v < 0 ? "−" : "";
    if (opts.full) return sign + "$" + Math.round(a).toLocaleString("en-US");
    if (a >= 1e6) return sign + "$" + (a / 1e6).toFixed(a >= 1e7 ? 1 : 2).replace(/\.?0+$/, "") + "M";
    if (a >= 1e4) return sign + "$" + Math.round(a / 1e3) + "k";
    if (a >= 1e3) return sign + "$" + (a / 1e3).toFixed(1).replace(/\.0$/, "") + "k";
    return sign + "$" + Math.round(a);
  },
  pct(v, d = 0) { return v === null || v === undefined || isNaN(v) ? "–" : (v * 100).toFixed(d) + "%"; },
  chanceColor(p, target) {
    if (p === null || p === undefined) return "var(--ink)";
    if (p >= target) return "var(--good)";
    if (p >= target - 0.2) return "var(--warn)";
    return "var(--bad)";
  },
  esc(s) { return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); },
};

/* Asset classes folded into 6 beginner-friendly groups; colour follows the group, never its rank. */
const MIX_GROUPS = [
  ["US stocks", "#1f5c45"], ["International stocks", "#7fa894"], ["Bonds", "#c9983a"],
  ["Cash", "#a5ada8"], ["Real assets", "#b0583a"], ["Other", "#55697a"],
];
function groupMix(mix) {
  const out = Object.fromEntries(MIX_GROUPS.map(([g]) => [g, 0]));
  for (const [cls, w] of Object.entries(mix || {})) {
    const c = cls.toLowerCase();
    let g = "Other";
    if (c.includes("cash") || c.includes("bill")) g = "Cash";
    else if (c.includes("real estate") || c.includes("gold") || c.includes("commod") || c.includes("infrastructure") || c.includes("futures")) g = "Real assets";
    else if (c.includes("equity") || c.includes("stock")) g = c.includes("intl") || c.startsWith("em") || c.includes("international") ? "International stocks" : "US stocks";
    else if (c.includes("bond") || c.includes("treasur") || c.includes("tips") || c.includes("corporate") || c.includes("yield") || c.includes("credit") || c.includes("muni")) g = "Bonds";
    out[g] += w;
  }
  return MIX_GROUPS.map(([g, color]) => ({ name: g, color, w: out[g] })).filter((x) => x.w > 0.003);
}

const Charts = {
  /* byYear: {year: {bad, typical, good, contributed}} -> range band, typical line, money put in, goal line. */
  fan(el, byYear, { initial = 0, goal = null, height = 260, ghost = null } = {}) {
    const years = Object.keys(byYear).map(Number).sort((a, b) => a - b);
    const pts = [{ y: 0, bad: initial, typical: initial, good: initial, contributed: initial }]
      .concat(years.map((y) => ({ y, ...byYear[y] })));
    const W = el.clientWidth || 600, H = height;
    const m = { l: 56, r: 12, t: 16, b: 32 };
    const maxX = pts[pts.length - 1].y;
    let top = Math.max(...pts.map((p) => p.good), goal || 0);
    if (ghost) top = Math.max(top, ...Object.values(ghost).map((g) => g.good));
    const step = niceStep(top * 1.05 / 4), maxY = step * 4;
    const X = (v) => m.l + (v / maxX) * (W - m.l - m.r);
    const Y = (v) => m.t + (1 - v / maxY) * (H - m.t - m.b);
    const line = (k, arr = pts) => arr.map((p, i) => `${i ? "L" : "M"}${X(p.y).toFixed(1)},${Y(p[k]).toFixed(1)}`).join("");
    const band = line("good") + pts.slice().reverse().map((p) => `L${X(p.y).toFixed(1)},${Y(p.bad).toFixed(1)}`).join("") + "Z";
    let grid = "";
    for (let i = 0; i <= 4; i++) {
      const v = step * i;
      grid += `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--grid)" stroke-width="1"/>
               <text x="${m.l - 10}" y="${Y(v) + 4}" text-anchor="end" font-size="12" fill="var(--muted)">${Fmt.money(v)}</text>`;
    }
    const xs = maxX <= 10 ? 2 : maxX <= 25 ? 5 : 10;
    for (let y = 0; y <= maxX; y += xs) grid += `<text x="${X(y)}" y="${H - 8}" text-anchor="middle" font-size="12" fill="var(--muted)">${y === 0 ? "Now" : y + "y"}</text>`;
    let ghostSvg = "";
    if (ghost) {
      const gp = [{ y: 0, typical: initial }].concat(Object.keys(ghost).map(Number).sort((a, b) => a - b).map((y) => ({ y, ...ghost[y] })));
      ghostSvg = `<path d="${line("typical", gp)}" fill="none" stroke="var(--accent)" stroke-width="2.25" stroke-dasharray="1 5" stroke-linecap="round"/>`;
    }
    const goalSvg = goal ? `<line x1="${m.l}" x2="${W - m.r}" y1="${Y(goal)}" y2="${Y(goal)}" stroke="var(--ink-2)" stroke-width="1" stroke-dasharray="4 4"/>
      <circle cx="${X(maxX)}" cy="${Y(goal)}" r="5.5" fill="#fff" stroke="var(--ink)" stroke-width="3"/>
      <text x="${m.l + 8}" y="${Y(goal) - 8}" font-size="13" font-weight="500" fill="var(--ink)" stroke="#fff" stroke-width="5" stroke-linejoin="round" paint-order="stroke">Goal ${Fmt.money(goal)}</text>` : "";
    el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Projected value over time">
      ${grid}
      <path d="${band}" fill="rgba(31, 92, 69, .13)"/>
      <path d="${line("contributed")}" fill="none" stroke="var(--muted)" stroke-width="1.5" stroke-dasharray="3 5"/>
      ${ghostSvg}
      <path d="${line("typical")}" fill="none" stroke="var(--accent)" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>
      <circle cx="${X(0)}" cy="${Y(initial)}" r="5" fill="var(--accent)"/>
      ${goalSvg}
      <g class="hover" style="display:none"><line y1="${m.t}" y2="${H - m.b}" stroke="var(--ink-2)" stroke-width="1" stroke-dasharray="2 3"/><circle r="5" fill="var(--accent)" stroke="#fff" stroke-width="2.5"/></g>
      <rect x="${m.l}" y="0" width="${W - m.l - m.r}" height="${H}" fill="transparent"/>
    </svg><div class="tip hidden"></div>`;
    const svg = el.querySelector("svg"), hov = svg.querySelector(".hover"), tip = el.querySelector(".tip");
    svg.addEventListener("pointermove", (ev) => {
      const r = svg.getBoundingClientRect();
      const px = ((ev.clientX - r.left) / r.width) * W;
      const yr = Math.round(((px - m.l) / (W - m.l - m.r)) * maxX);
      const p = pts.reduce((a, b) => (Math.abs(b.y - yr) < Math.abs(a.y - yr) ? b : a));
      hov.style.display = "";
      const ln = hov.querySelector("line"), dot = hov.querySelector("circle");
      ln.setAttribute("x1", X(p.y)); ln.setAttribute("x2", X(p.y));
      dot.setAttribute("cx", X(p.y)); dot.setAttribute("cy", Y(p.typical));
      tip.classList.remove("hidden");
      tip.style.left = Math.min(Math.max((X(p.y) / W) * r.width, 90), r.width - 90) + "px";
      tip.style.top = (Y(p.good) / H) * r.height + "px";
      tip.innerHTML = `<b>${p.y === 0 ? "Today" : "Year " + p.y}</b>
        <div class="tr"><span>Good case</span>${Fmt.money(p.good)}</div>
        <div class="tr"><span>Typical</span><b>${Fmt.money(p.typical)}</b></div>
        <div class="tr"><span>Bad case</span>${Fmt.money(p.bad)}</div>
        <div class="tr"><span>You put in</span>${Fmt.money(p.contributed)}</div>`;
    });
    svg.addEventListener("pointerleave", () => { hov.style.display = "none"; tip.classList.add("hidden"); });
  },

  /* A share of a whole: one stacked bar. The legend next to it carries the names. */
  shareBar(groups) {
    const total = groups.reduce((s, g) => s + g.w, 0) || 1;
    const label = groups.map((g) => `${g.name} ${Fmt.pct(g.w / total)}`).join(", ");
    return `<div class="mix-bar" role="img" aria-label="${label}">${groups.map((g) =>
      `<i style="flex:${g.w} 0 0;background:${g.color}" title="${g.name}: ${Fmt.pct(g.w / total, 1)}"></i>`).join("")}</div>`;
  },
};

function niceStep(v) {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const k of [1, 2, 2.5, 5, 10]) if (k * p >= v) return k * p;
  return 10 * p;
}
