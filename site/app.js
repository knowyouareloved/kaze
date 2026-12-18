/* kaze page: reads data/areas.json (written by `python -m kaze.publish`) and
   draws one heatmap and two tables. No libraries, no build step. Every text
   that comes from the data goes in through textContent. */
"use strict";

// dark surface, so the ramps run dark (a little) to light (a lot). one fixed
// scale per view for every area, so areas can be compared. below `floor` a cell
// is drawn as zero (the tooltip still has the value): half a percent for
// delivered, the same as the heatmaps from day 06, because kyushu reports a few
// MW of solar at night since 2026-11 and the first blue step would overstate it.
const VIEWS = {
  solar_share: {
    max: 0.8, floor: 0.005, word: "delivered",
    ramp: ["#0e3d7e", "#0f4a96", "#1757ac", "#1b64be", "#2370cd", "#257de0", "#338ced",
           "#519ced", "#6aabf1", "#84b9f3", "#9dc8f7", "#b6d5f8", "#cce3fd"],
    caption: "solar delivered, as a share of the area's demand",
  },
  curtailed_share: {
    max: 0.3, floor: 0.0005, word: "switched off",
    ramp: ["#582408", "#6e2a00", "#853000", "#9b3800", "#b04300", "#c25000", "#d26000",
           "#df7326", "#e88747", "#ef9c67", "#f3b188", "#f4c7aa", "#fdd9c2"],
    caption: "solar switched off, as a share of the area's demand",
  },
};
const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const NS = "http://www.w3.org/2000/svg";
const $ = (sel) => document.querySelector(sel);

const el = (tag, attrs = {}, text) => {
  const svg = ["svg", "rect", "text"].includes(tag);
  const n = svg ? document.createElementNS(NS, tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text !== undefined) n.textContent = text;
  return n;
};
const pct = (v, d = 1) => (v === null || v === undefined ? "–" : (v * 100).toFixed(d) + "%");
// solar rate from the row's MWh: the stored rate is already rounded to 5 places,
// and rounding it again for display can be off by one in the last digit
const solarRate = (r) => (r.solar_rate === null || r.solar_rate === undefined
  ? null : r.solar_curtailed_mwh / (r.solar_mwh + r.solar_curtailed_mwh));
const gwh = (mwh) => (mwh / 1000).toLocaleString("en-US", { maximumFractionDigits: mwh < 10000 ? 1 : 0 });
const monthName = (ym) => `${MONTHS[+ym.slice(5, 7) - 1]} ${ym.slice(0, 4)}`;
const dayName = (iso) => `${+iso.slice(8, 10)} ${MONTHS[+iso.slice(5, 7) - 1]} ${iso.slice(0, 4)}`;
const hour = (h) => String(h).padStart(2, "0") + ":00";

function colour(v, view) {
  if (v === null) return "transparent";      // no data
  const { max, floor, ramp } = VIEWS[view];
  if (v <= floor) return "var(--zero)";
  return ramp[Math.min(ramp.length - 1, Math.floor((v / max) * ramp.length))];
}

const state = { page: null, area: null, view: "curtailed_share", cell: null };

function drawMap() {
  const a = state.area, box = $("#map"), rows = a[state.view];
  const left = 44, bottom = 36, n = a.months.length;
  const width = box.clientWidth;
  const cw = Math.min(24, (width - left) / n), ch = width < 480 ? 12 : 14;
  const svg = el("svg", {
    width, height: ch * 24 + bottom, tabindex: 0, role: "img",
    "aria-label": `${a.name}: ${VIEWS[state.view].caption}, by month and hour. The table below has the monthly totals.`,
  });
  for (let h = 0; h < 24; h += 6) svg.append(el("text", { x: 0, y: h * ch + ch * 0.8 }, hour(h)));
  a.months.forEach((m, i) => {
    const x = left + i * cw, mm = +m.month.slice(5, 7);
    for (let h = 0; h < 24; h++) {
      svg.append(el("rect", {
        x: x.toFixed(2), y: h * ch, width: Math.max(1, cw - 1).toFixed(2), height: ch - 1,
        fill: colour(rows[i][h], state.view),
      }));
    }
    // quarter ticks, and the year under the first column and each january
    const first = i === 0;
    const roomy = first || i * cw > 34;       // don't run into the first label
    if (first || (mm % 3 === 1 && roomy)) svg.append(el("text", { x: x.toFixed(1), y: 24 * ch + 14 }, MONTHS[mm - 1]));
    if (first || (mm === 1 && roomy)) svg.append(el("text", { x: x.toFixed(1), y: 24 * ch + 30 }, m.month.slice(0, 4)));
  });
  const cursor = el("rect", { class: "cursor", width: cw, height: ch, rx: 2, visibility: "hidden" });
  svg.append(cursor);
  const tip = el("div", { class: "tip", hidden: "" });
  box.replaceChildren(svg, tip);

  const show = (i, h) => {
    state.cell = [i, h];
    const m = a.months[i], v = rows[i][h];
    cursor.setAttribute("x", left + i * cw - 0.5);
    cursor.setAttribute("y", h * ch - 0.5);
    cursor.setAttribute("visibility", "visible");
    tip.replaceChildren(
      el("strong", {}, v === null ? "no data" : `${pct(v)} of demand`),
      document.createTextNode(`${VIEWS[state.view].word} · ${monthName(m.month)}, ${hour(h)} to ${hour(h + 1)}`));
    tip.hidden = false;
    const x = left + (i + 0.5) * cw - tip.offsetWidth / 2;
    const above = h * ch - tip.offsetHeight - 8;
    tip.style.left = Math.max(0, Math.min(width - tip.offsetWidth, x)) + "px";
    tip.style.top = (above >= 0 ? above : (h + 1) * ch + 8) + "px";
  };
  const hide = () => { tip.hidden = true; cursor.setAttribute("visibility", "hidden"); };
  const at = (e) => {
    const r = svg.getBoundingClientRect();
    const i = Math.floor((e.clientX - r.left - left) / cw), h = Math.floor((e.clientY - r.top) / ch);
    if (i >= 0 && i < n && h >= 0 && h < 24) show(i, h); else hide();
  };
  svg.addEventListener("pointermove", at);
  svg.addEventListener("pointerdown", at);
  svg.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") hide(); });
  svg.addEventListener("blur", hide);
  svg.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (e.key === "Escape") return hide();
    if (!step) return;
    e.preventDefault();
    const [i, h] = state.cell ?? [n - 1, 11];
    show(Math.max(0, Math.min(n - 1, i + step[0])), Math.max(0, Math.min(23, h + step[1])));
  });
}

