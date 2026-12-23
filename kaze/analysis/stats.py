"""The statistics the study needs, written out in NumPy so they can be read.

Why not plain standard errors? Curtailment comes in runs: a sunny, mild week
gives several curtailed days in a row. Neighbouring days carry nearly the same
information, so 100 days in a row are worth far fewer than 100 independent
days, and formulas that assume independence give intervals that are too narrow.
Two standard repairs are used:

- `ols_hac`: ordinary least squares with standard errors that allow for
  correlation up to `lag` days apart (Newey and West, 1987).
- `block_indices`: resample whole blocks of consecutive days instead of single
  days, so each resample keeps the runs (moving block bootstrap, Künsch, 1989;
  the circular version used here wraps the end of the record round to the start).

And when nine areas are each tested once, one of them can look "significant" by
luck; `holm` raises the bar for that (Holm, 1979).
"""
from __future__ import annotations

import math

import numpy as np


# ------------------------------------------------------------- regression

def ols_hac(X: np.ndarray, y: np.ndarray, lag: int) -> tuple[np.ndarray, np.ndarray]:
    """Least squares y ~ X (X holds its own constant column). Returns the
    coefficients and Newey-West standard errors with Bartlett weights:
    correlation at distance k counts with weight 1 − k/(lag+1)."""
    X, y = np.asarray(X, float), np.asarray(y, float)
    bread = np.linalg.inv(X.T @ X)
    b = bread @ (X.T @ y)
    g = X * (y - X @ b)[:, None]
    meat = g.T @ g
    for k in range(1, lag + 1):
        G = g[k:].T @ g[:-k]
        meat += (1 - k / (lag + 1)) * (G + G.T)
    n, p = X.shape
    V = bread @ meat @ bread * n / (n - p)
    return b, np.sqrt(np.diag(V))


def normal_p(z: float) -> float:
    """Two-sided p-value of a z score."""
    return math.erfc(abs(z) / math.sqrt(2))


def holm(p: list[float]) -> list[float]:
    """Holm's step-down adjusted p-values, in the order given."""
    order = np.argsort(p)
    out, worst = [0.0] * len(p), 0.0
    for rank, i in enumerate(order):
        worst = max(worst, min(1.0, (len(p) - rank) * p[i]))
        out[i] = worst
    return out


def logit(X: np.ndarray, y: np.ndarray, ridge: float = 1e-3) -> np.ndarray:
    """Logistic regression by Newton's method. X without a constant column;
    returns [intercept, slopes] in the units of X. The tiny ridge penalty (on
    standardised slopes) only matters when the two groups barely overlap, where
    the unpenalised slope would run off to infinity."""
    X, y = np.asarray(X, float), np.asarray(y, float)
    if X.ndim == 1:
        X = X[:, None]
    mu, sd = X.mean(0), X.std(0)
    if (sd == 0).any():
        raise ValueError("a column of X is constant")
    if y.min() == y.max():
        raise ValueError("y has only one class")
    Z = np.column_stack([np.ones(len(y)), (X - mu) / sd])
    pen = np.diag([0.0] + [ridge] * X.shape[1])
    b = np.zeros(Z.shape[1])
    for _ in range(200):
        p = 1 / (1 + np.exp(-np.clip(Z @ b, -30, 30)))
        H = (Z * (p * (1 - p))[:, None]).T @ Z + pen + 1e-12 * np.eye(len(b))
        step = np.linalg.solve(H, Z.T @ (y - p) - pen @ b)
        size = np.abs(step).max()
        b = b + step * min(1.0, 5.0 / size) if size > 0 else b
        if size < 1e-8:
            break
    slopes = b[1:] / sd
    return np.concatenate([[b[0] - (slopes * mu).sum()], slopes])


def auc(score: np.ndarray, y: np.ndarray) -> float:
    """Chance that a random day with y=1 scores above a random day with y=0
    (0.5 = no better than a coin, 1 = perfect separation), ties counted half."""
    score, y = np.asarray(score, float), np.asarray(y) > 0
    a, b = np.sort(score[~y]), score[y]
    below = np.searchsorted(a, b, "left") + np.searchsorted(a, b, "right")
    return float(below.sum() / 2 / (len(a) * len(b)))


# -------------------------------------------------------------- bootstrap

def block_indices(n: int, block: int, rng: np.random.Generator) -> np.ndarray:
    """n row numbers made of runs of `block` consecutive ones (wrapping round)."""
    starts = rng.integers(0, n, size=-(-n // block))
    return ((starts[:, None] + np.arange(block)) % n).ravel()[:n]


def interval(draws, level: float = 0.95) -> tuple[float, float]:
    """Percentile interval of bootstrap draws; draws that failed (nan) are left out."""
    d = np.asarray(draws, float)
    d = d[~np.isnan(d)]
    tail = (1 - level) / 2 * 100
    lo, hi = np.percentile(d, [tail, 100 - tail])
    return float(lo), float(hi)


# ---------------------------------------------------------- concentration

def lorenz(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Lorenz curve, biggest first: share of days (x) against the share of the
    total they hold (y). Bows far above the diagonal when a few days hold most."""
    v = np.sort(np.asarray(x, float))[::-1]
    return np.arange(len(v) + 1) / len(v), np.concatenate([[0.0], np.cumsum(v) / v.sum()])


def gini(x: np.ndarray) -> float:
    """0 = every day the same, near 1 = everything on one day."""
    v = np.sort(np.asarray(x, float))
    n = len(v)
    return float((2 * np.arange(1, n + 1) - n - 1) @ v / (n * v.sum()))


# ---------------------------------------------------------- decomposition

def kitagawa(xa: np.ndarray, ya: np.ndarray, xb: np.ndarray, yb: np.ndarray,
             edges: np.ndarray) -> tuple[float, float]:
    """Split mean(yb) − mean(ya) into two parts (Kitagawa, 1955):

    - *how often*: period b had more or fewer days in each bin of x;
    - *how much*: on days in the same bin of x, y itself was different.

    Both use the average of the two periods as the weight, so they add up to
    the whole difference exactly. A bin that one period never visits takes the
    other period's mean, so it counts as "how often"."""
    k = len(edges) + 1
    ia, ib = np.digitize(xa, edges), np.digitize(xb, edges)
    na, nb = np.bincount(ia, minlength=k), np.bincount(ib, minlength=k)
    with np.errstate(invalid="ignore", divide="ignore"):
        ma = np.bincount(ia, weights=ya, minlength=k) / na
        mb = np.bincount(ib, weights=yb, minlength=k) / nb
    ma, mb = np.where(na == 0, mb, ma), np.where(nb == 0, ma, mb)
    ma, mb = np.nan_to_num(ma), np.nan_to_num(mb)     # a bin neither period visits
    wa, wb = na / na.sum(), nb / nb.sum()
    return float(((wb - wa) * (ma + mb) / 2).sum()), float(((mb - ma) * (wa + wb) / 2).sum())
