"""Where the sun is, from first principles: enough to say when a solar panel
*can't* be producing.

The chain, each step a line of `position()`:

1. The Earth goes round the sun once a year. Seen from here the sun moves along a
   circle on the sky (the ecliptic), about 0.9856° a day. Because the orbit is an
   ellipse, it runs up to 1.9° ahead of or behind the steady pace (`lam`).
2. The Earth's axis is tilted 23.44° against that circle. Tilting the coordinates
   gives the **declination** (how far north of the equator the sun stands: +23.44°
   in june, −23.44° in december) and the **right ascension** (its direction along
   the equator).
3. The Earth turns once in 23 h 56 min against the stars. Sidereal time says which
   way a place is facing; the difference to the sun's right ascension is the **hour
   angle**: 0° when the sun is due south, +15° for every hour after that.
4. On the sphere, sin(elevation) = sin(lat) sin(dec) + cos(lat) cos(dec) cos(hour angle).

The constants are the Astronomical Almanac's low-precision ones as given by
Michalsky (1988, Solar Energy 40(3), 227-235, doi:10.1016/0038-092X(88)90045-X; read
through the solposx 1.0.1 source, not the paper itself), stated there to be good to
0.01° between 1950 and 2050. `tests/test_sun.py` compares them with NREL's more exact
algorithm. Refraction is left out: near the horizon the air lifts the sun by
about half a degree, so the real sun rises a couple of minutes earlier.
`DARK_DEG` leaves far more room than that.

    from kaze import sun
    sun.elevation(times, lat=33.6, lon=130.4)      # degrees
    sun.area_elevation(times, "09")                # highest sun over the area's points
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# civil twilight ends when the sun is 6° below the horizon. The sky is then thousands of
# times darker than by day, so an area's panels make nothing measurable
DARK_DEG = -6.0


def position(when, lon: float) -> tuple[np.ndarray, np.ndarray]:
    """(declination, hour angle) in degrees at timezone-aware times, for longitude `lon` (east positive)."""
    t = pd.DatetimeIndex(when)
    if t.tz is None:
        raise ValueError("times have no timezone; say JST or UTC")
    n = t.tz_convert("UTC").to_julian_date().to_numpy(float) - 2451545.0  # days since 2000-01-01 12:00 UTC
    mean_lon = 280.460 + 0.9856474 * n
    g = np.radians(357.528 + 0.9856003 * n)  # mean anomaly: where on the ellipse the Earth is
    lam = np.radians(mean_lon + 1.915 * np.sin(g) + 0.020 * np.sin(2 * g))  # the sun along the ecliptic
    tilt = np.radians(23.439 - 0.0000004 * n)
    dec = np.arcsin(np.sin(tilt) * np.sin(lam))
    ra = np.degrees(np.arctan2(np.cos(tilt) * np.sin(lam), np.cos(lam)))
    hour_utc = (n + 0.5) % 1.0 * 24
    sidereal = 15 * (6.697375 + 0.0657098242 * n + hour_utc)  # Greenwich, degrees
    return np.degrees(dec), (sidereal + lon - ra + 180) % 360 - 180


def elevation(when, lat: float, lon: float) -> np.ndarray:
    """Height of the sun's centre above the horizon in degrees, no refraction."""
    dec, ha = (np.radians(x) for x in position(when, lon))
    phi = np.radians(lat)
    return np.degrees(np.arcsin(np.sin(phi) * np.sin(dec) + np.cos(phi) * np.cos(dec) * np.cos(ha)))


def area_elevation(when, area: str) -> np.ndarray:
    """The highest sun over any of the area's points (`data/weather/sources.json`): if this is
    below the horizon, the sun is down for the whole area."""
    from kaze.weather.points import load_points
    return np.max([elevation(when, p.lat, p.lon) for p in load_points(area=area)], axis=0)


def solar_noon_hour(days, lon: float) -> np.ndarray:
    """Clock time in JST (hours, 11.9 = 11:54) at which the sun is due south on each date."""
    noon = pd.DatetimeIndex(pd.to_datetime(pd.Series(list(days)))).tz_localize("Asia/Tokyo") + pd.Timedelta(hours=12)
    return 12.0 - position(noon, lon)[1] / 15.0
