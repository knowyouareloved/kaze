Everything in this folder is SYNTHETIC test data in the shape of an Open-Meteo
archive response (compact JSON, `timezone=Asia/Tokyo`, `hourly_units`, the
grid cell's latitude, longitude and elevation). The numbers are made up and
must never be shipped as data; the year 2099 and the `_SYNTHETIC` key say so.

`SYNTHETIC_observed_2099-02.json` (day 15) is one month (28 days × 24 hours)
for one point, written by `make_observed()` in `tests/test_weather.py`:
radiation is a bump from 7:00 to 18:00 and zero at night, diffuse is a third
of global, DNI 1.1 × global, a gentle daily temperature curve and a cloud cover
that just counts up. It is not what real weather looks like; it only has the
shape of a real response.
