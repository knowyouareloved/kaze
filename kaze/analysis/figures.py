"""The study's figures: plain SVG, no library, no script, no timestamp, so the
same data gives the same bytes. Every figure keeps to one accent colour (what is
switched off, or the year in question) on greys, and labels lines directly
instead of using a legend.

`notes/r1-numbers.py` writes them to `notes/figures/`.
"""
from __future__ import annotations

from html import escape
from pathlib import Path

import numpy as np
import pandas as pd

from kaze.analysis import nights, stats
from kaze.grid.summary import AREA_NAMES_EN, INK, MUTED

GRID, SOFT = "#e3e7eb", "#9aa5b1"
HOT, COOL = "#b4430f", "#1757ac"       # orange and blue: apart for every kind of colour vision
FONT = "system-ui, -apple-system, Segoe UI, sans-serif"


class Plot:
    """A rectangle with a linear x and y scale. Drawing calls add SVG text."""

    def __init__(self, title: str, sub: str, x: tuple[float, float], y: tuple[float, float],
                 size: tuple[int, int] = (680, 440), left: int = 64, right: int = 24, top: int = 84, bottom: int = 52):
        self.w, self.h = size
        self.x0, self.x1, self.xr = left, self.w - right, x
        self.y0, self.y1, self.yr = self.h - bottom, top, y
        self.out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" width="{self.w}" '
                    f'height="{self.h}" font-family="{FONT}" role="img" aria-label="{escape(title)}">',
                    f'<title>{escape(title)}</title>', f'<rect width="{self.w}" height="{self.h}" fill="#ffffff"/>']
        self.text(16, 24, title, size=15, weight=600, px=True)
        self.text(16, 44, sub, size=12, fill=MUTED, px=True)

    def X(self, v: float) -> float:
        return self.x0 + (v - self.xr[0]) / (self.xr[1] - self.xr[0]) * (self.x1 - self.x0)

    def Y(self, v: float) -> float:
        return self.y0 + (v - self.yr[0]) / (self.yr[1] - self.yr[0]) * (self.y1 - self.y0)

    def text(self, x: float, y: float, s: str, size: int = 12, fill: str = INK, anchor: str = "start",
             weight: int = 400, px: bool = False) -> None:
        a, b = (x, y) if px else (self.X(x), self.Y(y))
        self.out.append(f'<text x="{a:.1f}" y="{b:.1f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
                        f'font-weight="{weight}">{escape(s)}</text>')

    def line(self, xs, ys, color: str, width: float = 2, dash: str = "") -> None:
        pts = " ".join(f"{self.X(a):.1f},{self.Y(b):.1f}" for a, b in zip(xs, ys))
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.out.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="{width}"{d}/>')

    def dot(self, x: float, y: float, color: str, r: float = 4, opacity: float = 1, hollow: bool = False) -> None:
        fill = f'fill="#ffffff" stroke="{color}" stroke-width="1.2"' if hollow else f'fill="{color}"'
        self.out.append(f'<circle cx="{self.X(x):.1f}" cy="{self.Y(y):.1f}" r="{r}" {fill} opacity="{opacity}"/>')

    def x_axis(self, ticks, labels, name: str = "", grid: bool = False) -> None:
        for t, s in zip(ticks, labels):
            if grid:
                self.line([t, t], self.yr, GRID, 1)
            self.text(self.X(t), self.y0 + 18, s, fill=MUTED, anchor="middle", px=True)
        self.line(self.xr, [self.yr[0]] * 2, SOFT, 1)
        self.text((self.x0 + self.x1) / 2, self.h - 12, name, fill=MUTED, anchor="middle", px=True)

    def y_axis(self, ticks, labels, name: str = "") -> None:
        for t, s in zip(ticks, labels):
            self.line(self.xr, [t, t], GRID, 1)
            self.text(self.x0 - 8, self.Y(t) + 4, s, fill=MUTED, anchor="end", px=True)
        self.text(16, self.y1 - 8, name, fill=MUTED, px=True)

    def svg(self) -> str:
        return "\n".join([*self.out, "</svg>"]) + "\n"


