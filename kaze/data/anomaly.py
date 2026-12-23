"""Statistical checks on the grid data: values that are allowed by the data
contract and still look wrong.

The contract (`kaze.data.contract`) is a gate made of fixed rules. A few MW of solar
at ten in the evening passes all of them, and so does a gigawatt booked in the
wrong half hour, as long as the totals add up. These checks look for that kind of
thing. They **only report**: nothing here changes, drops or fills a value, and no
load fails because of them. Whoever reads the report decides.

Two kinds of check, and it matters which one is speaking:

- **physics and arithmetic** (mostly severity `high`): true whatever the weather does.
  Panels make nothing when the sun is below the horizon; generation minus exports is
  the supply total; what one area exports another imports, so the nine areas'
  net exports sum to about zero; two half hours in a row aren't identical in every
  column.
- **unusual for this area** (severity `medium` or `low`): the value is far from what
  its neighbours in time suggest. Weather, a plant trip or a holiday can do that too,
  so these are invitations to look, not verdicts.

How "far" is measured, the same way everywhere: a check computes a deviation for
every half hour (the value minus what was expected there) and divides it by the
size that this area's own deviations exceed only once in 1,000. So a score of 1
means "happens about every three weeks here", and a check speaks up above its own
limit in `LIMITS`. No bell curve is assumed, because grid data doesn't follow one:
with the usual "3 standard deviations" Hokkaido's interconnector would raise an alarm
every other day. It also makes the yardstick robust: a handful of bad values can't
move a 1-in-1,000 quantile much, while they would blow up a standard deviation.

The limits were picked on fiscal year 2024 and measured on fiscal year 2025, by
hiding known faults in copies of the real files: `kaze.data.anomaly_eval`, results
in `data/QUALITY_EVAL.md`.

    python -m kaze.data.anomaly       # data/quality.json and data/QUALITY.md
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from kaze import calendar as kc
from kaze import sun
from kaze.grid import parse as gp

ROOT = Path(__file__).resolve().parents[2]
OUT_JSON = ROOT / "data" / "quality.json"
OUT_MD = ROOT / "data" / "QUALITY.md"

SEVERITIES = ["high", "medium", "low"]
HALF_HOUR = pd.Timedelta(minutes=30)
CONNECTED = ["01", "02", "03", "04", "05", "06", "07", "08", "09"]  # Okinawa (10) has no link to the others
RARE = 0.999            # the yardstick: a deviation this area's own data exceeds once in 1,000
OFTEN = 0.90            # the yardstick of `level_shift`: a new level bends the weekly medians on up to 14 days,
                        # and a 1-in-100-days yardstick would be made of the very fault it should catch

# how many times the yardstick a deviation must be before a check speaks up (stuck: how many equal values in a row)
LIMITS: dict[str, float] = {
    "spike": 2.5,
    "jump": 1.5,
    "level_shift": 2.5,
    "interconnector_sum": 1.0,
    "stuck": 4,
}
BALANCE_MW = 3.0        # the contract's rounding tolerance
CLOCK_MINUTES = 20.0    # a slot mix-up moves solar by 30 minutes; a week's median moves less than this by itself
SUM_HIGH = 2.0          # interconnector_sum is `high` from this score on; below it, metering noise is possible
DAYLIGHT_SHARE = 0.04   # the solar day runs from output above this share of the month's peak to output below it
NIGHT_SHARE = 0.005     # night solar above this share of the area's peak is more than a meter's noise
FROZEN_ROWS = 2         # this many rows equal to the one before, in every column that moves

SPIKE_COLUMNS = ["demand_mw", "nuclear_mw", "thermal_lng_mw", "thermal_coal_mw", "thermal_oil_mw", "thermal_other_mw",
                 "hydro_mw", "geothermal_mw", "biomass_mw", "solar_mw", "wind_mw", "interconnector_mw", "other_mw"]
SHIFT_COLUMNS = ["demand_mw", "hydro_mw", "geothermal_mw", "biomass_mw", "other_mw"]

CHECKS: dict[str, str] = {
    "balance": "generation − interconnector isn't the supply total (more than 3 MW off)",
    "frozen_rows": "a whole row repeats: every column that normally moves has the same value again",
    "night_solar": "solar output while the sun is more than 6° below the horizon over the whole area",
    "interconnector_sum": "the nine areas' net exports don't cancel out, although every export is someone's import",
    "stuck": "one value repeats in a column that otherwise changes almost every half hour",
    "spike": "one or two half hours far away from the four around them",
    "jump": "demand steps up or down in a way it doesn't at this time of day on similar days",
    "solar_clock": "the middle of the solar day has moved away from true noon for a week (a shifted clock?)",
    "level_shift": "the daily level steps up or down between one week and the next",
}


@dataclass(frozen=True)
class Alarm:
    check: str
    severity: str
    area: str
    column: str
    start: str        # first slot start, JST, "YYYY-MM-DD HH:MM"
    end: str          # last slot start
    slots: int        # half hours the check points at
    value: float      # the published value where the deviation is largest
    expected: float   # what the check expected there
    score: float      # how many times the yardstick (physics checks: the deviation in MW)
    evidence: str


# ---------------------------------------------------------------- helpers

def _stamp(t) -> str:
    return pd.Timestamp(t).strftime("%Y-%m-%d %H:%M")


def yardstick(dev: np.ndarray, q: float = RARE, floor: float = 1.0) -> float:
    """The size of deviation exceeded in a share 1 − q of cases, never below `floor` (MW).

    In a short table 1 in 1,000 can be less than one value, and the yardstick would be the
    very fault it's there to measure. So at least 5 values always stay above it."""
    d = np.abs(dev[np.isfinite(dev)])
    return max(float(np.quantile(d, max(0.0, min(q, 1 - 5 / len(d))))), floor) if len(d) else math.inf


