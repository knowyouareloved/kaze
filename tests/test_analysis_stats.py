"""Tests for kaze.analysis.stats on small SYNTHETIC arrays where the answer is
known by hand or by construction."""
from __future__ import annotations

import numpy as np
import pytest

from kaze.analysis import stats as st


def ar1(n: int, rho: float, rng) -> np.ndarray:
    e = rng.normal(size=n)
    x = np.empty(n)
    x[0] = e[0]
    for i in range(1, n):
        x[i] = rho * x[i - 1] + e[i]
    return x


def test_ols_hac_recovers_a_line_and_matches_white_at_lag_zero():
    rng = np.random.default_rng(0)
    t = np.linspace(0, 1, 400)
    X = np.column_stack([np.ones(400), t])
    y = 2 + 3 * t + rng.normal(scale=0.1, size=400)
    b, se = st.ols_hac(X, y, lag=0)
    assert b == pytest.approx([2, 3], abs=0.05)
    e = y - X @ b
    inv = np.linalg.inv(X.T @ X)
    white = np.sqrt(np.diag(inv @ ((X * e[:, None] ** 2).T @ X) @ inv) * 400 / 398)
    assert se == pytest.approx(white)


def test_hac_errors_are_wider_when_days_come_in_runs():
    rng = np.random.default_rng(1)
    X = np.column_stack([np.ones(1000), np.linspace(0, 1, 1000)])
    y = ar1(1000, 0.8, rng)
    assert st.ols_hac(X, y, lag=30)[1][1] > 1.8 * st.ols_hac(X, y, lag=0)[1][1]


def test_holm_by_hand():
    assert st.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert st.holm([0.9, 0.8]) == [1.0, 1.0]


def test_normal_p():
    assert st.normal_p(1.959964) == pytest.approx(0.05, abs=1e-6)


def test_logit_recovers_the_boundary():
    rng = np.random.default_rng(2)
    x = rng.uniform(0, 10, 6000)
    y = rng.random(6000) < 1 / (1 + np.exp(-(8 - 2 * x)))
    b = st.logit(x, y)
    assert b == pytest.approx([8, -2], rel=0.1)
    assert -b[0] / b[1] == pytest.approx(4, abs=0.1)


def test_logit_stays_finite_when_the_groups_do_not_overlap():
    b = st.logit(np.arange(20.0), np.arange(20) >= 10)
    assert np.isfinite(b).all() and -b[0] / b[1] == pytest.approx(9.5, abs=0.3)


def test_logit_refuses_a_question_without_an_answer():
    with pytest.raises(ValueError, match="constant"):
        st.logit(np.ones(5), np.array([0, 1, 0, 1, 0]))
    with pytest.raises(ValueError, match="one class"):
        st.logit(np.arange(5.0), np.zeros(5))


def test_auc_by_hand():
    assert st.auc(np.array([1, 2, 3, 4]), np.array([0, 0, 1, 1])) == 1
    assert st.auc(np.array([1, 1, 1, 1]), np.array([0, 0, 1, 1])) == 0.5
    assert st.auc(np.array([1, 3, 2, 4]), np.array([0, 0, 1, 1])) == 0.75


def test_block_indices_are_runs():
    ix = st.block_indices(100, 7, np.random.default_rng(3))
    assert len(ix) == 100 and ix.min() >= 0 and ix.max() < 100
    assert all((ix[i + 1] - ix[i]) % 100 == 1 for i in range(99) if (i + 1) % 7)


def test_block_bootstrap_covers_where_the_naive_one_does_not():
    """The mean of a strongly autocorrelated series: intervals from resampling
    single days miss the truth far too often, block intervals much less."""
    rng = np.random.default_rng(4)
    hit = {1: 0, 40: 0}
    for _ in range(120):
        x = ar1(600, 0.8, rng)
        for block in hit:
            d = [x[st.block_indices(600, block, rng)].mean() for _ in range(150)]
            lo, hi = st.interval(d)
            hit[block] += lo <= 0 <= hi
    assert hit[1] / 120 < 0.65
    assert hit[40] / 120 > 0.82


def test_interval_leaves_out_failed_draws():
    assert st.interval([np.nan, *range(101)], 0.9) == pytest.approx((5, 95))


def test_lorenz_and_gini_extremes():
    x, y = st.lorenz(np.array([0, 0, 0, 10.0]))
    assert y.tolist() == [0, 1, 1, 1, 1] and x[-1] == 1
    assert st.gini(np.array([0, 0, 0, 10.0])) == pytest.approx(0.75)
    assert st.gini(np.ones(9)) == pytest.approx(0)


def test_kitagawa_adds_up_and_separates_the_two_parts():
    rng = np.random.default_rng(5)
    edges = np.array([1.0, 2.0])
    xa, xb = rng.uniform(0, 3, 300), rng.uniform(0, 3, 200)
    ya, yb = xa + rng.normal(size=300), 2 * xb + rng.normal(size=200)
    often, much = st.kitagawa(xa, ya, xb, yb, edges)
    assert often + much == pytest.approx(yb.mean() - ya.mean())
    # same days, everything 5 higher: all of it is "how much"
    assert st.kitagawa(xa, ya, xa, ya + 5, edges) == pytest.approx((0, 5))
    # y is a function of the bin only, but b has more days in the last bin: all "how often"
    f = np.array([10.0, 20.0, 30.0])
    xc = np.concatenate([xa, np.full(100, 2.5)])
    often, much = st.kitagawa(xa, f[np.digitize(xa, edges)], xc, f[np.digitize(xc, edges)], edges)
    assert much == pytest.approx(0) and often > 0


def test_kitagawa_puts_a_bin_only_one_period_visits_under_how_often():
    often, much = st.kitagawa(np.array([0.5, 0.5]), np.array([1.0, 1.0]),
                              np.array([0.5, 1.5]), np.array([1.0, 9.0]), np.array([1.0]))
    assert (often, much) == pytest.approx((4, 0))
