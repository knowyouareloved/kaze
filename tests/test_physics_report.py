"""Tests for kaze.physics.report (day 19): the label check and the kt* summary on
SYNTHETIC weather made from the clear sky itself, so the right answers are known."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from kaze.physics import clearsky as cs
from kaze.physics import report as rp

JST = "Asia/Tokyo"
WHERE = {("09", "fukuoka"): (33.5, 130.5, 8.0), ("03", "tokyo"): (35.75, 139.75, 40.0)}


def clear_days(convention: str, days: int = 4, factor: float = 1.0) -> pd.DataFrame:
    """SYNTHETIC observed table whose GHI is the clear sky under one reading of the label."""
    t = pd.date_range("2026-05-01 00:00", periods=24 * days, freq="h", tz=JST)
    frames = []
    for (area, point), cell in WHERE.items():
        if convention == "end":
            ghi = cs.hours_ending(t, *cell)["cs_ghi_wm2"].to_numpy()
        elif convention == "start":
            ghi = cs.intervals(t, *cell, length=cs.HOUR)["cs_ghi_wm2"].to_numpy()
        else:
            ghi = cs.instant(t, *cell)["ghi"].to_numpy()
        frames.append(pd.DataFrame({"time": t, "area": area, "point": point, "ghi_wm2": factor * ghi,
                                    "source_file": "SYNTHETIC"}))
    return pd.concat(frames, ignore_index=True)


@pytest.mark.parametrize("convention, expect", [("end", (0, 60, 30)), ("start", (-60, 0, -30)),
                                                ("instant", (-30, 30, 0))])
def test_label_check_finds_the_convention_the_data_was_made_with(convention, expect):
    df = rp.with_conventions(clear_days(convention), WHERE)
    off = rp.label_offsets(df)
    assert len(off) >= 2 * 3  # the last day per point loses its final hour's "start" value, so may drop
    med = off[["end", "start", "instant"]].median()
    for got, want in zip(med, expect):
        assert got == pytest.approx(want, abs=3)  # minutes


def test_cloudy_days_are_left_out_of_the_label_check():
    df = rp.with_conventions(clear_days("end", factor=0.5), WHERE)
    assert rp.label_offsets(df).empty


def test_start_reading_is_the_next_hours_value():
    df = rp.with_conventions(clear_days("end", days=1), WHERE)
    g = df[df["point"] == "tokyo"].sort_values("time")
    np.testing.assert_allclose(g["cs_start"].to_numpy()[:-1], g["cs_ghi_wm2"].to_numpy()[1:])
    assert np.isnan(g["cs_start"].to_numpy()[-1])  # the hour after the last one isn't on disk


def test_kt_summary_of_a_clear_sky_is_one():
    df = rp.with_conventions(clear_days("end", days=2), WHERE)
    k = rp.kt_summary(df).set_index("area")
    assert k.loc["09", "median"] == pytest.approx(1.0)
    assert k.loc["09", "above_1_2"] == 0 and k.loc["09", "over_toa"] == 0
    assert k.loc["03", "points"] == 1


def test_report_text_and_empty_report():
    df = rp.with_conventions(clear_days("end", days=2), WHERE)
    text = rp.build_report(df)
    assert "## is the label the end of the hour?" in text and "| 09 Kyushu |" in text
    assert "Open-Meteo.com" in text and "pvlib" in text
    empty = rp.build_report(pd.DataFrame())
    assert "no observed weather on disk yet" in empty


def test_report_has_no_date_of_its_own():
    df = rp.with_conventions(clear_days("end", days=2), WHERE)
    assert rp.build_report(df) == rp.build_report(df.copy())