def _runs(mask: np.ndarray, gap: int = 0) -> list[tuple[int, int]]:
    """(first, last) index of every run of True, joining runs at most `gap` False apart."""
    at = np.flatnonzero(mask)
    if not len(at):
        return []
    cut = np.flatnonzero(np.diff(at) > gap + 1)
    return list(zip(at[np.r_[0, cut + 1]], at[np.r_[cut, len(at) - 1]]))


def _around(x: np.ndarray) -> np.ndarray:
    """Median of the two values before and the two after each one (NaN near the edges)."""
    pad = np.r_[np.nan, np.nan, x, np.nan, np.nan]
    with np.errstate(all="ignore"):
        return np.median(np.stack([pad[:-4], pad[1:-3], pad[3:-1], pad[4:]]), axis=0)


def _alarm(check: str, severity: str, d: pd.DataFrame, column: str, i: int, j: int, at: int, slots: int,
           value: float, expected: float, score: float, evidence: str) -> Alarm:
    return Alarm(check, severity, str(d["area"].iat[0]), column, _stamp(d["start"].iat[i]), _stamp(d["start"].iat[j]),
                 int(slots), round(float(value), 1), round(float(expected), 1), round(float(score), 2), evidence)


def potential_solar(d: pd.DataFrame) -> np.ndarray:
    """What the panels could have delivered: output plus what was switched off."""
    return (d["solar_mw"] + d["solar_curtailed_mw"].fillna(0)).to_numpy(float)


# ---------------------------------------------------------------- physics and arithmetic

