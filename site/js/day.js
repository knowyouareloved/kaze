/* one day, 48 half hours: what the area made, what it used, and the solar that
   was switched off on top.

   why the parts add up: in every half hour
     made + came in  =  demand + stored + sent away
   so when the stack of everything made is higher than the demand line, the part
   above the line is what was stored or sent away. the orange part was never made. */

import { el, int, pct, slotTime, daysBetween } from "./util.js";

// from the bottom up. the first ones are the plants the rules turn down last, so
// solar and the part that was switched off end up next to each other on top
const LAYERS = [
  { key: "nuclear", name: "nuclear", colour: "#2a3050" },
  { key: "hydro", name: "hydro and geothermal", colour: "#333a5c" },
  { key: "biomass", name: "biomass", colour: "#3d4568" },
  { key: "thermal", name: "gas, coal and oil", colour: "#475075" },
  { key: "wind", name: "wind", colour: "#525b82" },
  { key: "otherUp", name: "other", colour: "#5c668e" },
  { key: "released", name: "from storage", colour: "#67719b" },
  { key: "imported", name: "from other areas", colour: "#737da8" },
  { key: "solar", name: "solar delivered", colour: "#338ced" },
  { key: "solar_off", name: "solar switched off", colour: "#e76624" },
];
const SPENT = [
  { key: "demand", name: "used in the area" },
  { key: "stored", name: "stored (pumped water, batteries)" },
  { key: "exported", name: "sent to other areas" },
  { key: "otherDown", name: "other" },
];

// what each step of "how it works" lights up in the chart
const STEPS = [
  { show: ["demand"], title: "it has to match" },
  { show: ["nuclear", "hydro"], title: "some plants stay on" },
  { show: ["thermal", "biomass"], title: "fuel goes down first" },
  { show: ["surplus"], title: "store it, send it away" },
  { show: ["solar_off"], title: "switch the rest off" },
];

const up = (v) => Math.max(0, v ?? 0);
const down = (v) => Math.max(0, -(v ?? 0));

/* the operator's columns, split by direction: pumped hydro is one column that is
   negative while water is pumped up and positive when it runs back down. */
export function split(d) {
  const at = (k) => d[k] ?? [];
  const slots = Array.from({ length: d.n }, (_, i) => ({
    demand: up(at("demand")[i]), nuclear: up(at("nuclear")[i]), hydro: up(at("hydro")[i]),
    biomass: up(at("biomass")[i]), thermal: up(at("thermal")[i]), wind: up(at("wind")[i]), solar: up(at("solar")[i]),
    otherUp: up(at("other")[i]), otherDown: down(at("other")[i]),
    released: up(at("pumped")[i]) + up(at("battery")[i]), stored: down(at("pumped")[i]) + down(at("battery")[i]),
    imported: down(at("export")[i]), exported: up(at("export")[i]),
    solar_off: up(at("solar_off")[i]), wind_off: up(at("wind_off")[i]),
  }));
  for (const s of slots) {
    s.made = LAYERS.reduce((sum, l) => sum + (l.key === "solar_off" ? 0 : s[l.key]), 0);
    s.spent = SPENT.reduce((sum, l) => sum + s[l.key], 0);
  }
  return slots;
}

const sumGWh = (slots, key) => slots.reduce((t, s) => t + s[key], 0) / 2000;   // MW × ½ h, in GWh

// the half hour to open a day on: the most solar switched off, else the most solar
export function peakSlot(slots) {
  const key = slots.some((s) => s.solar_off > 0) ? "solar_off" : "solar";
  return slots.reduce((best, s, i) => (s[key] > slots[best][key] ? i : best), 0);
}

// ---- the chart

