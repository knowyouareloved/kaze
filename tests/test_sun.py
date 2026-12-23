"""Tests for kaze.sun: against NREL's solar position algorithm, and against facts
that follow from the geometry alone."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from kaze import sun

TIMES = pd.DatetimeIndex(["2016-04-01 06:00", "2020-02-29 12:00", "2024-06-21 11:30", "2024-12-21 16:45",
                          "2025-03-20 18:15", "2026-11-01 19:30", "2026-12-22 07:00", "2027-02-03 00:00"],
                         tz="Asia/Tokyo")
# elevation without refraction from pvlib 0.16.2, solarposition.spa_python (NREL SPA), computed on 2026-12-23.
# over 58,788 times from 2016-04 to 2027-02 at Sapporo's and Kagoshima's latitude the largest difference was 0.013°
SPA = {
    ("sapporo", 43.06, 141.35): [7.043, 39.030, 70.332, -7.632, -6.019, -33.765, -1.310, -63.583],
    ("tokyo", 35.69, 139.69): [5.676, 46.460, 77.424, -3.253, -5.350, -33.680, 1.391, -71.038],
    ("fukuoka", 33.61, 130.42): [-2.080, 47.924, 75.028, 4.409, 2.230, -26.169, -4.379, -71.682],
    ("naha", 26.21, 127.68): [-5.387, 54.485, 75.867, 10.383, 4.859, -23.422, -3.414, -76.265],
}


@pytest.mark.parametrize("place", SPA, ids=lambda p: p[0])
def test_elevation_matches_nrel_spa(place):
    np.testing.assert_allclose(sun.elevation(TIMES, *place[1:]), SPA[place], atol=0.015)


def test_noon_height_is_90_minus_latitude_plus_declination():
    day = pd.date_range("2026-06-21", periods=24 * 60, freq="min", tz="Asia/Tokyo")
    dec = sun.position(day, 139.69)[0]
    assert dec.max() == pytest.approx(23.44, abs=0.01)  # the tilt of the Earth's axis
    assert sun.elevation(day, 35.69, 139.69).max() == pytest.approx(90 - 35.69 + 23.44, abs=0.02)


def test_day_and_night_are_equally_long_at_the_equinox():
    day = pd.date_range("2026-03-21", periods=24 * 60, freq="min", tz="Asia/Tokyo")
    assert (sun.elevation(day, 35.69, 139.69) > 0).mean() == pytest.approx(0.5, abs=0.005)


def test_solar_noon_is_when_the_sun_is_highest():
    day = pd.date_range("2026-11-03", periods=24 * 60, freq="min", tz="Asia/Tokyo")
    at = day[int(np.argmax(sun.elevation(day, 33.61, 130.42)))]
    assert sun.solar_noon_hour([day[0].date()], 130.42)[0] == pytest.approx(at.hour + at.minute / 60, abs=0.02)


def test_area_elevation_is_the_highest_of_its_points():
    from kaze.weather.points import load_points
    each = [sun.elevation(TIMES, p.lat, p.lon) for p in load_points(area="09")]
    got = sun.area_elevation(TIMES, "09")
    assert len(each) == 7 and all((got >= e).all() for e in each)


def test_a_time_without_a_zone_is_refused():
    with pytest.raises(ValueError, match="no timezone"):
        sun.elevation(pd.DatetimeIndex(["2026-01-01 12:00"]), 35, 139)