def boundary(m: pd.DataFrame, fit: dict) -> str:
    """Kyushu's days in the demand × potential plane, with the fitted boundary."""
    d = m[m["area"] == "09"]
    p = Plot("Kyushu curtails when sun and wind leave less than about "
             f"{fit['threshold_gw']:.0f} GW for everything else",
             "one mark per day, march 2024 to november 2026 · means over 10:00–14:00", (6, 17), (0, 12), left=52)
    p.y_axis(range(0, 13, 2), [str(v) for v in range(0, 13, 2)], "potential solar + wind, GW (delivered + switched off)")
    p.x_axis(range(6, 17, 2), [str(v) for v in range(6, 17, 2)], "demand, GW")
    for hit, color, hollow in ((0, "#7b8794", True), (1, HOT, False)):
        for a, b in zip(*(d[d["material"] == hit][c] / 1000 for c in ("demand", "potential"))):
            p.dot(a, b, color, 2.6, 0.75, hollow)
    t = fit["threshold_gw"]
    p.line([6, 12 + t], [6 - t, 12], INK, 2)
    p.text(16.9, 0.5, "hollow: not curtailed", fill="#5b6672", anchor="end")
    p.text(6.15, 11.2, f"filled: 20 MWh or more switched off ({fit['curtailed_days']} days)", fill=HOT)
    p.text(16.9, 1.35, f"line: demand − potential = {t:.1f} GW", anchor="end", weight=600)
    return p.svg()


def evenings(kyushu: pd.DataFrame) -> str:
    """Kyushu's reported solar from 17:00 to midnight, november of three years."""
    d = nights.add_time(kyushu)
    p = Plot("Kyushu's evening solar was already there; final files just stop at 18:30",
             "mean reported solar by half hour, november · 2024 and 2025 are final · the sun sets around 17:15", (17, 24), (0, 80), right=30)
    p.y_axis(range(0, 81, 20), [str(v) for v in range(0, 81, 20)], "MW")
    p.x_axis(range(17, 25), [f"{h}:00" for h in range(17, 25)], "half hour starting at")
    p.line([18.5, 18.5], [0, 74], MUTED, 1, "4 3")
    p.text(18.58, 70, "final files hold no solar from here on", fill=MUTED)
    for month, color in (("2024-11", "#7b8794"), ("2025-11", COOL), ("2026-11", HOT)):
        g = d[(d["month"] == month) & (d["clock"] >= 17)].groupby("clock")["solar_mw"].mean()
        p.line(g.index, g.values, color, 2.4)
        for a, b in g.items():
            p.dot(a, b, color, 2.8)
        if month == "2026-11":
            p.text(20.15, g[20.0] + 5, "2026 (provisional)", fill=color, weight=600)
    p.text(17.62, 14.5, "2025", fill=COOL, weight=600)
    p.text(17.57, 4, "2024", fill="#5b6672", weight=600)
    return p.svg()


def changes(season: dict) -> str:
    """Change in the curtailment rate per area over the same days, with intervals."""
    areas = sorted(season, key=lambda a: season[a]["change_2024_2026"]["points"])
    up = sum(season[a]["change_2024_2026"]["low"] > 0 for a in areas)
    p = Plot(f"Same months, two years later: a clear rise in {up} of {len(areas)} areas",
             "change in the solar + wind curtailment rate, FY2024 to FY2026, 1 april to 30 november*",
             (-4, 10), (-0.6, len(areas) - 0.4), left=150, bottom=66, top=66)
    p.x_axis(range(-4, 11, 2), [f"{v:+d}".replace("-", "−") if v else "0" for v in range(-4, 11, 2)],
             "percentage points · dot: change, bar: 95% block-bootstrap interval", grid=True)
    p.line([0, 0], p.yr, SOFT, 1.5)
    for i, a in enumerate(areas):
        c = season[a]["change_2024_2026"]
        sure = c["low"] > 0 or c["high"] < 0
        color = HOT if sure else "#5b6672"
        p.line([c["low"], c["high"]], [i, i], color, 2.4)
        p.dot(c["points"], i, color, 5, hollow=not sure)
        r = season[a]["rate"]
        p.text(p.x0 - 10, p.Y(i) - 1, AREA_NAMES_EN[a] + ("*" if a == "02" else ""), anchor="end", px=True)
        p.text(p.x0 - 10, p.Y(i) + 13, f"{r['2024']:.1f}% → {r['2026']:.1f}%", size=11, fill=MUTED, anchor="end", px=True)
    p.text(16, p.h - 30, "*Tohoku to 31 october", size=11, fill=MUTED, px=True)
    return p.svg()