def check_balance(d: pd.DataFrame) -> list[Alarm]:
    """The sum of the parts against the published total. The evidence names the column
    whose jump away from its neighbours explains the gap best: that's where to look first."""
    r = gp.balance_residual(d).to_numpy(float)
    out = []
    for i, j in _runs(np.abs(r) > BALANCE_MW, gap=1):
        k = i + int(np.argmax(np.abs(r[i: j + 1])))
        lo, hi = max(0, i - 4), min(len(d), j + 5)
        near = np.r_[lo:i, j + 1: hi]
        guess = ""
        if len(near):
            best = (math.inf, "")
            for c in [*gp.SUPPLY_PARTS, "interconnector_mw", "supply_total_mw"]:
                x = d[c].fillna(0).to_numpy(float)
                sign = -1.0 if c in ("interconnector_mw", "supply_total_mw") else 1.0
                best = min(best, (abs(sign * (x[k] - np.median(x[near])) - r[k]), c))
            if best[0] <= 0.2 * abs(r[k]):
                guess = f". `{best[1]}` differs from the half hours around it by about as much"
        out.append(_alarm("balance", "high", d, "supply_total_mw", i, j, k, int((np.abs(r[i: j + 1]) > BALANCE_MW).sum()),
                          d["supply_total_mw"].iat[k], d["supply_total_mw"].iat[k] + r[k], abs(r[k]),
                          f"the parts add up to {r[k]:+,.0f} MW more than the published total{guess}"))
    return out


def check_frozen_rows(d: pd.DataFrame) -> list[Alarm]:
    """A feed that hangs repeats its last row. One column can stand still by chance; all
    the columns that usually move can't."""
    x = d[gp.VALUE_COLUMNS].to_numpy(float)
    same = (x[1:] == x[:-1]) | (np.isnan(x[1:]) & np.isnan(x[:-1]))
    moving = same.mean(axis=0) < 0.5
    if moving.sum() < 3:
        return []
    repeat = np.r_[False, same[:, moving].all(axis=1)]
    return [_alarm("frozen_rows", "high", d, "all columns", i, j, i, j - i + 1, d["demand_mw"].iat[i], d["demand_mw"].iat[i],
                   j - i + 1, f"{j - i + 1} half hours in a row repeat all {int(moving.sum())} columns that normally move")
            for i, j in _runs(repeat) if j - i + 1 >= FROZEN_ROWS]


def check_night_solar(d: pd.DataFrame, elevation: np.ndarray | None = None) -> list[Alarm]:
    """Solar that isn't 0 while the sun is down over the whole area, at the start and
    the end of the half hour. Nights less than two weeks apart are one alarm. `high` above
    NIGHT_SHARE of the area's peak: that's something booked as solar that isn't. `medium` for a
    smaller value that comes back at least 7 nights. `low` for the rest: a few MW, a meter's offset."""
    x = d["solar_mw"].to_numpy(float)
    if elevation is None:
        elevation = highest_sun(d)
    dark = elevation < sun.DARK_DEG
    peak = float(np.nanquantile(x, RARE)) if np.isfinite(x).any() else 0.0
    size = np.where(dark, np.abs(np.nan_to_num(x)), 0.0)
    out = []
    # large and small values separately, so a harmless offset that is always there can't hide a new large one
    for big, bad in ((True, size > NIGHT_SHARE * peak), (False, (size > 0) & (size <= NIGHT_SHARE * peak))):
        for i, j in _runs(bad, gap=14 * gp.SLOTS_PER_DAY):
            seg = np.where(bad[i: j + 1], size[i: j + 1], 0.0)
            k = i + int(np.argmax(seg))
            rows = d.iloc[i: j + 1][bad[i: j + 1]]
            nights = rows["date"].nunique()
            severity = "high" if big else "medium" if nights >= 7 else "low"
            out.append(_alarm("night_solar", severity, d, "solar_mw", i, j, k, len(rows), x[k], 0.0, abs(x[k]),
                              f"{len(rows)} of {int(dark[i: j + 1].sum())} dark half hours aren't 0, {seg.sum() / 2:,.0f} MWh, "
                              f"mostly around {rows['start'].dt.strftime('%H:%M').mode().iat[0]}; sun {elevation[k]:.0f}° at the "
                              f"largest; {int(rows['final'].sum())} of them in final files"))
    return out


