const FONT = "'Microsoft YaHei','Microsoft YaHei UI','Segoe UI',sans-serif";

const P = {
  ink: "#16232e",
  sub: "#5b6b7a",
  faint: "#8b9aa8",
  line: "#d7e3ec",
  panel: "#f7fafb",
  panelBd: "#e3ecf2",
  pine: "#176b5f",
  pineMid: "#2d8a7a",
  pineLt: "#eff9f6",
  pineBd: "#b4ded4",
  gold: "#a66b00",
  goldLt: "#fdf8ec",
  goldBd: "#e5ab32",
  coral: "#b8513f",
  coralLt: "#fbf3f1",
  coralBd: "#e2a094",
  data: "#f2f6fa",
  dataBd: "#b3c6d6",
  white: "#ffffff",
};

const TONES = {
  plain: { fill: P.white, stroke: "#c8dbd2" },
  accent: { fill: P.pineLt, stroke: "#8dc8b8" },
  core: { fill: "#e4f1ec", stroke: P.pineMid },
  data: { fill: P.data, stroke: P.dataBd },
  warn: { fill: P.goldLt, stroke: P.goldBd },
  ext: { fill: P.coralLt, stroke: P.coralBd },
  ghost: { fill: P.white, stroke: "#c2d2dc" },
  dark: { fill: P.pine, stroke: P.pine },
};

const esc = (s) =>
  String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function text(x, y, str, o = {}) {
  const { size = 13, weight = 400, color = P.ink, anchor = "middle", opacity = 1, ls = 0, italic = false } = o;
  return `<text x="${x}" y="${y}" font-family="${FONT}" font-size="${size}" font-weight="${weight}" fill="${color}" text-anchor="${anchor}" opacity="${opacity}"${ls ? ` letter-spacing="${ls}"` : ""}${italic ? ' font-style="italic"' : ""} dominant-baseline="middle">${esc(str)}</text>`;
}

function rrect(x, y, w, h, r) {
  return `M ${x + r} ${y} H ${x + w - r} Q ${x + w} ${y} ${x + w} ${y + r} V ${y + h - r} Q ${x + w} ${y + h} ${x + w - r} ${y + h} H ${x + r} Q ${x} ${y + h} ${x} ${y + h - r} V ${y + r} Q ${x} ${y} ${x + r} ${y} Z`;
}

function cylinderPath(x, y, w, h, ry) {
  const r = ry || 11;
  return `M ${x} ${y + r} C ${x} ${y} ${x + w} ${y} ${x + w} ${y + r} L ${x + w} ${y + h - r} C ${x + w} ${y + h} ${x} ${y + h} ${x} ${y + h - r} Z`;
}

/** Card with optional title + bullets. */
function card(o) {
  const {
    x, y, w, h,
    title, lines = [],
    tone = "plain",
    kind = "rect",
    dashed = false,
    align = "center",
    titleSize = 15,
    lineSize = 12.5,
    badge,
    note,
    titleColor,
    lineColor = P.sub,
    pad = 18,
    radius = 12,
  } = o;
  const t = TONES[tone] || TONES.plain;
  const isDark = tone === "dark";
  const fill = t.fill;
  const stroke = t.stroke;
  const shape = kind === "db" ? cylinderPath(x, y, w, h) : rrect(x, y, w, h, radius);
  let out = `<path d="${shape}" fill="${fill}" stroke="${stroke}" stroke-width="1.7"${dashed ? ' stroke-dasharray="7 5"' : ""}/>`;
  if (kind === "db") {
    out += `<path d="M ${x} ${y + 11} C ${x} ${y + 22} ${x + w} ${y + 22} ${x + w} ${y + 11}" fill="none" stroke="${stroke}" stroke-width="1.4" opacity="0.85"/>`;
  }
  if (tone === "dark") out += `<path d="${rrect(x, y, w, h, radius)}" fill="none"/>`;

  const rows = [];
  if (title) rows.push({ s: title, size: titleSize, weight: 600, color: titleColor || (isDark ? "#ffffff" : P.ink) });
  for (const l of lines) {
    if (typeof l === "string") rows.push({ s: l, size: lineSize, weight: 400, color: isDark ? "#d8efe9" : lineColor });
    else rows.push({ s: l.s, size: l.size || lineSize, weight: l.weight || 400, color: l.color || (isDark ? "#d8efe9" : lineColor) });
  }
  const gap = 4;
  const heights = rows.map((r) => r.size * 1.5);
  const total = heights.reduce((a, c) => a + c, 0) + gap * Math.max(0, rows.length - 1);
  let cy = y + (kind === "db" ? 11 : 0) + (h - (kind === "db" ? 11 : 0) - total) / 2;
  const anchor = align === "left" ? "start" : "middle";
  const tx = align === "left" ? x + pad : x + w / 2;
  rows.forEach((r, i) => {
    out += text(tx, cy + heights[i] / 2, r.s, { size: r.size, weight: r.weight, color: r.color, anchor });
    cy += heights[i] + gap;
  });
  if (badge) {
    const bw = badge.length * 7.2 + 16;
    out += `<path d="${rrect(x + w - bw - 10, y + 9, bw, 20, 10)}" fill="${P.pine}" opacity="0.1"/>`;
    out += text(x + w - bw / 2 - 10, y + 19, badge, { size: 10.5, weight: 600, color: P.pine });
  }
  if (note) {
    out += text(align === "left" ? x + pad : x + w / 2, y + h + 17, note, { size: 11, color: P.faint });
  }
  return out;
}

