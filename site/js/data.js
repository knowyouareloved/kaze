/* loads the files in data/ and turns the half hours back into values.
   the format is written down in kaze/sitedata.py. */

const cache = new Map();

export function load(path) {
  if (!cache.has(path)) {
    const p = fetch(path).then((res) => {
      if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
      return res.json();
    });
    p.catch(() => cache.delete(path));      // a failed download can be tried again
    cache.set(path, p);
  }
  return cache.get(path);
}

// [7806, 86, 64] → [7806, 7892, 7956]: the file stores the step from one half
// hour to the next. null means the operator left the cell blank
function undoSteps(steps) {
  let last = 0;
  return steps.map((d) => (d === null ? null : (last += d)));
}

const months = new Map();

/* one day of one area: {n, final, demand: [48 values], solar: […], …}. a series
   the operator doesn't publish is missing. n is under 48 on a day that isn't over. */
export async function loadDay(area, day) {
  const path = `data/days/${area}/${day.slice(0, 7)}.json`;
  const file = await load(path);
  if (!months.has(path)) {
    months.set(path, Object.fromEntries(Object.entries(file.series).map(([k, v]) => [k, undoSteps(v)])));
  }
  const from = (+day.slice(8, 10) - 1) * 48;
  const out = { n: Math.min(48, file.slots - from), final: file.final };
  for (const [k, v] of Object.entries(months.get(path))) out[k] = v.slice(from, from + 48);
  return out;
}
