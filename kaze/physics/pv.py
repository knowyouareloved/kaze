"""A simple PV model: weather → expected solar output per kW of capacity (day 20).

For every weather point and hour, what one kW of the area's solar would give,
then the points weighted like day 18's index. `kaze.physics.baseline` scales
that to megawatts from each area's own history. No machine learning: every
step is a written-down physical assumption, and each one is a knob.

The chain, per point and Open-Meteo hour (the hour *ending* at the label):

1. **sun geometry** at the middle of the hour, at the point's ERA5 grid cell
   (`kaze.physics.clearsky.position`, day 19's NREL SPA). The archived forecasts use
   the same cells: MSM's own cell is a few km away at most, which changes the
   sun's position by far less than the forecast error.
2. **plane of array** (POA): pvlib's isotropic sky model turns GHI, DNI and DHI
   into the sunshine on a panel tilted `TILT_DEG` towards `AZIMUTH_DEG` with
   ground albedo `ALBEDO`. Where the sun is below the horizon at the middle of
   the hour (the sunrise and sunset hours) POA is taken as GHI, because the
   geometry at one instant says nothing about the part of the hour the sun was up.
   kaze doesn't know how Japan's panels are mounted: 20° south is an
   **assumption** (a common angle for fixed ground-mounted panels), and the
   report shows what flat panels would give instead.
3. **cell temperature:** pvlib's Faiman model with its default coefficients
   and an assumed wind of `WIND_MS` (the weather files have no wind).
4. **DC power per kW of panels:** PVWatts, POA/1000 × (1 + γ (T_cell − 25 °C)),
   γ = `GAMMA_PDC` (a typical crystalline silicon value, assumed).
5. **inverter limit** (optional, `Setup(dcac=…)`): solar farms often have more
   panel kW than inverter kW, so on a bright noon the output is capped. With a
   DC/AC ratio r, the output per kW of inverter is min(DC per kW × r, 1). The
   FIT/FIP list has panels and output per prefecture (day 17), but its ratios
   run from 1.15 to 12.9 because some facilities list panels of more than 3×
   their output (kept as published, `data/capacity/CAPACITY.md`), so a
   prefecture's own ratio isn't used. The default is **no limit**; the report
   shows the result with the median prefecture ratio instead.

`pv_pu` is a per-unit number (0 at night, about 0.7–1 at a clear noon). Losses
that don't change with the weather (inverter efficiency, soiling, wiring, the
rooftops the list doesn't have) aren't modelled: the scale fitted to history
absorbs them.

    from kaze.physics import pv
    w = load_weights()                                 # day 18's capacity weights
    pts = pv.point_output(load_observed(area="09"))    # pv_pu per point and hour
    area = pv.area_output(pts, w)                      # pv_pu per area and hour
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd
import pvlib

from kaze.errors import KazeError
from kaze.physics import clearsky as cs
from kaze.weather import index as wi

TILT_DEG = 20.0
AZIMUTH_DEG = 180.0
ALBEDO = 0.2
WIND_MS = 1.0
GAMMA_PDC = -0.004
GEOMETRY = ["elev_mid_deg", "azimuth_mid_deg"]
NEEDS = ["ghi_wm2", "dni_wm2", "dhi_wm2", "temp_c"]


class PVError(KazeError, ValueError):
    """The PV model got inputs it can't use."""


@dataclass(frozen=True)
class Setup:
    """The assumptions, in one place, so a report can print them and a test can change one."""
    tilt_deg: float = TILT_DEG
    azimuth_deg: float = AZIMUTH_DEG
    albedo: float = ALBEDO
    wind_ms: float = WIND_MS
    gamma_pdc: float = GAMMA_PDC
    dcac: float | None = None

    def describe(self) -> str:
        return ", ".join(f"{k} = {v}" for k, v in asdict(self).items())


DEFAULT = Setup()


def poa(ghi, dni, dhi, elev_deg, azimuth_deg, *, tilt_deg: float = TILT_DEG,
        surface_azimuth_deg: float = AZIMUTH_DEG, albedo: float = ALBEDO) -> np.ndarray:
    """Sunshine on the tilted panel (W/m²), isotropic sky. GHI where the sun is down."""
    ghi, dni, dhi = (np.asarray(x, dtype=float) for x in (ghi, dni, dhi))
    elev = np.asarray(elev_deg, dtype=float)
    az = np.asarray(azimuth_deg, dtype=float)
    if not (ghi.shape == dni.shape == dhi.shape == elev.shape == az.shape):
        raise PVError("poa: inputs differ in shape")
    tot = pvlib.irradiance.get_total_irradiance(tilt_deg, surface_azimuth_deg, 90.0 - elev, az, dni, ghi, dhi,
                                                albedo=albedo, model="isotropic")
    out = np.asarray(tot["poa_global"], dtype=float)
    out = np.where(elev > 0, out, ghi)
    return np.clip(out, 0.0, None)


def cell_temp(poa_wm2, temp_c, wind_ms: float = WIND_MS) -> np.ndarray:
    """Faiman cell temperature (°C) with pvlib's default u0, u1."""
    return np.asarray(pvlib.temperature.faiman(np.asarray(poa_wm2, dtype=float), np.asarray(temp_c, dtype=float),
                                               wind_speed=wind_ms), dtype=float)