def check_interconnector_sum(df: pd.DataFrame) -> list[Alarm]:
    """All areas at once: the net exports of the nine connected areas must cancel out.
    The small steady remainder (losses, metering) is taken out with a running median.
    Needs all nine, so it can't speak for months Tohoku hasn't published yet."""
    wide = df.pivot(index="start", columns="area", values="interconnector_mw")
    if any(a not in wide for a in CONNECTED):
        return []
    wide = wide[CONNECTED].dropna()
    if len(wide) < 2 * gp.SLOTS_PER_DAY:
        return []
    total = wide.sum(axis=1)
    usual = total.rolling(7 * gp.SLOTS_PER_DAY, center=True, min_periods=gp.SLOTS_PER_DAY).median()
    dev = (total - usual).to_numpy(float)
    size = yardstick(dev)
    jumps = {a: wide[a].to_numpy(float) - _around(wide[a].to_numpy(float)) for a in CONNECTED}
    out = []
    for i, j in _runs(np.abs(dev) > LIMITS["interconnector_sum"] * size, gap=1):
        k = i + int(np.argmax(np.abs(dev[i: j + 1])))
        # the area whose own jump is closest to the gap in the sum
        area = min(CONNECTED, key=lambda a: abs(np.nan_to_num(jumps[a][k], nan=math.inf) - dev[k]))
        explains = abs(jumps[area][k] - dev[k]) <= 0.35 * abs(dev[k])
        net = float(dev[i: j + 1].sum())
        swap = " the gap closes itself in the next half hour, which looks like energy booked in the wrong one." \
            if j > i and abs(net) < 0.2 * np.abs(dev[i: j + 1]).max() else ""
        row = pd.DataFrame({"area": area if explains else "all", "start": wide.index})
        value = wide[area].iat[k] if explains else total.iat[k]
        severity = "high" if abs(dev[k]) > SUM_HIGH * size else "medium"
        out.append(_alarm("interconnector_sum", severity, row, "interconnector_mw", i, j, k, j - i + 1, value,
                          value - dev[k], abs(dev[k]) / size,
                          f"net exports of the nine areas sum to {total.iat[k]:+,.0f} MW; beyond ±{size:,.0f} is a 1-in-1,000 event."
                          + (f" area {area} jumps by {jumps[area][k]:+,.0f} MW there." if explains
                             else " no single area explains it.") + swap))
    return out


# ---------------------------------------------------------------- unusual for this area

def check_stuck(d: pd.DataFrame, elevation: np.ndarray | None = None) -> list[Alarm]:
    """One column repeating a value. Only for columns where a repeat is rare (`p`, the
    share of half hours equal to the one before, below 5%): if repeats were independent, a run of n equal
    values would come up p^(n−1) of the time. Solar is only looked at with the sun up."""
    if elevation is None:
        elevation = highest_sun(d)
    out = []
    for c in SPIKE_COLUMNS:
        x = d[c].to_numpy(float)
        alive = np.isfinite(x) & (x != 0)
        if c == "solar_mw":
            alive &= elevation > 10
        same = np.r_[False, (x[1:] == x[:-1]) & alive[1:] & alive[:-1]]
        watched = int(alive.sum())
        p = same.sum() / watched if watched else 1.0
        if watched < 7 * gp.SLOTS_PER_DAY or p > 0.05:
            continue
        for i, j in _runs(same):
            n = j - i + 2  # the first of the equal values isn't "the same as before"
            chance = watched * max(p, 1 / watched) ** (n - 1)
            if n >= LIMITS["stuck"] and chance < 0.01:
                out.append(_alarm("stuck", "medium", d, c, i - 1, j, i, n, x[i], np.nan, n,
                                  f"{n} equal values in a row; here only {p:.1%} of half hours repeat the one before"))
    return out


