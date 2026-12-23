/* month × hour: when in the year and when in the day. the bars above it are the
   same months in GWh, because a share of demand can look big in a small month. */

import { el, pct, gwh, hour, monthName, tooltip, MONTHS } from "./util.js";

// dark surface, so the ramps run dark (a little) to light (a lot). one fixed
// scale per view for every area, so areas can be compared. below `floor` a cell
// is drawn as zero (the tooltip still has the value): half a percent for
// delivered, the same as the heatmaps from day 06, because kyushu reports a few
// MW of solar at night since 2026-11 and the first blue step would overstate it.
export const VIEWS = {
  solar_share: {
    max: 0.8, floor: 0.005, word: "delivered", energy: "solar_mwh", bar: "#338ced",
    ramp: ["#0e3d7e", "#0f4a96", "#1757ac", "#1b64be", "#2370cd", "#257de0", "#338ced",
           "#519ced", "#6aabf1", "#84b9f3", "#9dc8f7", "#b6d5f8", "#cce3fd"],
    caption: "solar delivered, as a share of the area's demand",
  },
  curtailed_share: {
    max: 0.3, floor: 0.0005, word: "switched off", energy: "solar_curtailed_mwh", bar: "#e76624",
    ramp: ["#582408", "#6e2a00", "#853000", "#9b3800", "#b04300", "#c25000", "#d26000",
           "#df7326", "#e88747", "#ef9c67", "#f3b188", "#f4c7aa", "#fdd9c2"],
    caption: "solar switched off, as a share of the area's demand",
  },
};

function colour(v, view) {
  if (v === null) return "transparent";      // no data
  const { max, floor, ramp } = VIEWS[view];
  if (v <= floor) return "var(--zero)";
  return ramp[Math.min(ramp.length - 1, Math.floor((v / max) * ramp.length))];
}

export function drawHeat(box, a, view, day, onMonth) {
  const rows = a[view], v = VIEWS[view];
  const left = 44, bottom = 36, n = a.months.length;
  const width = box.clientWidth;
  const cw = Math.min(34, (width - left) / n), ch = width < 480 ? 12 : 15;
  const barsH = width < 480 ? 64 : 88, top = barsH + 26;
  const svg = el("svg", {
    width, height: top + ch * 24 + bottom, tabindex: 0, role: "application",
    "aria-label": `${a.name}: ${v.caption}, by month and hour. arrow keys move, enter opens the month's biggest day. The table below has the monthly totals.`,
  });

  // the bars: one number is written, the largest. the table has them all
  const most = Math.max(...a.months.map((m) => m[v.energy]), 1);
  a.months.forEach((m, i) => {
    const h = (m[v.energy] / most) * barsH, x = left + i * cw;
    if (h > 0) svg.append(el("rect", { x: x.toFixed(2), y: (18 + barsH - h).toFixed(2), width: Math.max(1, cw - 2).toFixed(2), height: h.toFixed(2), fill: v.bar }));
    if (m[v.energy] === most) {
      const right = i > n / 2;
      svg.append(el("text", { class: "strong", x: right ? x + cw - 2 : x, y: 12, "text-anchor": right ? "end" : "start" },
        `${gwh(most)} GWh in ${monthName(m.month)}`));
    }
  });
  svg.append(el("text", { x: 0, y: 18 + barsH }, "GWh"));

  for (let h = 0; h < 24; h += 6) svg.append(el("text", { x: 0, y: top + h * ch + ch * 0.8 }, hour(h)));
  a.months.forEach((m, i) => {
    const x = left + i * cw, mm = +m.month.slice(5, 7);
    for (let h = 0; h < 24; h++) {
      svg.append(el("rect", {
        x: x.toFixed(2), y: top + h * ch, width: Math.max(1, cw - 1).toFixed(2), height: ch - 1,
        fill: colour(rows[i][h], view),
      }));
    }
    // quarter ticks, and the year under the first column and each january
    const first = i === 0;
    const roomy = first || i * cw > 34;       // don't run into the first label
    if (first || (mm % 3 === 1 && roomy)) svg.append(el("text", { x: x.toFixed(1), y: top + 24 * ch + 14 }, MONTHS[mm - 1]));
    if (first || (mm === 1 && roomy)) svg.append(el("text", { x: x.toFixed(1), y: top + 24 * ch + 30 }, m.month.slice(0, 4)));
  });
  // the month of the day that's open at the top of the page
  const open = a.months.findIndex((m) => m.month === day.slice(0, 7));
  if (open >= 0) svg.append(el("rect", { class: "chosen", x: left + open * cw - 1.5, y: top - 2, width: cw + 2, height: ch * 24 + 3, rx: 2 }));
  const cursor = el("rect", { class: "cursor", width: cw, height: ch, rx: 2, visibility: "hidden" });
  svg.append(cursor);
  const tip = tooltip(box), said = el("p", { class: "sr", "aria-live": "polite" });
  box.replaceChildren(svg, tip.node, said);

  let cell = null;
  const show = (i, h, speak) => {
    cell = [i, h];
    const m = a.months[i], value = rows[i][h];
    cursor.setAttribute("x", left + i * cw - 0.5);
    cursor.setAttribute("y", top + h * ch - 0.5);
    cursor.setAttribute("visibility", "visible");
    const strong = value === null ? "no data" : `${pct(value)} of demand`;
    const words = `${v.word}, ${monthName(m.month)}, ${hour(h)} to ${hour(h + 1)}`;
    tip.show(strong, words, left + (i + 0.5) * cw, top + h * ch, top + (h + 1) * ch);
    if (speak) said.textContent = `${words}: ${strong}`;
  };
  const hide = () => { tip.hide(); cursor.setAttribute("visibility", "hidden"); };
  const at = (e) => {
    const r = svg.getBoundingClientRect();
    const i = Math.floor((e.clientX - r.left - left) / cw), h = Math.floor((e.clientY - r.top - top) / ch);
    return i >= 0 && i < n && h >= 0 && h < 24 ? [i, h] : null;
  };
  let armed = null;                          // on touch the first tap reads the cell, the second opens the month
  svg.addEventListener("pointermove", (e) => { const c = at(e); if (c) show(...c); else hide(); });
  svg.addEventListener("pointerdown", (e) => {
    const c = at(e);
    if (!c) return hide();
    const again = armed && armed[0] === c[0] && armed[1] === c[1];
    show(...c);
    armed = c;
    if (e.pointerType === "mouse" || again) onMonth(a.months[c[0]].month, true);
  });
  svg.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") hide(); });
  svg.addEventListener("blur", hide);
  svg.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (e.key === "Escape") return hide();
    if (e.key === "Enter" && cell) return onMonth(a.months[cell[0]].month);
    if (!step) return;
    e.preventDefault();
    const [i, h] = cell ?? [n - 1, 11];
    show(Math.max(0, Math.min(n - 1, i + step[0])), Math.max(0, Math.min(23, h + step[1])), true);
  });
}

export function drawLegend(box, view) {
  const { ramp, max } = VIEWS[view];
  const bar = el("span", { class: "ramp" });
  for (const c of ["var(--zero)", ...ramp]) {
    const i = el("i");
    i.style.background = c;
    bar.append(i);
  }
  box.replaceChildren(el("span", {}, "0%"), bar, el("span", {}, `${max * 100}% of demand or more`));
}
