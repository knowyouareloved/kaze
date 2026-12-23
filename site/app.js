/* kaze page: one state (area, day, half hour, view, year), and every chart draws
   itself from it. No libraries, no build step. Every text that comes from the
   data goes in through textContent.

   data/areas.json is written by `python -m kaze.publish`, the rest of data/ by
   `python -m kaze.sitedata`, except the map, which never changes.

   the state is in the address, so a link opens the same view:
     #area=tokyo&day=2026-05-05&time=10:30 */

import { $, el, pct, gwh, int, monthName, dayName, weekdayName, slotTime, addDays, solarRate } from "./js/util.js";
import { load, loadDay } from "./js/data.js";
import * as dayChart from "./js/day.js";
import { drawCalendar, calendarLegend, calendarWords, lastDay } from "./js/calendar.js";
import { drawJapan, japanLegend } from "./js/japan.js";
import { VIEWS, drawHeat, drawLegend } from "./js/heat.js";
import { drawMonths, drawRates, drawOfficial, trustWords, yearNames } from "./js/tables.js";

const state = {
  area: null, day: null, slot: null,
  picked: false,              // did the reader choose the day? then it stays when the area changes
  view: "curtailed_share", year: null, focus: null,
};
let page, days, map, index, slots;     // what's loaded; index and slots belong to the area and day on screen

const areaOf = (code) => page.areas.find((a) => a.code === code);
const entry = () => days.areas[state.area];
const slug = (a) => a.name.toLowerCase();

// ---- the address

function readUrl() {
  let hash = "";
  try { hash = decodeURIComponent(location.hash.slice(1)); } catch { /* a cut-off link like #area=%E4: open the default view */ }
  const q = new URLSearchParams(hash.includes("=") ? hash : `area=${hash}`);    // #kyushu, the old form, still works
  const out = {};
  const a = page.areas.find((x) => slug(x) === q.get("area")?.toLowerCase() && days.areas[x.code]);
  if (a) out.area = a.code;
  const e = days.areas[out.area ?? state.area ?? days.default_area], day = q.get("day") ?? "";
  if (/^\d{4}-\d\d-\d\d$/.test(day) && day >= e.first && day <= e.last) Object.assign(out, { day, picked: true });
  const t = /^([01]\d|2[0-3]):([03])0$/.exec(q.get("time") ?? "");
  if (t) out.slot = +t[1] * 2 + (t[2] === "3" ? 1 : 0);
  if (q.get("show") === "delivered") out.view = "solar_share";
  if (page.fiscal_years.includes(+q.get("year"))) out.year = +q.get("year");
  return out;
}

function writeUrl() {
  const parts = [`area=${slug(areaOf(state.area))}`, `day=${state.day}`, `time=${slotTime(state.slot)}`];
  if (state.view === "solar_share") parts.push("show=delivered");
  if (state.year !== page.fiscal_years.at(-1)) parts.push(`year=${state.year}`);
  history.replaceState(null, "", "#" + parts.join("&"));
}

// ---- drawing

function drawDaySection() {
  const a = areaOf(state.area), box = $("#day-chart");
  $("#h-day").textContent = `${a.name}, ${weekdayName(state.day)} ${dayName(state.day)}` +
    (days.holidays[state.day] ? ", a public holiday" : "");
  $("#day-words").textContent = dayChart.dayWords(slots, a.name);
  $("#day-status").textContent = dayChart.dayStatus(state.day, slots, entry(), days.settle_days);
  dayChart.drawDay(box, slots, { onSlot: setSlot });
  const range = $("#slot");
  range.max = slots.length - 1;
  drawSlot();
}

// only what depends on the half hour: this runs while the pointer moves
function drawSlot() {
  const s = slots[state.slot], range = $("#slot"), box = $("#day-chart");
  const span = `${slotTime(state.slot)} to ${slotTime(state.slot + 1)}`;
  range.value = state.slot;
  $("#biggest").disabled = state.day === entry().record.day && state.slot === entry().record.slot;
  range.setAttribute("aria-valuetext", `${span}: ${int(s.solar_off)} MW of solar switched off, ${int(s.solar)} MW delivered, demand ${int(s.demand)} MW`);
  dayChart.moveCursor(box, state.slot);
  dayChart.drawSteps($("#steps"), slots, state.slot, { focus: state.focus, onFocus: setFocus });
  dayChart.lightUp(box, state.focus);
  $("#h-balance").textContent = `every source, ${span}`;
  dayChart.drawBalance($("#balance"), slots, state.slot);
}

function drawAreaSection() {
  const a = areaOf(state.area);
  $("#h-calendar").textContent = `every day so far in ${a.name}`;
  $("#calendar-words").textContent = calendarWords(index, days.holidays, a.name);
  drawWords();
  drawMonths($("#months tbody"), a);
  for (const b of document.querySelectorAll("#rates button")) b.setAttribute("aria-current", b.dataset.code === state.area);
}