def history(kh: dict, season: dict) -> str:
    """Kyushu's yearly rate since FY2018, and this year's months against the last two."""
    years = [int(y) for y in kh["rates"]]
    p = Plot("Eight years of Kyushu: the rate jumps around, so three years can't settle a trend",
             "solar + wind curtailment rate", (2017.6, 2026.9), (0, 10), right=24)
    p.y_axis(range(0, 11, 2), [f"{v}%" for v in range(0, 11, 2)])
    p.x_axis(range(2018, 2027), [f"FY{y % 100}" for y in range(2018, 2027)], "fiscal year (april to march)")
    v = list(kh["rates"].values())
    p.line(years, v, COOL, 2.4)
    for a, b in zip(years, v):
        p.dot(a, b, COOL, 4.5)
    same = season["09"]["rate"]
    p.line([2024, 2025, 2026], list(same.values()), HOT, 2, "5 4")
    for y, b in same.items():
        p.dot(int(y), b, HOT, 4.5, hollow=True)
    p.text(2022.9, 8.75, "8.3%" if abs(kh["rates"]["2023"] - 8.3) < 0.05 else "", fill=COOL, anchor="end")
    p.text(2018.1, 5.2, "whole years (FY25: kaze's own figure)", fill=COOL, weight=600)
    p.text(2025.9, 9.45, "april to november only", fill=HOT, anchor="end", weight=600)
    return p.svg()


def lorenz(m: pd.DataFrame) -> str:
    """How fast the most curtailed days fill up the year's total, FY2025."""
    curves = {}
    for a in ("06", "02", "09"):
        _, y = stats.lorenz(m[(m["area"] == a) & (m["fy"] == 2025)]["curtailed_mwh"].to_numpy())
        curves[a] = (int(np.searchsorted(y, 0.5)), 100 * y)
    halves = [h for h, _ in curves.values()]
    p = Plot(f"Half of a year's switched-off energy falls on {min(halves)} to {max(halves)} days",
             "days of FY2025 ranked from most to least curtailed", (0, 80), (0, 100), right=30)
    p.y_axis(range(0, 101, 25), [f"{v}%" for v in range(0, 101, 25)], "share of the year's switched-off energy")
    p.x_axis(range(0, 81, 10), [str(v) for v in range(0, 81, 10)], "number of days")
    p.line([0, 80], [50, 50], MUTED, 1, "4 3")
    for row, ((a, (half, y)), color) in enumerate(zip(curves.items(), ("#5b6672", COOL, HOT))):
        p.line(np.arange(81), y[:81], color, 2.4)
        p.dot(half, y[half], color, 4.5)
        p.dot(46, 36 - 8 * row, color, 4.5)
        p.text(47.5, 34.8 - 8 * row, f"{AREA_NAMES_EN[a]}: {half} days hold half", fill=color, weight=600)
    return p.svg()


def write(r: dict, out: Path) -> list[Path]:
    """Every figure from the study's results (`study()` in notes/r1-numbers.py)."""
    out.mkdir(parents=True, exist_ok=True)
    made = {"r1-boundary": boundary(r["m"], r["regime"]["09"]["boundary"]), "r1-evenings": evenings(r["kyushu"]),
            "r1-changes": changes(r["trend"]["season"]),
            "r1-kyushu-years": history(r["trend"]["kyushu_history"], r["trend"]["season"]), "r1-lorenz": lorenz(r["m"])}
    paths = []
    for name, svg in made.items():
        path = out / f"{name}.svg"
        path.write_text(svg, encoding="utf-8")
        paths.append(path)
    return paths