def check_spike(d: pd.DataFrame) -> list[Alarm]:
    """A value far from the median of the two before and the two after it."""
    out = []
    for c in SPIKE_COLUMNS:
        x = potential_solar(d) if c == "solar_mw" else d[c].to_numpy(float)
        if not np.nan_to_num(x).any():
            continue
        want = _around(x)
        dev = x - want
        size = yardstick(dev, floor=max(1.0, 0.002 * float(np.nanmean(np.abs(x)))))
        for i, j in _runs(np.abs(np.nan_to_num(dev)) > LIMITS["spike"] * size, gap=1):
            k = i + int(np.argmax(np.abs(np.nan_to_num(dev[i: j + 1]))))
            what = " (output + switched off)" if c == "solar_mw" else ""
            out.append(_alarm("spike", "medium", d, c, i, j, k, j - i + 1, x[k], want[k], abs(dev[k]) / size,
                              f"{x[k]:,.0f} MW{what} between half hours of about {want[k]:,.0f}; a jump that size is "
                              f"{abs(dev[k]) / size:.1f}× what {_area(d)} sees once in 1,000 half hours"))
    return out


def _area(d: pd.DataFrame) -> str:
    return f"area {d['area'].iat[0]}"


def quiet_days(dates: np.ndarray) -> np.ndarray:
    """True for weekends, holidays, new year and obon: days whose demand looks like a sunday's."""
    try:
        cal = kc.days(dates.min(), dates.max() + pd.Timedelta(days=1).to_pytimedelta())
    except kc.CoverageError:  # past the end of the holiday list
        return np.array([x.weekday() >= 5 for x in dates])
    off = dict(zip(cal["date"], cal["day_off"] | cal["obon"]))
    return np.array([bool(off[x]) for x in dates])


def check_jump(d: pd.DataFrame) -> list[Alarm]:
    """The step from one half hour to the next, against the usual step at that time of day: the median
    over the 15 nearest days of the same kind (working day or not), in % of demand.

    Comparing the *level* with similar days was tried first. Weather moves a whole day by 10% or
    more, so even at a limit that raised 3 alarms per area and year it found only 7% of the
    planted dropouts. The step doesn't care about weather: a cold day still ramps up at 6:00 like its neighbours."""
    x = d["demand_mw"].to_numpy(float)
    step = np.r_[np.nan, np.diff(x) / x[:-1]]
    after_gap = np.r_[True, np.diff(d["start"].to_numpy()) != np.timedelta64(30, "m")]
    step[after_gap] = np.nan
    wide = pd.DataFrame({"date": d["date"], "slot": d["slot"], "s": step}).pivot(index="date", columns="slot", values="s")
    if len(wide) < 20:
        return []
    off = quiet_days(np.array(wide.index))
    want = pd.DataFrame(np.nan, index=wide.index, columns=wide.columns)
    for kind in (False, True):
        part = wide[off == kind]
        want.loc[part.index] = part.rolling(15, center=True, min_periods=4).median()
    row, col = wide.index.get_indexer(d["date"]), wide.columns.get_indexer(d["slot"])
    usual = want.to_numpy()[row, col]
    dev = np.nan_to_num(step - usual)
    size = yardstick(dev, floor=0.005)
    out = []
    for i, j in _runs(np.abs(dev) > LIMITS["jump"] * size, gap=1):
        k = i + int(np.argmax(np.abs(dev[i: j + 1])))
        out.append(_alarm("jump", "medium", d, "demand_mw", i, j, k, j - i + 1, x[k], x[k - 1] * (1 + usual[k]),
                          abs(dev[k]) / size, f"demand moves {step[k]:+.1%} in half an hour; at {_stamp(d['start'].iat[k])[-5:]} "
                          f"on similar days it moves {usual[k]:+.1%}"))
    return out