function drawDayMarks() {
  drawCalendar($("#calendar"), index, days.holidays, state.day, (d, byPointer) => openDay(d, byPointer));
  drawHeat($("#map"), areaOf(state.area), state.view, state.day, openMonth);
}

function drawJapanSection() {
  if (!map) return;
  const at = page.fiscal_years.indexOf(state.year);
  drawJapan($("#japan"), map, page.areas, days, state.year, yearNames(page)[at], state.area, (code) => go({ area: code }));
  for (const b of document.querySelectorAll("#years button")) b.setAttribute("aria-pressed", +b.dataset.year === state.year);
}

function drawViewSection() {
  const a = areaOf(state.area);
  drawHeat($("#map"), a, state.view, state.day, openMonth);
  drawLegend($("#legend"), state.view);
  $("#caption").textContent = `below: ${VIEWS[state.view].caption}. bars: the same in GWh. data to ${dayName(a.last)}.`;
  for (const b of document.querySelectorAll("[data-view]")) b.setAttribute("aria-pressed", b.dataset.view === state.view);
}

function drawWords() {
  const a = areaOf(state.area), fy = a.fiscal_years.at(-1);
  // the data may start after april (chubu), so say from when
  const april = `${fy.fiscal_year}-04`;
  const from = a.months[0].month > april ? a.months[0].month : april;
  $("#headline").textContent = fy.solar_rate === null
    ? `${a.name}: no solar data for this fiscal year yet.`
    : `${a.name}, since ${monthName(from)}: ${gwh(fy.solar_curtailed_mwh)} GWh of solar switched off. ` +
      `that's ${pct(solarRate(fy))} of what its panels could have made, on ${fy.material_days} ${fy.material_days === 1 ? "day" : "days"}.`;
}

function drawBar() {
  const date = $("#date"), last = lastDay(index);
  $("#area").value = state.area;
  Object.assign(date, { min: index.first, max: last, value: state.day });
  $("#prev").disabled = state.day <= index.first;
  $("#next").disabled = state.day >= last;
  $("#newest").disabled = state.day === last;
  $("#copy").textContent = "copy a link to this view";
}

// ---- changing something

// `aim` is where the reader is heading while files load, so three quick clicks on
// "the day before" go back three days and not one
let aim = null;
const clampDay = (d) => (d < index.first ? index.first : d > lastDay(index) ? lastDay(index) : d);
let turn = 0;

/* the one way to change area or day. it loads first and draws after, so the old
   charts stay (dimmed) until the new ones are ready. if the reader has moved on
   while something was loading, the late answer is dropped. */
async function go(change) {
  const mine = ++turn, want = { ...state, ...aim, ...change };
  aim = { area: want.area, day: want.day, picked: want.picked };
  const live = $("#live");
  live.classList.add("waiting");
  try {
    const nextIndex = await load(`data/days/${want.area}/index.json`);
    if (mine !== turn) return;
    const e = days.areas[want.area];
    if (!want.picked) want.day = e.record.day;
    index = nextIndex;
    want.day = aim.day = clampDay(want.day);
    const d = await loadDay(want.area, want.day);
    if (mine !== turn) return;
    slots = dayChart.split(d);
    // keep the half hour only if the address asked for it, else open on the peak
    want.slot = Math.min(change.slot ?? dayChart.peakSlot(slots), slots.length - 1);
  } catch (err) {
    if (mine !== turn) return;
    aim = null;
    console.error(err);
    live.classList.remove("waiting");
    $("#status").textContent = "that day didn't load. check the connection and pick it again.";
    $("#status").hidden = false;
    if (state.area) { index = await load(`data/days/${state.area}/index.json`); drawBar(); }
    return;
  }
  aim = null;
  const newArea = want.area !== state.area;
  // the charts below are drawn anew. if the keyboard was in one, put it back there
  const inChart = document.activeElement?.closest?.(".chart")?.id;
  Object.assign(state, want);
  $("#status").hidden = true;
  live.hidden = false;
  live.classList.remove("waiting");
  drawBar();
  drawDaySection();
  if (newArea) { drawAreaSection(); drawJapanSection(); drawViewSection(); }
  drawDayMarks();
  if (inChart) (document.querySelector(`#${inChart} [aria-pressed="true"]`) ?? document.querySelector(`#${inChart} svg`)).focus({ preventScroll: true });
  writeUrl();
}

const step = (n) => go({ day: addDays(aim?.day ?? state.day, n), picked: true });

let urlTimer;
function setSlot(slot) {
  if (slot === state.slot) return;
  state.slot = slot;
  drawSlot();
  clearTimeout(urlTimer);                       // browsers limit how often the address may change
  urlTimer = setTimeout(writeUrl, 250);
}

function setFocus(i) {
  state.focus = state.focus === i ? null : i;
  drawSlot();
}

