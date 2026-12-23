"""The two tables every analysis starts from.

`slots()` is `kaze.data.load()` plus a few sums. `midday()` is one row per area
and day: the mean of the eight half hours from 10:00 to 14:00, when most solar
is switched off, next to the whole day's curtailed energy.

Two quantities do most of the work later on:

    potential = solar + wind + what was switched off
    residual  = demand − potential

`residual` is the load left for everything else (nuclear, hydro, thermal,
imports) if no solar or wind were switched off. For example 9,000 MW of demand
and 7,000 MW of potential solar and wind leave 2,000 MW. When what cannot be
turned down is more than that, and it can't be stored or exported, something
has to be switched off.
"""
from __future__ import annotations

import pandas as pd

from kaze import calendar as kc
from kaze import data
from kaze.grid.curtailment import MATERIAL_DAY_MWH, fiscal_year

# exclusive, JST. The study is frozen here so that later fetches don't move it
# (the same date as week note 01).
CUTOFF = "2026-12-01"
MIDDAY = (10, 14)              # hours, [start, end)
MIDDAY_SLOTS = (MIDDAY[1] - MIDDAY[0]) * 2
THERMAL = ["thermal_lng_mw", "thermal_coal_mw", "thermal_oil_mw", "thermal_other_mw"]
# runs largely regardless of the sun; hydro includes run-of-river and reservoirs,
# which the files don't separate
FIRM = ["hydro_mw", "geothermal_mw", "biomass_mw", "other_mw"]
MEANS = ["demand", "potential", "nuclear", "firm", "thermal", "export", "storing", "curtailed"]


def derive(df: pd.DataFrame) -> pd.DataFrame:
    """Add the derived MW columns to a tidy table from `kaze.data.load()`.

    A blank cell (Shikoku leaves geothermal, other and some battery cells
    blank) counts as 0 here, as it does in the operators' own balance."""
    z = df.fillna({c: 0.0 for c in df.columns if c.endswith("_mw")})
    out = df[["start", "area", "slot", "final"]].copy()
    out["date"] = pd.to_datetime(df["date"])
    out["hour"] = df["start"].dt.hour
    out["demand"] = z["demand_mw"]
    out["solar"] = z["solar_mw"]
    out["solar_curtailed"] = z["solar_curtailed_mw"]
    out["curtailed"] = z["solar_curtailed_mw"] + z["wind_curtailed_mw"]
    out["potential"] = z["solar_mw"] + z["wind_mw"] + out["curtailed"]
    out["nuclear"] = z["nuclear_mw"]
    out["firm"] = z[FIRM].sum(axis=1)
    out["thermal"] = z[THERMAL].sum(axis=1)
    out["export"] = z["interconnector_mw"]
    out["storing"] = -(z["pumped_hydro_mw"] + z["battery_mw"])
    return out


def slots(cutoff: str = CUTOFF, areas: list[str] | None = None) -> pd.DataFrame:
    """Every half hour before `cutoff`, all areas with files, derived columns added."""
    data.build()
    have = [a for a, why in data.areas().items() if why is None]
    use = have if areas is None else areas
    return derive(pd.concat([data.load(a, None, cutoff, refresh=False) for a in use], ignore_index=True))


def midday(s: pd.DataFrame, day_off: bool = True) -> pd.DataFrame:
    """One row per area and complete day: midday means (MW), the whole day's
    curtailed and potential energy (MWh), and what kind of day it was."""
    keys = ["area", "date"]
    m = s[(s["hour"] >= MIDDAY[0]) & (s["hour"] < MIDDAY[1])]
    out = m.groupby(keys)[MEANS].mean()
    out["n_midday"] = m.groupby(keys).size()
    whole = s.groupby(keys)
    out["n"] = whole.size()
    out["curtailed_mwh"] = whole["curtailed"].sum() * 0.5
    out["potential_mwh"] = whole["potential"].sum() * 0.5
    out["solar_mwh"] = whole["solar"].sum() * 0.5
    out["solar_curtailed_mwh"] = whole["solar_curtailed"].sum() * 0.5
    # a day the fetch caught half way through would look like a quiet day
    out = out[(out["n_midday"] == MIDDAY_SLOTS) & (out["n"] == 48)].drop(columns=["n_midday", "n"]).reset_index()
    out["residual"] = out["demand"] - out["potential"]
    out["residual_after_nuclear"] = out["residual"] - out["nuclear"]
    out["material"] = (out["curtailed_mwh"] >= MATERIAL_DAY_MWH).astype(float)
    out["fy"] = fiscal_year(out["date"])
    out["month"] = out["date"].dt.month
    if day_off:
        # holidays are national, so one area's calendar serves all of them
        cal = kc.days(str(out["date"].min().date()), str((out["date"].max() + pd.Timedelta(days=1)).date()))
        off = pd.Series(cal["day_off"].astype(float).values, index=pd.to_datetime(cal["date"]))
        out["day_off"] = out["date"].map(off)
    return out