def daylight_middle(power: np.ndarray) -> np.ndarray:
    """days × 48 half hours of potential solar -> clock hour halfway between the moment output rises
    above DAYLIGHT_SHARE of the month's peak and the moment it falls below. NaN on days too dark to tell."""
    peak = pd.Series(power.max(axis=1)).rolling(31, center=True, min_periods=5).max().to_numpy()
    out = np.full(len(power), np.nan)
    for n, (p, top) in enumerate(zip(power, peak)):
        limit = DAYLIGHT_SHARE * top
        up = np.flatnonzero(p > limit)
        if not limit > 0 or len(up) < 6 or up[0] == 0 or up[-1] == len(p) - 1:
            continue
        i, j = up[0], up[-1]
        # straight line between the two half hours around each crossing; a slot's average belongs to its middle
        rise = i - (p[i] - limit) / (p[i] - p[i - 1])
        fall = j + (p[j] - limit) / (p[j] - p[j + 1])
        out[n] = (rise + fall) / 4 + 0.25
    return out


def check_solar_clock(d: pd.DataFrame) -> list[Alarm]:
    """The middle of the solar day against true solar noon, as the median of a week.

    If an operator switched TIME from the start of a slot to its end, the middle would jump by
    30 minutes and nothing else in the file would look odd. The middle is taken between first and
    last light instead of from all the energy: clouds at 3 pm shift the energy, not the sunset."""
    from kaze.weather.points import load_points
    pot = np.clip(np.nan_to_num(potential_solar(d)), 0, None)
    wide = pd.DataFrame({"date": d["date"], "slot": d["slot"], "p": pot}).pivot(index="date", columns="slot", values="p")
    wide = wide.dropna()
    if len(wide) < 28 or wide.shape[1] != gp.SLOTS_PER_DAY:
        return []
    lon = float(np.mean([p.lon for p in load_points(area=d["area"].iat[0])]))
    minutes = pd.Series(daylight_middle(wide.to_numpy()) - sun.solar_noon_hour(wide.index, lon)) * 60
    week = minutes.rolling(7, center=True, min_periods=4).median()
    usual = float(minutes.median())
    dev = np.nan_to_num((week - usual).to_numpy(float))
    out = []
    dates, day = np.array(wide.index), d["date"].to_numpy()
    for i, j in _runs(np.abs(dev) > CLOCK_MINUTES, gap=3):
        k = i + int(np.argmax(np.abs(dev[i: j + 1])))
        rows = np.flatnonzero((day >= dates[i]) & (day <= dates[j]))
        out.append(_alarm("solar_clock", "medium", d, "solar_mw", rows[0], rows[-1], rows[0], len(rows), week.iat[k], usual,
                          abs(dev[k]) / CLOCK_MINUTES, f"the middle of the solar day is {week.iat[k]:+.0f} min from solar noon, here it's "
                          f"usually {usual:+.0f} min (week's median, {j - i + 1} day(s) in a row)"))
    return out


def check_level_shift(d: pd.DataFrame) -> list[Alarm]:
    """The median of the next seven days against the median of the seven before. Seven, so
    both sides hold one weekend. If another column steps the other way by the same amount on
    that day, something was moved between columns (relabelled), which the totals can't show."""
    n = d.groupby("date")["slot"].count()
    daily = d.groupby("date")[gp.VALUE_COLUMNS].mean()[n == gp.SLOTS_PER_DAY]
    if len(daily) < 28:
        return []
    before = daily.shift(1).rolling(7).median()
    after = daily[::-1].rolling(7).median()[::-1]
    step = after - before
    row_of = d.reset_index(drop=True).groupby("date").indices
    sizes = {c: yardstick(step[c].to_numpy(float), OFTEN, floor=max(1.0, 0.01 * float(daily[c].abs().mean())))
             for c in gp.SUPPLY_PARTS}
    out = []
    for c in SHIFT_COLUMNS:
        x = step[c].to_numpy(float)
        if not np.nan_to_num(daily[c]).any():
            continue
        size = yardstick(x, OFTEN, floor=max(1.0, 0.01 * float(daily[c].abs().mean())))
        score = np.abs(np.nan_to_num(x)) / size
        for i, j in _runs(score > LIMITS["level_shift"], gap=3):
            k = i + int(np.argmax(score[i: j + 1]))
            # an equal and opposite step only means something if it's a rare one for that column too
            twin = [o for o in gp.SUPPLY_PARTS if o != c and abs(step[o].iat[k] + x[k]) < 0.2 * abs(x[k])
                    and abs(step[o].iat[k]) > 0.75 * sizes[o]]
            rows = row_of[daily.index[k]]
            note = f". `{twin[0]}` steps the other way by {step[twin[0]].iat[k]:+,.0f} MW: relabelled?" if twin else ""
            out.append(_alarm("level_shift", "medium" if twin else "low", d, c, rows[0], rows[-1], rows[0], len(rows),
                              after[c].iat[k], before[c].iat[k], score[k],
                              f"weekly level {before[c].iat[k]:,.0f} → {after[c].iat[k]:,.0f} MW from this day{note}"))
    return out