// the day chart is further up, so go there, except for the keyboard: its focus
// stays in the chart and the new day is read out from the sentence above it
async function openDay(day, byPointer) {
  await go({ day, picked: true });
  if (!byPointer) return;
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  $("#day").scrollIntoView({ behavior: calm ? "auto" : "smooth" });
}

function openMonth(month, byPointer) {
  // the month's day with the most solar switched off
  const from = Math.max(0, Math.round((Date.parse(`${month}-01`) - Date.parse(index.first)) / 864e5));
  let best = null;
  for (let i = from; i < index.solar_off_mwh.length && addDays(index.first, i).startsWith(month); i++) {
    if (best === null || index.solar_off_mwh[i] > index.solar_off_mwh[best]) best = i;
  }
  if (best !== null) openDay(addDays(index.first, best), byPointer);
}

// ---- start

function wire() {
  $("#area").append(...page.areas.filter((a) => days.areas[a.code]).map((a) => el("option", { value: a.code }, a.name)));
  $("#area").addEventListener("change", (e) => go({ area: e.target.value }));
  $("#date").addEventListener("change", (e) => { if (e.target.value) go({ day: e.target.value, picked: true }); });
  $("#prev").addEventListener("click", () => step(-1));
  $("#next").addEventListener("click", () => step(1));
  $("#biggest").addEventListener("click", () => go({ picked: false }));
  $("#newest").addEventListener("click", () => go({ day: lastDay(index), picked: true }));
  $("#copy").addEventListener("click", async (e) => {
    writeUrl();
    const said = await navigator.clipboard.writeText(location.href).then(() => "link copied", () => "copy it from the address bar");
    e.target.textContent = said;
  });
  $("#slot").addEventListener("input", (e) => setSlot(+e.target.value));
  for (const b of document.querySelectorAll("[data-view]")) {
    b.addEventListener("click", () => { state.view = b.dataset.view; drawViewSection(); writeUrl(); });
  }
  const names = yearNames(page);
  $("#years").append(...page.fiscal_years.map((y, i) => {
    const b = el("button", { type: "button", "data-year": y }, names[i]);
    b.addEventListener("click", () => { state.year = y; drawJapanSection(); writeUrl(); });
    return b;
  }));
  addEventListener("hashchange", () => {
    // "skip to the data" goes to #main: a place on the page, not a view. keep the reader's day
    if (document.getElementById(location.hash.slice(1))) { if (state.area) writeUrl(); return; }
    go({ picked: false, ...readUrl() });
  });
  let w = innerWidth;
  addEventListener("resize", () => {
    if (innerWidth === w) return;
    w = innerWidth;
    drawDaySection();
    drawDayMarks();
    drawJapanSection();
  });
}

async function start() {
  const res = await fetch("data/areas.json");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  let trust;
  [page, days, map, trust] = await Promise.all([res.json(), load("data/days/index.json"),
    // the page still works without these two, so a failure only hides their part
    load("data/map.json").catch(() => null), load("data/trust.json").catch(() => null)]);
  const url = readUrl();
  state.year = url.year ?? page.fiscal_years.at(-1);
  state.view = url.view ?? state.view;
  wire();
  $("#credits").textContent = "sources: " + page.areas.map((a) => a.credit.replace(/^Source: /, "")).filter(Boolean).join(" · ");
  drawRates($("#rates"), page, days, (code) => go({ area: code }));
  calendarLegend($("#calendar-legend"));
  if (map) {
    japanLegend($("#japan-legend"));
    $("#japan-note").textContent = "the areas are the operators' supply areas, not prefectures: eastern shizuoka is Tokyo's, western fukui is Kansai's, " +
      "shodoshima is Chugoku's. borders follow whole municipalities, so a few small places that are split are drawn on one side. " +
      "southern awaji is coloured with Kansai, because the numbers suggest the operator's file counts it there. the government counts it with Shikoku. small and remote islands aren't drawn.";
    const link = el("a", { href: map.source.licence_url }, map.source.licence);
    $("#map-credit").append(`map: `, el("span", { lang: "ja" }, map.source.credit), ", ", link);
  } else $("#japan").parentElement.hidden = true;
  if (trust) {
    const names = Object.fromEntries(page.areas.map((a) => [a.code, a.name]));
    trustWords($("#trust-words"), trust, names);
    drawOfficial($("#official"), trust, { ...names, 10: "Okinawa" });
    const src = trust.official.source;
    $("#official-source").append(`solar and wind together, fiscal ${trust.official.rows[0].fiscal_year}. the government counts southern awaji with shikoku, and the operators' files most likely with kansai, so the two also have a row together. source: `,
      el("a", { href: src.url, lang: "ja" }, `${src.publisher}, ${src.title}, ${src.date}`), ".");
  } else $("#trust").hidden = true;
  // kyushu first: the area that switches off the most
  await go({ area: days.default_area, ...url });
}

start().catch((err) => {
  console.error(err);
  $("#status").textContent = "the data didn't load. try again later, or read it on github (link at the bottom of the page).";
});
