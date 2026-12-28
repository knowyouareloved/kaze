"""Sun geometry and clear-sky irradiance with pvlib (day 19).

For any place and any interval, how high the sun stands and how much sunshine
a cloudless sky would bring. Divided into what was measured (or forecast),
that gives the **clear-sky index** kt* = GHI ÷ clear-sky GHI: about 1 on a
clear day, near 0 under thick cloud. It takes the sun's daily and yearly path
out of the weather, which is what a model of clouds needs.

What is used, and why:

- **sun position:** pvlib's NREL SPA (`nrel_numpy`, Reda & Andreas 2004), with
  refraction from the air pressure at the cell's height (`alt2pres`) and 12 °C.
  `tests/test_physics_clearsky.py` checks it against the SPA paper's own
  example as pvlib's tests use it, and against kaze's first-principles
  `kaze/sun.py` (day v2), which needs no library.
- **clear-sky model:** Ineichen–Perez, the one pvlib uses by default, with
  the Linke turbidity (how hazy a cloudless sky is) from pvlib's monthly
  climatology at the cell, interpolated by day. A climatology isn't the haze of
  that day: after a dusty spring day or in a very clean winter, a real clear sky
  can be brighter or darker than this one, so kt* above 1 happens (also when
  sunlight is reflected off the edges of clouds) and isn't clipped.
- **intervals, not instants:** a grid slot is the mean over 30 minutes, an
  Open-Meteo hour the mean over the hour that *ends* at its label. Near sunrise
  the sun's value at one instant is far from the interval's mean, so every
  value here is the mean of samples every `step` (default 5 minutes, at the
  middle of each step) inside the interval. The geometry is also given at the
  interval's middle, and `sun_up` is the share of samples with the sun above
  the horizon.
- **where:** the weather point's grid cell (latitude, longitude and height of
  the cell Open-Meteo answered with, kept in the raw manifest), so the clear sky
  is for the same place as the weather.
- **kt\\*:** NaN where the clear-sky GHI of the interval is below
  `MIN_CLEARSKY_WM2` (20 W/m²): around sunrise and sunset a ratio of two tiny
  numbers says nothing.

Matching the hourly weather to the 30-minute slots is `kaze.align` (day 21); this
module only computes each on its own convention.

    from kaze.physics import clearsky as cs
    cs.slots(starts, lat=33.5, lon=130.5, altitude=8)       # grid slots, by slot start
    cs.hours_ending(labels, lat=33.5, lon=130.5, altitude=8)  # Open-Meteo hours, by label
    cs.add_clearsky(load_observed(area="09"))                # + cs_ghi_wm2, kt, … per row
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pvlib
from pvlib.location import Location

from kaze.errors import KazeError
from kaze.weather import parse as wpp
from kaze.weather import points as wp

JST = "Asia/Tokyo"
MODEL = "ineichen"
STEP = pd.Timedelta("5min")
SLOT = pd.Timedelta("30min")
HOUR = pd.Timedelta("1h")
MIN_CLEARSKY_WM2 = 20.0
OBS_MANIFEST = wpp.RAW / "manifest.json"
# columns `intervals()` adds, all means over the interval except the *_mid ones
COLUMNS = ["elev_mid_deg", "azimuth_mid_deg", "sun_up", "toa_wm2", "cs_ghi_wm2", "cs_dni_wm2", "cs_dhi_wm2",
           "linke"]
WEIGHTED = ["sun_up", "toa_wm2", "cs_ghi_wm2", "cs_dni_wm2", "cs_dhi_wm2"]


class ClearSkyError(KazeError, ValueError):
    """The clear sky can't be computed for what was asked."""


def _times(when) -> pd.DatetimeIndex:
    t = pd.DatetimeIndex(when)
    if t.tz is None:
        raise ClearSkyError("times have no timezone; say JST or UTC")
    return t


def position(when, lat: float, lon: float, altitude: float = 0.0, **kwargs) -> pd.DataFrame:
    """pvlib's solar position (NREL SPA) at timezone-aware instants: apparent_elevation
    (with refraction), elevation (without), apparent_zenith, zenith, azimuth (degrees,
    0 = north, 90 = east). Extra keywords go to `pvlib.solarposition.get_solarposition`."""
    t = _times(when)
    return Location(lat, lon, tz=JST, altitude=altitude).get_solarposition(t, **kwargs)