export function drawDay(box, slots, { onSlot }) {
  const width = box.clientWidth, small = width < 600;
  const height = small ? 340 : 520, top = 26, bottom = 24;
  const cw = width / 48;
  const tops = slots.map((s) => Math.max(s.made + s.solar_off, s.demand));
  const max = Math.max(...tops, 1);
  const x = (i) => +(i * cw).toFixed(2), y = (mw) => +(top + (height - top - bottom) * (1 - mw / max)).toFixed(2);

  // averages over a half hour, so each one is a flat step, not a point on a curve
  const steps = (v) => v.map((mw, i) => `${x(i)},${y(mw)}L${x(i + 1)},${y(mw)}`);
  const line = (v) => `M${steps(v).join("L")}`;
  const band = (low, high) => `${line(high)}L${low.map((mw, i) => `${x(i + 1)},${y(mw)}L${x(i)},${y(mw)}`).reverse().join("L")}Z`;

  const svg = el("svg", { width, height, viewBox: `0 0 ${width} ${height}`, "aria-hidden": "true", class: "stack" });

  let low = slots.map(() => 0);
  const labels = [], others = [];
  for (const layer of LAYERS) {
    const high = slots.map((s, i) => low[i] + s[layer.key]);
    svg.append(el("path", { d: band(low, high), fill: layer.colour, "data-layer": layer.key }));
    if (layer.key.startsWith("solar")) labels.push([layer, low, high]);
    else others.push([layer, low, high]);
    low = high;
  }

  // round numbers in GW, drawn over the stack so they can be read against it
  const step = [0.5, 1, 2, 5, 10, 20].find((s) => max / 1000 / s <= 6) ?? 50;
  for (let gw = step; gw * 1000 < max; gw += step) {
    svg.append(el("line", { class: "grid", x1: 0, x2: width, y1: y(gw * 1000), y2: y(gw * 1000) }),
      el("text", { class: "tick", x: 0, y: y(gw * 1000) - 5 }, gw === step ? `${gw} GW` : gw));
  }

  const demand = slots.map((s) => s.demand), made = slots.map((s) => Math.max(s.made, s.demand));
  svg.append(el("path", { d: band(demand, made), class: "surplus", "data-layer": "surplus" }),
    el("path", { d: line(demand), class: "casing" }), el("path", { d: line(demand), class: "demand", "data-layer": "demand" }));

  // under the line, and under its lowest point along the word
  const first = Math.min(2, slots.length - 1), under = Math.max(...demand.slice(first, first + Math.ceil(80 / cw)).map(y));
  svg.append(el("text", { class: "name", x: x(first) + (small ? 34 : 44), y: under + 20 }, "demand"));

  for (let h = 0; h < 24; h += small ? 6 : 3) svg.append(el("text", { x: x(h * 2), y: height - 7 }, slotTime(h * 2)));

  const cursor = el("g", { class: "cursor" });
  cursor.append(el("rect", { y: top, width: cw, height: height - top - bottom }), el("text", { y: 16 }));
  svg.append(cursor);
  // names inside the two shapes this page is about, only where the whole word fits
  for (const [layer, lo, hi] of labels) {
    const name = small ? layer.name.replace("solar ", "") : layer.name;
    const at = roomFor(name.length * 9.4, lo.map(y), hi.map(y), demand.map(y), cw);
    if (at) svg.append(el("text", { class: "inside", x: at[0], y: at[1], "text-anchor": "middle" }, name));
  }
  // the others by name, towards the right edge where they fit. the table under the
  // chart names them all
  for (const [layer, lo, hi] of others) {
    const at = roomFor(layer.name.length * 7 + 8, lo.map(y), hi.map(y), demand.map(y), cw, slots.length);
    if (at) svg.append(el("text", { class: "other", x: at[0], y: at[1], "text-anchor": "middle" }, layer.name));
  }
  box.replaceChildren(svg);

  const slotAt = (e) => Math.max(0, Math.min(slots.length - 1,
    Math.floor((e.clientX - svg.getBoundingClientRect().left) / cw)));
  svg.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse" || e.buttons) onSlot(slotAt(e)); });
  svg.addEventListener("pointerdown", (e) => onSlot(slotAt(e)));
}

/* a place for a word of `width` px inside a band, as near its middle (or `near`)
   as possible and clear of the demand line. null if there is none. low and high are
   the band's edges in px (y grows downwards, so high is the smaller number). */
function roomFor(width, low, high, demand, cw, near) {
  const n = low.length, half = Math.ceil(width / 2 / cw);
  const mass = low.reduce((t, v, i) => t + v - high[i], 0);
  const centre = near ?? low.reduce((t, v, i) => t + (v - high[i]) * i, 0) / (mass || 1);
  const slots = Array.from({ length: n }, (_, i) => i).sort((a, b) => Math.abs(a - centre) - Math.abs(b - centre));
  for (const i of slots) {
    if (i - half < 0 || i + half > n) continue;
    const span = (v) => v.slice(i - half, i + half);
    const top = Math.max(...span(high)), bottom = Math.min(...span(low)), line = span(demand);
    for (const base of [(top + bottom) / 2 + 6, top + 20, bottom - 9]) {
      if (base - 13 < top || base + 4 > bottom) continue;
      if (line.some((d) => d > base - 14 && d < base + 5)) continue;
      return [i * cw, base];
    }
  }
  return null;
}

export function moveCursor(box, slot) {
  const g = box.querySelector(".cursor");
  if (!g) return;
  const cw = box.clientWidth / 48, words = g.querySelector("text");
  g.querySelector("rect").setAttribute("x", slot * cw);
  words.textContent = slotTime(slot);
  words.setAttribute("x", Math.max(20, Math.min(box.clientWidth - 20, (slot + 0.5) * cw)));
}

// ---- the words around it

export function dayWords(slots, name) {
  const off = sumGWh(slots, "solar_off"), solar = sumGWh(slots, "solar");
  const g = (v) => v.toFixed(v < 1 ? 2 : 1);
  if (off === 0) return `${name} delivered ${g(solar)} GWh of solar and switched none off.`;
  const more = off > solar ? " more was switched off than delivered." : "";
  return `${name} delivered ${g(solar)} GWh of solar and switched off another ${g(off)} GWh: ` +
    `${pct(off / (solar + off), 0)} of what its panels could have made.${more}`;
}

