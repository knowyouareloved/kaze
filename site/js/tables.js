/* the tables: rates by area, months of one area, and the official check. */

import { el, pct, gwh, int, monthName, dayName, solarRate } from "./util.js";

export function drawMonths(body, a) {
  body.replaceChildren(...[...a.months].reverse().map((m) => {
    const tr = el("tr");
    tr.append(el("th", { scope: "row" }, monthName(m.month)), el("td", {}, gwh(m.solar_mwh)),
      el("td", {}, gwh(m.solar_curtailed_mwh)), el("td", {}, pct(solarRate(m))), el("td", {}, m.material_days));
    return tr;
  }));
}

// "so far" until some area has the whole year
export function yearNames(page) {
  const newest = page.fiscal_years.at(-1);
  const done = page.areas.some((a) => a.fiscal_years.some((r) => r.fiscal_year === newest && r.complete));
  return page.fiscal_years.map((y) => (y === newest && !done ? `${y} so far` : String(y)));
}

/* full fiscal years, then the newest two over the same dates. */
export function drawRates(table, page, days, onArea) {
  const years = page.fiscal_years, newest = years.at(-1), names = yearNames(page);
  const head = el("tr");
  head.append(el("th", { scope: "col" }, "area"));
  years.slice(0, -1).forEach((y, i) => head.append(el("th", { scope: "col" }, names[i])));
  head.append(el("th", { scope: "col", class: "first-of-pair" }, `${newest - 1}, same dates`), el("th", { scope: "col" }, names.at(-1)));
  table.querySelector("thead").replaceChildren(head);
  table.querySelector("tbody").replaceChildren(...page.areas.map((a) => {
    const tr = el("tr", { "data-code": a.code }), th = el("th", { scope: "row" });
    const b = el("button", { type: "button", "data-code": a.code }, a.name);
    b.addEventListener("click", () => onArea(a.code));
    th.append(b);
    tr.append(th);
    for (const y of years.slice(0, -1)) {
      const r = a.fiscal_years.find((f) => f.fiscal_year === y);
      tr.append(el("td", {}, r ? pct(solarRate(r), 2) : "–"));
    }
    // both from the day files, so both stop on the same date
    const pair = days.areas[a.code]?.same_days ?? [];
    const now = pair.find((r) => r.fiscal_year === newest), before = pair.find((r) => r.fiscal_year === newest - 1);
    const rate = (r) => (r && r.rate !== null ? pct(r.solar_off_mwh / (r.solar_mwh + r.solar_off_mwh), 2) : "–");
    const last = el("td", {}, rate(now));
    last.append(el("small", {}, now ? `to ${dayName(now.to).replace(/ \d{4}$/, "")}` : ""));
    tr.append(el("td", { class: "first-of-pair" }, rate(before)), last);
    return tr;
  }));
}

const VERDICT = { agrees: "agrees", differs: "differs", "no data": "no data" };

export function drawOfficial(table, trust, names) {
  const head = el("tr");
  for (const h of ["area", "kaze", "government", "result"]) head.append(el("th", { scope: "col" }, h));
  table.querySelector("thead").replaceChildren(head);
  table.querySelector("tbody").replaceChildren(...trust.official.rows.map((r) => {
    const tr = el("tr"), together = r.areas.length > 1;
    // the government prints rates to one decimal, and only energy for the pair
    const ours = r.ours_rate_pct === null ? "–" : together ? `${gwh(r.ours_curtailed_mwh)} GWh` : `${r.ours_rate_pct.toFixed(2)}%`;
    const theirs = together ? `${gwh(r.published_curtailed_mwh)} GWh`
      : r.published_rate_pct === null ? `${gwh(r.published_curtailed_mwh)} GWh` : `${r.published_rate_pct}%`;
    tr.append(el("th", { scope: "row" }, r.areas.map((c) => names[c] ?? c).join(" + ")),
      el("td", {}, ours), el("td", {}, theirs), el("td", { class: r.status === "differs" ? "odd" : "" }, VERDICT[r.status] ?? r.status));
    return tr;
  }));
}

export function trustWords(box, trust, names) {
  const rows = trust.official.rows, single = rows.filter((r) => r.areas.length === 1 && r.status !== "no data");
  const agree = single.filter((r) => r.status === "agrees").length, v = trust.revisions;
  const late = Object.values(trust.median_delay_hours);
  box.replaceChildren(
    el("p", {}, `against the government: for fiscal ${rows[0].fiscal_year}, ${agree} of ${single.length} areas give the same curtailment rate for solar and wind together. the ones that don't are in the table.`),
    el("p", {}, `against later corrections: kaze downloads the files every day and keeps every version. from ${dayName(v.first_fetch)} to ${dayName(v.last_fetch)}, ` +
      correctionWords(v, names)),
    el("p", {}, `how fresh: half of the areas publish within ${Math.max(1, Math.round(median(late)))} ${Math.round(median(late)) <= 1 ? "hour" : "hours"}. the slowest takes about ${int(Math.max(...late) / 24)} days.`));
}

function median(v) {
  const s = [...v].sort((a, b) => a - b), m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

/* what the operators changed in a month that was already over. */
export function correctionWords(v, names) {
  const older = v.older_files_changed === 0
    ? `none of the ${int(v.older_files)} older monthly files changed. ` : `${int(v.older_files_changed)} of ${int(v.older_files)} older monthly files changed. `;
  if (!v.corrected_months.length) return `no month's total has changed after it was over, and ${older}that's a short time, so it's a first sign and not a guarantee.`;
  const said = v.corrected_months.map((m) => {
    const [from, to] = m.days_after, when = to - from > 1 ? `${from} to ${to} days` : `${to} days`;
    return `${names[m.area] ?? m.area}'s ${monthName(m.month)} went from ${int(m.mwh_before)} to ${int(m.mwh_after)} MWh switched off, ${when} after the month ended`;
  });
  const most = Math.max(...v.corrected_months.map((m) => Math.abs(m.mwh_after - m.mwh_before) / m.mwh_before));
  return `operators have gone back over a finished month: ${said.join(". ")}. so the newest full month can still move, so far by up to ${pct(most, 0)}. ${older}` +
    "it's a short time to judge by.";
}