# ---------------------------------------------------------------- all of them

def highest_sun(d: pd.DataFrame) -> np.ndarray:
    """The highest the sun gets during each slot over the area's points (start or end of the slot)."""
    t = pd.DatetimeIndex(d["start"])
    area = str(d["area"].iat[0])
    return np.maximum(sun.area_elevation(t, area), sun.area_elevation(t + HALF_HOUR, area))


PER_AREA: list[Callable[[pd.DataFrame], list[Alarm]]] = [
    check_balance, check_frozen_rows, check_spike, check_jump, check_solar_clock, check_level_shift]


def scan(df: pd.DataFrame, elevations: dict[str, np.ndarray] | None = None) -> list[Alarm]:
    """Every check on a tidy grid table (`kaze.data.load()`), worst first. `df` is only read.
    `elevations` can bring each area's `highest_sun` along (it only depends on the clock)."""
    out: list[Alarm] = []
    for area, d in df.groupby("area", sort=True):
        d = d.sort_values("start").reset_index(drop=True)
        up = highest_sun(d) if elevations is None else elevations[str(area)]
        for f in PER_AREA:
            out += f(d)
        out += check_night_solar(d, up) + check_stuck(d, up)
    out += check_interconnector_sum(df)
    order = {c: i for i, c in enumerate(CHECKS)}
    return sorted(out, key=lambda a: (SEVERITIES.index(a.severity), order[a.check], a.area, a.start, a.column))


# ---------------------------------------------------------------- report

def build(df: pd.DataFrame | None = None) -> dict:
    """The report as one dict: per area the number of alarms by severity and check, then every alarm."""
    from kaze.grid.fetch import AREAS
    if df is None:
        from kaze.data import store as ds
        good = [a for a, why in ds.areas().items() if why is None]
        # check=False: a table that breaks the contract is exactly what someone wants to see here
        df = ds.load(good, check=False)
    alarms = scan(df)
    areas = {}
    for area, d in df.groupby("area", sort=True):
        mine = [a for a in alarms if a.area == area]
        areas[str(area)] = {
            "name": AREAS[str(area)].name if str(area) in AREAS else str(area), "rows": len(d),
            "years": round(len(d) / gp.SLOTS_PER_DAY / 365.25, 2), "last_slot": _stamp(d["start"].max()),
            "severity": {s: sum(a.severity == s for a in mine) for s in SEVERITIES},
            "checks": {c: sum(a.check == c for a in mine) for c in CHECKS}}
    wide = df.pivot(index="start", columns="area", values="interconnector_mw")
    nine = wide.reindex(columns=CONNECTED).dropna()
    s = nine.sum(axis=1)
    return {
        "checks": CHECKS, "limits": LIMITS, "areas": areas,
        "interconnector_sum": {"half_hours": len(s), "median_mw": round(float(s.median()), 1),
                               "p1_mw": round(float(s.quantile(0.01)), 1), "p99_mw": round(float(s.quantile(0.99)), 1),
                               "last_slot": _stamp(s.index.max())} if len(s) else None,
        "alarms": [asdict(a) for a in alarms],
    }


def _num(x: float) -> str:
    return "" if x is None or not math.isfinite(x) else f"{x:,.0f}"