/** Light band with a label; returns {svg, inner} geometry. */
function band(o) {
  const { x, y, w, h, label, sub, accent = P.pineMid, dashed = false } = o;
  let out = `<path d="${rrect(x, y, w, h, 14)}" fill="${P.panel}" stroke="${P.panelBd}" stroke-width="1.2"${dashed ? ' stroke-dasharray="8 6"' : ""}/>`;
  out += `<path d="M ${x + 14 + 2.5} ${y + 24} V ${y + h - 16}" stroke="${accent}" stroke-width="4" stroke-linecap="round" opacity="0.75"/>`;
  out += text(x + 30, y + 22, label, { size: 13, weight: 700, color: accent, anchor: "start", ls: 0.6 });
  if (sub) out += text(x + 30 + label.length * 13.5 + 14, y + 22, sub, { size: 11.5, color: P.faint, anchor: "start" });
  return out;
}

function ortho(pts, r = 16) {
  const d = [];
  d.push(`M ${pts[0][0]} ${pts[0][1]}`);
  for (let i = 1; i < pts.length - 1; i++) {
    const [px, py] = pts[i - 1];
    const [cx, cy] = pts[i];
    const [nx, ny] = pts[i + 1];
    const l1 = Math.hypot(px - cx, py - cy);
    const l2 = Math.hypot(nx - cx, ny - cy);
    const rr = Math.min(r, l1 / 2, l2 / 2);
    const u1 = [(px - cx) / (l1 || 1), (py - cy) / (l1 || 1)];
    const u2 = [(nx - cx) / (l2 || 1), (ny - cy) / (l2 || 1)];
    const a1 = [cx + u1[0] * rr, cy + u1[1] * rr];
    const a2 = [cx + u2[0] * rr, cy + u2[1] * rr];
    d.push(`L ${a1[0]} ${a1[1]}`);
    d.push(`Q ${cx} ${cy} ${a2[0]} ${a2[1]}`);
  }
  const last = pts[pts.length - 1];
  d.push(`L ${last[0]} ${last[1]}`);
  return d.join(" ");
}

/** Polyline connector with rounded corners + arrow head. */
function edge(pts, o = {}) {
  const { color = P.pineMid, dashed = false, width = 1.7, arrow = true, label, labelAt, labelSide = 1, marker = "arrow" } = o;
  let out = `<path d="${ortho(pts)}" fill="none" stroke="${color}" stroke-width="${width}"${dashed ? ' stroke-dasharray="6 5"' : ""} stroke-linecap="round"${arrow ? ` marker-end="url(#${marker})"` : ""}/>`;
  if (label) {
    let x, y;
    if (labelAt) [x, y] = labelAt;
    else {
      const mid = Math.floor((pts.length - 1) / 2);
      const a = pts[mid], b = pts[mid + 1] || pts[mid];
      x = (a[0] + b[0]) / 2;
      y = (a[1] + b[1]) / 2;
    }
    const tw = label.length * 6.6 + 16;
    out += `<path d="${rrect(x - tw / 2, y - 12, tw, 22, 11)}" fill="${P.white}" stroke="${color}" stroke-width="1" opacity="0.95"/>`;
    out += text(x, y - 0.5, label, { size: 11.5, weight: 500, color });
  }
  return out;
}

function header(w, num, title, sub) {
  return (
    text(60, 44, `${num}. ${title}`, { size: 24, weight: 700, color: P.ink, anchor: "start" }) +
    (sub ? text(60, 72, sub, { size: 12.5, color: P.faint, anchor: "start" }) : "") +
    `<path d="M 60 88 H ${w - 60}" stroke="${P.panelBd}" stroke-width="1.2"/>`
  );
}

function svg(w, h, body) {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">
<defs>
  <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="${P.pineMid}"/></marker>
  <marker id="arrowGold" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="${P.gold}"/></marker>
  <marker id="arrowCoral" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="${P.coral}"/></marker>
  <marker id="arrowFaint" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="${P.faint}"/></marker>
</defs>
<rect width="${w}" height="${h}" fill="#ffffff"/>
${body}
</svg>`;
}

module.exports = { P, TONES, card, band, edge, ortho, text, header, svg, rrect, cylinderPath, esc };