def dc_per_kw(poa_wm2, t_cell, gamma_pdc: float = GAMMA_PDC) -> np.ndarray:
    """PVWatts DC output per kW of panels (per unit), never below 0."""
    p = pvlib.pvsystem.pvwatts_dc(np.asarray(poa_wm2, dtype=float), np.asarray(t_cell, dtype=float), 1.0, gamma_pdc)
    return np.clip(np.asarray(p, dtype=float), 0.0, None)


def ac_per_kw(dc_pu, dcac) -> np.ndarray:
    """Per kW of grid-side output: DC per kW of panels × panels/output, capped at 1."""
    r = np.asarray(dcac, dtype=float)
    if np.any(~np.isfinite(r) | (r <= 0)):
        raise PVError("DC/AC ratio must be finite and > 0")
    return np.minimum(np.asarray(dc_pu, dtype=float) * r, 1.0)


def per_unit(df: pd.DataFrame, setup: Setup = DEFAULT) -> np.ndarray:
    """pv_pu for rows that already carry the weather and the geometry (`geometry()`)."""
    missing = [c for c in [*NEEDS, *GEOMETRY] if c not in df.columns]
    if missing:
        raise PVError(f"per_unit: missing column(s) {missing}")
    g = poa(df["ghi_wm2"], df["dni_wm2"], df["dhi_wm2"], df["elev_mid_deg"], df["azimuth_mid_deg"],
            tilt_deg=setup.tilt_deg, surface_azimuth_deg=setup.azimuth_deg, albedo=setup.albedo)
    dc = dc_per_kw(g, cell_temp(g, df["temp_c"], setup.wind_ms), setup.gamma_pdc)
    out = dc if setup.dcac is None else ac_per_kw(dc, np.full(len(dc), setup.dcac))
    bad = df[NEEDS].isna().any(axis=1).to_numpy()
    return np.where(bad, np.nan, out)


# ------------------------------------------------------------------ points and areas

def geometry(labels, where: dict | None = None, area: str = "", point: str = "") -> pd.DataFrame:
    """Sun at the middle of each Open-Meteo hour (label = end, so label − 30 min) at the
    point's cell: the same `position()` day 19 uses, one instant per hour."""
    where = cs.cells() if where is None else where
    lat, lon, alt = cs._cell(where, area, point)
    t = pd.DatetimeIndex(labels)
    pos = cs.position(t - cs.HOUR / 2, lat, lon, alt)
    return pd.DataFrame({"time": t, "elev_mid_deg": pos["apparent_elevation"].to_numpy(),
                         "azimuth_mid_deg": pos["azimuth"].to_numpy()})


def point_output(df: pd.DataFrame, setup: Setup = DEFAULT, *, where: dict | None = None,
                 geo: dict | None = None) -> pd.DataFrame:
    """`df` (observed or forecast, long by point) with `pv_pu` per row.

    `geo` caches the geometry per (area, point): a dict that gets filled, so the
    observed and the forecast tables don't compute the same sun twice."""
    if df.empty:
        return df.assign(pv_pu=pd.Series(dtype="float64"))
    where = cs.cells() if where is None and geo is None else where
    geo = {} if geo is None else geo
    parts = []
    for (area, point), g in df.groupby(["area", "point"], sort=True):
        key = (str(area), str(point))
        labels = pd.DatetimeIndex(g["time"].unique())
        have = geo.get(key)
        todo = labels if have is None else labels.difference(pd.DatetimeIndex(have["time"]))
        if len(todo):
            if where is None:
                where = cs.cells()
            new = geometry(todo, where, *key)
            have = new if have is None else pd.concat([have, new], ignore_index=True)
            geo[key] = have
        part = g.merge(have, on="time", how="left")
        part["pv_pu"] = per_unit(part, setup)
        parts.append(part.drop(columns=GEOMETRY))
    return pd.concat(parts, ignore_index=True)


def area_output(pts: pd.DataFrame, w: pd.DataFrame, columns: list[str] | None = None,
                min_coverage: float = 1.0) -> pd.DataFrame:
    """pv_pu (and GHI) per area and hour, weighted like day 18's index: missing
    if any point with weight is missing (`min_coverage`).

    One row per point and hour in: after `baseline.day_ahead()` two points of
    the same hour can come from different leads (a gap falls back to the older
    one), so leads are not kept apart here. Raw forecasts with both leads have
    every hour twice and are refused; pick one lead first to look at it alone."""
    cols = columns or ["pv_pu", "ghi_wm2"]
    keep = [c for c in ["time", "area", "point", "available_by", *cols] if c in pts.columns]
    return wi.area_index(pts[keep], w[wi.WEIGHT_COLUMNS], columns=cols, min_coverage=min_coverage)


__all__ = ["DEFAULT", "Setup", "PVError", "poa", "cell_temp", "dc_per_kw", "ac_per_kw", "per_unit",
           "geometry", "point_output", "area_output"]
