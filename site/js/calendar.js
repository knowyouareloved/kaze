/* every day of one area as a calendar: a block per year, a column per week,
   monday at the top so the weekend is the bottom two rows. */

import { el, addDays, daysBetween, weekday, weekdayName, dayName, pct, int, classColour, classLegend, tooltip, MONTHS } from "./util.js";

const ENDS = [0.05, 0.1, 0.2, 0.3, 0.4];
const row = (iso) => (weekday(iso) + 6) % 7;            // monday 0 … sunday 6

export const lastDay = (index) => addDays(index.first, index.solar_mwh.length - 1);

function share(index, i) {
  const off = index.solar_off_mwh[i], all = off + index.solar_mwh[i];
  return all > 0 ? off / all : 0;
}

export function drawCalendar(box, index, holidays, day, onDay) {
  const width = box.clientWidth, left = width < 600 ? 0 : 44, gapY = 30;
  const cw = (width - left) / 54, ch = Math.min(18, Math.max(12, cw)), pad = cw > 10 ? 2 : 1;
  const last = lastDay(index), years = [];
  for (let y = +index.first.slice(0, 4); y <= +last.slice(0, 4); y++) years.push(y);
  const blockH = gapY + 7 * ch, height = years.length * blockH;
  const place = (iso) => {
    const jan1 = `${iso.slice(0, 4)}-01-01`;
    const col = Math.floor((daysBetween(jan1, iso) + row(jan1)) / 7);
    return [left + col * cw, (+iso.slice(0, 4) - years[0]) * blockH + gapY - 4 + row(iso) * ch];
  };

  const svg = el("svg", { width, height, tabindex: 0, role: "application",
    "aria-label": "calendar of days. arrow keys move by day and week, enter opens the day" });
  years.forEach((y, k) => {
    const top = k * blockH;
    svg.append(el("text", { class: "year", x: left, y: top + 16 }, y));
    for (let m = 1; m <= 12; m++) {
      const first = `${y}-${String(m).padStart(2, "0")}-01`;
      if (m === 1 || (width < 600 && m % 3 !== 1)) continue;       // the year is written there
      svg.append(el("text", { x: place(first)[0] + (row(first) ? cw : 0), y: top + 16 }, MONTHS[m - 1]));
    }
    if (left) for (const [r, name] of [[0, "mon"], [5, "sat"], [6, "sun"]]) {
      svg.append(el("text", { x: 0, y: top + gapY - 4 + r * ch + ch * 0.75 }, name));
    }
  });
  index.solar_mwh.forEach((_, i) => {
    const iso = addDays(index.first, i), [x, y] = place(iso);
    svg.append(el("rect", { x: x.toFixed(2), y: y.toFixed(2), width: (cw - pad).toFixed(2), height: (ch - pad).toFixed(2),
      fill: classColour(share(index, i), ENDS) }));
    if (holidays[iso]) svg.append(el("circle", { class: "holiday", cx: (x + (cw - pad) / 2).toFixed(2), cy: (y + (ch - pad) / 2).toFixed(2), r: Math.min(2, cw / 4) }));
  });
  const chosen = el("rect", { class: "chosen", width: cw - pad + 4, height: ch - pad + 4, rx: 2 });
  const cursor = el("rect", { class: "cursor", width: cw - pad + 4, height: ch - pad + 4, rx: 2, visibility: "hidden" });
  svg.append(chosen, cursor);
  const said = el("p", { class: "sr", "aria-live": "polite" });
  const tip = tooltip(box);
  box.replaceChildren(svg, tip.node, said);

  const move = (rect, iso) => {
    const [x, y] = place(iso);
    rect.setAttribute("x", x - 2);
    rect.setAttribute("y", y - 2);
  };
  move(chosen, day);

  let at = null;
  const show = (iso, speak) => {
    at = iso;
    const i = daysBetween(index.first, iso), [x, y] = place(iso);
    move(cursor, iso);
    cursor.setAttribute("visibility", "visible");
    const value = index.solar_off_mwh[i] > 0 ? `${pct(share(index, i), 0)} switched off` : "none switched off";
    const words = `${weekdayName(iso)} ${dayName(iso)}${holidays[iso] ? `, ${holidays[iso]}` : ""}` +
      (index.solar_off_mwh[i] > 0 ? `: ${int(index.solar_off_mwh[i])} MWh` : "");
    tip.show(value, words, x + cw / 2, y, y + ch);
    if (speak) said.textContent = `${words}. ${value}`;
  };
  const hide = () => { tip.hide(); cursor.setAttribute("visibility", "hidden"); at = null; };
  const dayAt = (e) => {
    const r = svg.getBoundingClientRect(), x = e.clientX - r.left - left, y = e.clientY - r.top;
    const k = Math.floor(y / blockH), line = Math.floor((y - k * blockH - gapY + 4) / ch);
    if (k < 0 || k >= years.length || line < 0 || line > 6 || x < 0) return null;
    const jan1 = `${years[k]}-01-01`;
    const iso = addDays(jan1, Math.floor(x / cw) * 7 + line - row(jan1));
    return iso.slice(0, 4) === String(years[k]) && iso >= index.first && iso <= last ? iso : null;
  };
  svg.addEventListener("pointermove", (e) => { const d = dayAt(e); if (d) show(d); else hide(); });
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("click", (e) => { const d = dayAt(e); if (d) onDay(d, true); });
  svg.addEventListener("blur", hide);
  svg.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -7, ArrowRight: 7, ArrowUp: -1, ArrowDown: 1 }[e.key];
    if (e.key === "Escape") return hide();
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); return onDay(at ?? day); }
    if (!step) return;
    e.preventDefault();
    const next = addDays(at ?? day, step);
    show(next < index.first ? index.first : next > last ? last : next, true);
  });
}

export const calendarLegend = (box) => classLegend(box, ENDS);

/* what the pattern says, counted from the same numbers as the squares. */
export function calendarWords(index, holidays, name, least = 20) {
  let days = 0, off = 0, restDays = 0, onRest = 0;
  index.solar_off_mwh.forEach((mwh, i) => {
    const iso = addDays(index.first, i);
    const rest = row(iso) > 4 || iso in holidays;
    days += 1;
    restDays += rest;
    if (mwh >= least) { off += 1; onRest += rest; }
  });
  if (!off) return `${name} hasn't switched off ${least} MWh of solar on any day since ${dayName(index.first)}.`;
  return `since ${dayName(index.first)}, ${name} has switched off at least ${least} MWh of solar on ${off} of ${int(days)} days. ` +
    `weekends and public holidays are ${pct(restDays / days, 0)} of all days, and ${pct(onRest / off, 0)} of the days with switched-off solar.` +
    (onRest / off > restDays / days ? " with offices and factories closed, there's less demand to use it." : "");
}