def linke(when, lat: float, lon: float) -> pd.Series:
    """Linke turbidity from pvlib's monthly climatology at this place, interpolated by day."""
    return pvlib.clearsky.lookup_linke_turbidity(_times(when), lat, lon)


def instant(when, lat: float, lon: float, altitude: float = 0.0, *, linke_turbidity=None,
            dni_extra=None) -> pd.DataFrame:
    """Clear-sky irradiance at instants: ghi, dni, dhi (W/m², Ineichen), toa (sunshine on a
    horizontal surface at the top of the atmosphere), apparent_elevation, azimuth, linke.
    `linke_turbidity` (default: the climatology) and `dni_extra` (default: the sun's
    distance on that date) can be fixed, e.g. to reproduce a published example."""
    t = _times(when)
    loc = Location(lat, lon, tz=JST, altitude=altitude)
    sp = loc.get_solarposition(t)
    lt = linke(t, lat, lon) if linke_turbidity is None else pd.Series(linke_turbidity, index=t, dtype=float)
    extra = pvlib.irradiance.get_extra_radiation(t) if dni_extra is None else pd.Series(dni_extra, index=t,
                                                                                         dtype=float)
    sky = loc.get_clearsky(t, model=MODEL, solar_position=sp, linke_turbidity=lt, dni_extra=extra)
    cos_z = np.cos(np.radians(sp["zenith"].to_numpy()))
    toa = extra.to_numpy() * np.clip(cos_z, 0.0, None)
    return pd.DataFrame({"ghi": sky["ghi"].to_numpy(), "dni": sky["dni"].to_numpy(), "dhi": sky["dhi"].to_numpy(),
                         "toa": toa, "apparent_elevation": sp["apparent_elevation"].to_numpy(),
                         "azimuth": sp["azimuth"].to_numpy(), "linke": lt.to_numpy()}, index=t)


def _steps(length: pd.Timedelta, step: pd.Timedelta) -> int:
    n = length / step if step > pd.Timedelta(0) else 0.0
    if n < 1 or abs(n - round(n)) > 1e-9:
        raise ClearSkyError(f"step {step} doesn't divide the interval {length}")
    return int(round(n))


def intervals(starts, lat: float, lon: float, altitude: float = 0.0, *, length=SLOT, step=STEP) -> pd.DataFrame:
    """One row per interval [start, start + length): its middle's sun elevation and azimuth,
    and the interval's mean of sun_up (share of the time the sun is above the horizon), toa,
    clear-sky GHI, DNI, DHI and the Linke turbidity, from samples in the middle of every `step`."""
    t0 = _times(starts)
    length, step = pd.Timedelta(length), pd.Timedelta(step)
    n = _steps(length, step)
    # integer nanoseconds: pandas may store times in µs, so say the unit
    start_ns = t0.tz_convert("UTC").as_unit("ns").asi8
    offsets_ns = ((np.arange(n) + 0.5) * step.as_unit("ns").value).astype("int64")
    samples = pd.DatetimeIndex((start_ns[:, None] + offsets_ns[None, :]).ravel().astype("datetime64[ns]"))
    samples = samples.tz_localize("UTC").tz_convert(t0.tz)
    sky = instant(samples, lat, lon, altitude)

    def mean(col: str) -> np.ndarray:
        return sky[col].to_numpy().reshape(len(t0), n).mean(axis=1)

    up = (sky["apparent_elevation"].to_numpy() > 0).reshape(len(t0), n).mean(axis=1)
    mid = position(t0 + length / 2, lat, lon, altitude)
    out = pd.DataFrame({"start": t0, "end": t0 + length,
                        "elev_mid_deg": mid["apparent_elevation"].to_numpy(),
                        "azimuth_mid_deg": mid["azimuth"].to_numpy(), "sun_up": up,
                        "toa_wm2": mean("toa"), "cs_ghi_wm2": mean("ghi"), "cs_dni_wm2": mean("dni"),
                        "cs_dhi_wm2": mean("dhi"), "linke": mean("linke")})
    return out.reset_index(drop=True)


def slots(starts, lat: float, lon: float, altitude: float = 0.0, *, step=STEP) -> pd.DataFrame:
    """The grid's 30-minute slots, labelled by slot start (the store's `start`)."""
    return intervals(starts, lat, lon, altitude, length=SLOT, step=step)


def hours_ending(labels, lat: float, lon: float, altitude: float = 0.0, *, step=STEP) -> pd.DataFrame:
    """Open-Meteo's hours: the label is the end of the hour the radiation is averaged over.
    Same columns as `intervals()` plus `time` = the label."""
    t = _times(labels)
    out = intervals(t - HOUR, lat, lon, altitude, length=HOUR, step=step)
    out.insert(0, "time", t)
    return out