/* how settled this day's numbers are. the two-day rule comes from
   data/grid/REVISIONS.md, the "final" mark (確報) from the operator's own file. */
export function dayStatus(day, slots, entry, settleDays) {
  const out = [];
  if (slots.length < 48) out.push(`the data for this day stops at ${slotTime(slots.length)}.`);
  if (daysBetween(day, entry.last) < settleDays) {
    out.push(`it's one of the newest days, so the operator may still correct it (kaze counts a day as settled after ${settleDays} days).`);
  } else if (entry.final_months.includes(day.slice(0, 7))) {
    out.push(`the operator has marked this month final.`);
  } else if (entry.final_months.length) {
    out.push(`provisional: the operator hasn't marked this month final yet.`);
  } else {
    out.push(`not marked final: ${entry.name}'s files never say when a month is.`);
  }
  return out.join(" ");
}

export function drawSteps(list, slots, slot, { focus, onFocus }) {
  const s = slots[slot], fuel = slots.map((v) => v.thermal);
  const mw = (v) => `${int(v)} MW`;
  const sent = s.exported > 0 ? `${mw(s.exported)} went to other areas` : s.imported > 0
    ? `nothing was sent away: ${mw(s.imported)} came in from other areas` : "nothing was sent to other areas";
  const words = [
    `the area needs ${mw(s.demand)}. what's made and what's used have to be equal at every moment.`,
    `nuclear, hydro and geothermal make ${mw(s.nuclear + s.hydro)}. they're cut last, because they're hard to turn down for a few hours and bring back for the evening.`,
    `gas, coal and oil are the first to be turned down. here they make ${mw(s.thermal)}, and their most that day was ${mw(Math.max(...fuel))}. biomass is next, at ${mw(s.biomass)}.`,
    s.stored > 0 ? `${mw(s.stored)} goes into storage (water pumped uphill, batteries), and ${sent}.` : `nothing goes into storage, and ${sent}.`,
    s.solar_off > 0 ? `${mw(s.solar_off)} of solar is still too much, so it's never made. that's ${pct(s.solar_off / (s.solar + s.solar_off), 0)} of what the panels could give.`
      : "in this half hour nothing is left over, so no solar is switched off.",
  ];
  if (!list.children.length) {
    list.append(...STEPS.map((step, i) => {
      const li = el("li"), b = el("button", { type: "button" }, step.title);
      b.addEventListener("click", () => onFocus(i));
      li.append(b, el("p"));
      return li;
    }));
  }
  [...list.children].forEach((li, i) => {
    li.querySelector("p").textContent = words[i];
    li.querySelector("button").setAttribute("aria-pressed", String(focus === i));
  });
}

// dim everything a step isn't about
export function lightUp(box, focus) {
  const svg = box.querySelector("svg");
  if (!svg) return;
  svg.classList.toggle("lit", focus !== null);
  for (const n of svg.querySelectorAll("[data-layer]")) {
    n.classList.toggle("on", focus !== null && STEPS[focus].show.includes(n.dataset.layer));
  }
}

export function drawBalance(box, slots, slot) {
  const s = slots[slot];
  const table = (caption, rows, total) => {
    const t = el("table"), body = el("tbody");
    t.append(el("caption", {}, caption));
    for (const [name, mw, colour] of rows) {
      const tr = el("tr"), th = el("th", { scope: "row" });
      const key = el("i");
      key.style.background = colour ?? "none";
      th.append(key, name);
      tr.append(th, el("td", {}, int(mw)));
      body.append(tr);
    }
    if (total !== undefined) {
      const tr = el("tr", { class: "total" });
      tr.append(el("th", { scope: "row" }, "together"), el("td", {}, int(total)));
      body.append(tr);
    }
    t.append(body);
    return t;
  };
  const made = LAYERS.filter((l) => l.key !== "solar_off" && s[l.key] > 0).reverse().map((l) => [l.name, s[l.key], l.colour]);
  const spent = SPENT.filter((l) => s[l.key] > 0).map((l) => [l.name, s[l.key], l.key === "demand" ? "var(--text)" : undefined]);
  // provisional files don't balance to the MW. say so instead of hiding it
  const gap = s.made - s.spent;
  if (Math.abs(gap) > 2) spent.push([`doesn't add up in the operator's file`, gap]);
  const never = [["solar", s.solar_off, "#e76624"], ["wind", s.wind_off, "#e76624"]];
  box.replaceChildren(
    table("where the power came from, MW", made, s.made),
    table("where it went, MW", spent, Math.abs(gap) > 2 ? s.made : s.spent),
    table("switched off, never made, MW", never, s.solar_off + s.wind_off));
}
