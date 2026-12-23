/* the map of the grid areas. shapes from data/map.json (kaze/areamap.py),
   colours from the fiscal-year rates in data/areas.json. */

import { el, pct, solarRate, classColour, classLegend } from "./util.js";

const ENDS = [0.005, 0.01, 0.02, 0.04, 0.08];

// where each name goes, in the map's own units (km from its top left corner), on
// the sea next to its area. this is layout, not geography.
const NAMES = {
  "01": [1000, 110, "end"], "02": [985, 560, "end"], "03": [1155, 1075, "start"], "04": [895, 1300, "middle"],
  "05": [740, 900, "end"], "06": [735, 1430, "middle"], "07": [250, 1085, "middle"], "08": [505, 1475, "middle"],
  "09": [335, 1625, "start"],
};
const OKINAWA = [1180, 1470];

/* the rate of one area in one fiscal year. for the year that's still running it
   stops at the newest full day, the same as the table next to the map. */
function rateIn(a, year, sameDays) {
  const r = a.fiscal_years.find((f) => f.fiscal_year === year);
  if (!r) return null;
  const soFar = !r.complete && sameDays?.at(-1);
  if (soFar && soFar.fiscal_year === year) return soFar.solar_off_mwh / (soFar.solar_mwh + soFar.solar_off_mwh);
  return solarRate(r);
}

export function drawJapan(box, map, areas, days, year, yearName, code, onArea) {
  const width = Math.min(box.clientWidth, 640), k = width / map.width, small = width < 480;
  const svg = el("svg", { width, height: (map.height + 24) * k, viewBox: `0 0 ${map.width} ${map.height + 24}`,
    role: "group", "aria-label": `map of the grid areas, coloured by solar curtailment rate in fiscal ${yearName}` });
  // text and lines keep their size on screen however wide the map is
  const px = (n) => n / k;
  const rate = Object.fromEntries(areas.map((a) => [a.code, rateIn(a, year, days.areas[a.code]?.same_days)]));
  const shapes = {};
  for (const a of areas) {
    if (!map.areas[a.code]) continue;
    const v = rate[a.code];
    const p = el("path", { d: map.areas[a.code], fill: classColour(v, ENDS), "stroke-width": px(1.5), class: "area",
      role: "button", tabindex: 0, "aria-pressed": String(a.code === code), "aria-label": `${a.name}: ${pct(v, 2)} switched off` });
    p.addEventListener("click", () => onArea(a.code));
    p.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onArea(a.code); } });
    shapes[a.code] = p;
  }
  const chosen = shapes[code];
  for (const [c, p] of Object.entries(shapes)) if (c !== code) svg.append(p);
  if (map.areas["10"]) {
    const [x, y] = OKINAWA, g = el("g", { transform: `translate(${x} ${y})`, class: "nodata" });
    g.append(el("path", { d: map.areas["10"], "stroke-width": px(1) }),
      el("text", { x: 45, y: 120 + px(16), style: `font-size:${px(12)}px`, "text-anchor": "middle" }, "Okinawa: no data"));
    svg.append(g);
  }
  if (chosen) svg.append(chosen);          // last, so its outline isn't covered by a neighbour
  for (const a of areas) {
    const [x, y, anchor] = NAMES[a.code] ?? [];
    if (x === undefined) continue;
    const t = el("text", { x, y, "text-anchor": anchor, style: `font-size:${px(small ? 13 : 15)}px`, "aria-hidden": "true",
      class: a.code === code ? "place chosen" : "place" });
    t.append(tspan(a.name, x, 0), tspan(pct(rate[a.code], 2), x, px(small ? 16 : 19)));
    t.addEventListener("click", () => onArea(a.code));
    svg.append(t);
  }
  box.replaceChildren(svg);
}

function tspan(text, x, dy) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", "tspan");
  n.setAttribute("x", x);
  n.setAttribute("dy", dy);
  n.textContent = text;
  return n;
}

export const japanLegend = (box) => classLegend(box, ENDS);