def report_md(rep: dict, newest: int = 25) -> str:
    """The report as markdown (generated; edit the code, not the file)."""
    areas, alarms = rep["areas"], rep["alarms"]
    L = ["# data quality: what the contract lets through", "",
         "_generated by `python -m kaze.data.anomaly`; don't edit by hand. every alarm: `data/quality.json`. how the "
         "checks work: `kaze/data/anomaly.py`. how often they're right: [`QUALITY_EVAL.md`](QUALITY_EVAL.md)._", "",
         "the [data contract](CONTRACT.md) stops a load when a rule is broken. these checks never stop or change "
         "anything: they point at values that are allowed and still look odd, with the evidence. **high** means it "
         "contradicts physics or arithmetic. **medium** and **low** mean unusual for that area, which weather and plant "
         "outages can also do, so expect false alarms there.", "",
         "## alarms per area", "",
         "| area | years of data | " + " | ".join(SEVERITIES) + " | " + " | ".join(f"`{c}`" for c in CHECKS) + " |",
         "|---|---:|" + "---:|" * (len(SEVERITIES) + len(CHECKS))]
    L += [f"| {a} {i['name']} | {i['years']} | " + " | ".join(str(i["severity"][s] or "") for s in SEVERITIES) + " | "
          + " | ".join(str(i["checks"][c] or "") for c in CHECKS) + " |" for a, i in areas.items()]
    L += ["", "| check | what it means |", "|---|---|"] + [f"| `{c}` | {t} |" for c, t in rep["checks"].items()]
    s = rep["interconnector_sum"]
    if s:
        L += ["", f"**do the areas agree with each other?** on {s['half_hours']:,} half hours with all nine connected areas "
              f"(until {s['last_slot']}), their net exports sum to {s['median_mw']:g} MW in the median, and to between "
              f"{s['p1_mw']:g} and {s['p99_mw']:g} MW on 98% of them. nine operators publish these numbers separately, so "
              "this is the strongest outside check kaze has on them."]
    names = {a: i["name"] for a, i in areas.items()} | {"all": "areas"}

    def table(rows: list[dict]) -> list[str]:
        return ["| area | check | column | from (JST) | to | half hours | value MW | expected | evidence |",
                "|---|---|---|---|---|---:|---:|---:|---|"] + [
            f"| {a['area']} {names[a['area']]} | `{a['check']}` | `{a['column']}` | {a['start']} | {a['end']} "
            f"| {a['slots']:,} | {_num(a['value'])} | {_num(a['expected'])} | {a['evidence']} |" for a in rows]
    high = [a for a in alarms if a["severity"] == "high"]
    L += ["", f"## high ({len(high)})", "", *(table(high) if high else ["none."])]
    rest = sorted((a for a in alarms if a["severity"] == "medium"), key=lambda a: a["start"], reverse=True)
    L += ["", f"## medium, newest {min(newest, len(rest))} of {len(rest)}", "",
          *(table(rest[:newest]) if rest else ["none."]), "",
          f"{sum(a['severity'] == 'low' for a in alarms)} low alarms are only in the json.", ""]
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Statistical checks on the grid data. Reports only, always exits 0.")
    ap.add_argument("--out-json", type=Path, default=OUT_JSON)
    ap.add_argument("--out-md", type=Path, default=OUT_MD)
    args = ap.parse_args(argv)
    from kaze.grid.revisions import _dumps
    rep = build()
    text = _dumps(rep).replace(": NaN", ": null")
    json.loads(text)
    args.out_json.write_text(text + "\n", encoding="utf-8")
    args.out_md.write_text(report_md(rep), encoding="utf-8")
    print(f"wrote {args.out_json}\nwrote {args.out_md}")
    for a, i in rep["areas"].items():
        print(f"area {a} {i['name']:<9} " + "  ".join(f"{s} {i['severity'][s]:>3}" for s in SEVERITIES))
    for a in rep["alarms"]:
        if a["severity"] == "high":
            print(f"  high [{a['check']}] {a['area']} {a['start']} → {a['end']}: {a['evidence']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
