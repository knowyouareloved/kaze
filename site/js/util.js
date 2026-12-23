/* small helpers every chart uses: making elements, writing numbers and dates,
   and the colour scales. */

const NS = "http://www.w3.org/2000/svg";
const SVG_TAGS = new Set(["svg", "g", "rect", "text", "path", "line", "circle", "title"]);

export const $ = (sel) => document.querySelector(sel);

// every text that comes from the data goes in through textContent, never as html
export const el = (tag, attrs = {}, text) => {
  const n = SVG_TAGS.has(tag) ? document.createElementNS(NS, tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text !== undefined) n.textContent = text;
  return n;
};

// ---- words

export const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const WEEKDAYS = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];

export const pct = (v, d = 1) => (v === null || v === undefined ? "–" : (v * 100).toFixed(d) + "%");
export const int = (v) => Math.round(v).toLocaleString("en-US");
export const gwh = (mwh) => (mwh / 1000).toLocaleString("en-US", { maximumFractionDigits: mwh < 10000 ? 1 : 0 });
export const monthName = (ym) => `${MONTHS[+ym.slice(5, 7) - 1]} ${ym.slice(0, 4)}`;
export const dayName = (iso) => `${+iso.slice(8, 10)} ${MONTHS[+iso.slice(5, 7) - 1]} ${iso.slice(0, 4)}`;
export const hour = (h) => String(h).padStart(2, "0") + ":00";
// slot 21 is the half hour that starts at 10:30
export const slotTime = (s) => `${String(Math.floor(s / 2)).padStart(2, "0")}:${s % 2 ? "30" : "00"}`;

// solar rate from the row's MWh: the stored rate is already rounded to 5 places,
// and rounding it again for display can be off by one in the last digit
export const solarRate = (r) => (r.solar_rate === null || r.solar_rate === undefined
  ? null : r.solar_curtailed_mwh / (r.solar_mwh + r.solar_curtailed_mwh));

// ---- dates. "2026-05-17" is a day in japan. all arithmetic is in utc, so the
// reader's own time zone and summer time never move a day.

const ms = (iso) => Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10));
export const addDays = (iso, n) => new Date(ms(iso) + n * 864e5).toISOString().slice(0, 10);
export const daysBetween = (a, b) => Math.round((ms(b) - ms(a)) / 864e5);
export const weekday = (iso) => new Date(ms(iso)).getUTCDay();         // 0 = sunday
export const weekdayName = (iso) => WEEKDAYS[weekday(iso)];

// ---- colour

// orange means "switched off" everywhere on this page and nothing else does.
// one hue from dark (a little) to light (a lot), because the page is dark.
export const OFF_RAMP = ["#582408", "#853000", "#b04300", "#d26000", "#ef9c67", "#fdd9c2"];

// a colour for a share, by class: [0.005, 0.01, …] are the lower ends of the
// second, third … class. classes, because the values are very uneven (most areas
// are under 4%, kyushu is at 9%) and an even scale would make all but one look alike
export const classColour = (v, ends) => {
  if (v === null || v === undefined) return "transparent";
  if (v <= 0) return "var(--zero)";
  return OFF_RAMP[ends.filter((e) => v >= e).length];
};

export function classLegend(box, ends) {
  const name = (e) => `${+(e * 100).toFixed(1)}`;
  const items = [["var(--zero)", "none"],
    ...OFF_RAMP.map((c, i) => [c, i === 0 ? `under ${name(ends[0])}%`
      : i === ends.length ? `${name(ends[i - 1])}% or more` : `${name(ends[i - 1])}–${name(ends[i])}`])];
  box.replaceChildren(...items.map(([colour, words]) => {
    const item = el("span", { class: "key" }), swatch = el("i");
    swatch.style.background = colour;
    item.append(swatch, words);
    return item;
  }));
}

// ---- the box that follows the pointer. it only repeats what the page also says
// somewhere else (a table, the balance, the sentence), so nobody has to hover.

export function tooltip(box) {
  const tip = el("div", { class: "tip", hidden: "" });
  tip.setAttribute("aria-hidden", "true");
  return {
    node: tip,
    show(value, words, x, top, bottom) {
      tip.replaceChildren(el("strong", {}, value), document.createTextNode(words));
      tip.hidden = false;
      const above = top - tip.offsetHeight - 8;
      tip.style.left = Math.max(0, Math.min(box.clientWidth - tip.offsetWidth, x - tip.offsetWidth / 2)) + "px";
      tip.style.top = (above >= 0 ? above : bottom + 8) + "px";
    },
    hide() { tip.hidden = true; },
  };
}