def clearsky_index(ghi, cs_ghi, min_clearsky: float = MIN_CLEARSKY_WM2) -> np.ndarray:
    """kt* = ghi ÷ clear-sky ghi, NaN where the clear sky is below `min_clearsky` or ghi is missing."""
    g = np.asarray(ghi, dtype=float)
    c = np.asarray(cs_ghi, dtype=float)
    if g.shape != c.shape:
        raise ClearSkyError(f"ghi and clear-sky ghi differ in shape: {g.shape} vs {c.shape}")
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(c >= min_clearsky, g / c, np.nan)


def cells(manifest: Path = OBS_MANIFEST) -> dict[tuple[str, str], tuple[float, float, float]]:
    """(area, point) -> the grid cell (lat, lon, height in m) Open-Meteo answered with, from
    the raw manifest. A point whose cell changed between files is an error, not averaged."""
    raw = json.loads(Path(manifest).read_text(encoding="utf-8"))
    out: dict[tuple[str, str], tuple[float, float, float]] = {}
    for key, entry in sorted(raw.items()):
        grid = entry.get("grid") if isinstance(entry, dict) else None
        if not entry.get("ok") or not grid:
            continue
        area, point = key.split("/")[:2]
        cell = tuple(float(x) for x in grid)
        if out.setdefault((area, point), cell) != cell:
            raise ClearSkyError(f"{area}/{point}: the grid cell changed between files "
                                f"({out[(area, point)]} vs {cell}, {key})")
    return out


def _cell(where: dict, area: str, point: str) -> tuple[float, float, float]:
    try:
        return where[(area, point)]
    except KeyError:
        raise ClearSkyError(f"no grid cell for {area}/{point}: it has no raw file in the manifest") from None


def add_clearsky(obs: pd.DataFrame, where: dict | None = None, *, step=STEP,
                 min_clearsky: float = MIN_CLEARSKY_WM2) -> pd.DataFrame:
    """The observed hourly table (`load_observed()`) with the clear sky of each row's hour
    (the hour ending at `time`) at its point's cell, and `kt` = ghi_wm2 ÷ cs_ghi_wm2."""
    where = cells() if where is None else where
    parts = []
    for (area, point), g in obs.groupby(["area", "point"], sort=True):
        lat, lon, alt = _cell(where, str(area), str(point))
        sky = hours_ending(pd.DatetimeIndex(g["time"]), lat, lon, alt, step=step)
        part = g.copy()
        for c in COLUMNS:
            part[c] = sky[c].to_numpy()
        parts.append(part)
    if not parts:
        out = obs.copy()
        for c in COLUMNS:
            out[c] = pd.Series(dtype="float64")
        out["kt"] = pd.Series(dtype="float64")
        return out
    out = pd.concat(parts).sort_index()
    out["kt"] = clearsky_index(out["ghi_wm2"], out["cs_ghi_wm2"], min_clearsky)
    return out


def point_slots(starts, area: str, where: dict | None = None, *, step=STEP) -> pd.DataFrame:
    """`slots()` for every weather point of an area, long: time (= slot start), area, point, …"""
    where = cells() if where is None else where
    frames = []
    for p in wp.load_points(area=area):
        lat, lon, alt = _cell(where, p.area, p.id)
        s = slots(starts, lat, lon, alt, step=step)
        s.insert(0, "point", p.id)
        s.insert(0, "area", p.area)
        frames.append(s.rename(columns={"start": "time"}))
    if not frames:
        raise ClearSkyError(f"area {area!r} has no weather points")
    return pd.concat(frames, ignore_index=True)


def area_slots(starts, area: str, weights: pd.DataFrame, where: dict | None = None, *, step=STEP) -> pd.DataFrame:
    """The area's clear sky per grid slot: its points' slot means weighted like the day 18
    index (`kaze.weather.index.load_weights()`), so it can sit next to the area's solar output.
    Columns: start, area, sun_up, toa_wm2, cs_ghi_wm2, cs_dni_wm2, cs_dhi_wm2, coverage, points."""
    from kaze.weather import index as wi
    long = point_slots(starts, area, where, step=step)
    w = weights[weights["area"] == area]
    out = wi.area_index(long[["time", "area", "point", *WEIGHTED]], w, columns=WEIGHTED)
    return out.rename(columns={"time": "start"})