function drawLegend() {
  const { ramp, max } = VIEWS[state.view];
  const bar = el("span", { class: "ramp" });
  for (const c of ["var(--zero)", ...ramp]) {
    const i = el("i");
    i.style.background = c;
    bar.append(i);
  }
  $("#legend").replaceChildren(el("span", {}, "0%"), bar, el("span", {}, `${max * 100}% of demand or more`));
}

function drawWords() {
  const a = state.area, fy = a.fiscal_years.at(-1);
  // the data may start after april (chubu), so say from when
  const april = `${fy.fiscal_year}-04`;
  const from = a.months[0].month > april ? a.months[0].month : april;
  $("#headline").textContent = fy.solar_rate === null
    ? `${a.name}: no solar data for this fiscal year yet.`
    : `${a.name}, since ${monthName(from)}: ${gwh(fy.solar_curtailed_mwh)} GWh of solar switched off. ` +
      `that's ${pct(solarRate(fy))} of what its panels could have made, on ${fy.material_days} ${fy.material_days === 1 ? "day" : "days"}.`;
  $("#caption").textContent = `${VIEWS[state.view].caption}. data to ${dayName(a.last)}.`;
  $("#months tbody").replaceChildren(...[...a.months].reverse().map((m) => {
    const tr = el("tr");
    tr.append(el("th", { scope: "row" }, monthName(m.month)), el("td", {}, gwh(m.solar_mwh)),
      el("td", {}, gwh(m.solar_curtailed_mwh)), el("td", {}, pct(solarRate(m))), el("td", {}, m.material_days));
    return tr;
  }));
}

function drawRates() {
  const { page } = state, years = page.fiscal_years, newest = years.at(-1);
  const head = el("tr");
  head.append(el("th", { scope: "col" }, "area"));
  // "so far" until some area has the whole year
  const done = page.areas.some((a) => a.fiscal_years.some((r) => r.fiscal_year === newest && r.complete));
  for (const y of years) head.append(el("th", { scope: "col" }, y === newest && !done ? `${y} so far` : y));
  head.append(el("th", { scope: "col" }, "data to"));
  $("#rates thead").replaceChildren(head);
  $("#rates tbody").replaceChildren(...page.areas.map((a) => {
    const tr = el("tr"), th = el("th", { scope: "row" });
    const b = el("button", { type: "button", "data-code": a.code }, a.name);
    b.addEventListener("click", () => { pick(a.code); $("#h-map").scrollIntoView(); $("#area").focus({ preventScroll: true }); });
    th.append(b);
    tr.append(th);
    for (const y of years) {
      const r = a.fiscal_years.find((f) => f.fiscal_year === y);
      tr.append(el("td", {}, r ? pct(solarRate(r), 2) : "–"));
    }
    tr.append(el("td", {}, dayName(a.last).replace(/ \d{4}$/, "")));
    return tr;
  }));
}

function draw() {
  drawWords();
  drawMap();
  drawLegend();
  $("#area").value = state.area.code;
  for (const b of document.querySelectorAll("[data-view]")) b.setAttribute("aria-pressed", b.dataset.view === state.view);
  for (const b of document.querySelectorAll("#rates button")) b.setAttribute("aria-current", b.dataset.code === state.area.code);
}

function pick(code, keepUrl) {
  const a = state.page.areas.find((x) => x.code === code);
  if (!a) return;
  state.area = a;
  state.cell = null;
  if (!keepUrl) history.replaceState(null, "", "#" + a.name.toLowerCase());
  draw();
}

const fromUrl = () => state.page.areas.find((a) => "#" + a.name.toLowerCase() === location.hash)?.code;

async function start() {
  const res = await fetch("data/areas.json");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  state.page = await res.json();
  $("#area").append(...state.page.areas.map((a) => el("option", { value: a.code }, a.name)));
  $("#area").addEventListener("change", (e) => pick(e.target.value));
  for (const b of document.querySelectorAll("[data-view]")) {
    b.addEventListener("click", () => { state.view = b.dataset.view; draw(); });
  }
  $("#credits").textContent = "sources: " + state.page.areas.map((a) => a.credit.replace(/^Source: /, "")).filter(Boolean).join(" · ");
  $("#status").hidden = true;
  $("#live").hidden = false;
  $("#areas").hidden = false;
  drawRates();
  // kyushu first: the area that switches off the most
  pick(fromUrl() ?? (state.page.areas.some((a) => a.code === "09") ? "09" : state.page.areas[0].code), true);
  addEventListener("hashchange", () => { const c = fromUrl(); if (c) pick(c, true); });
  let w = innerWidth;
  addEventListener("resize", () => { if (innerWidth !== w) { w = innerWidth; drawMap(); } });
}

start().catch((err) => {
  console.error(err);
  $("#status").textContent = "the data didn't load. try again later, or read it on github (link at the bottom of the page).";
});
