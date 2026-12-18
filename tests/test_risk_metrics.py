"""Tests for historical VaR/CVaR. Expected values are computed by hand or by an independent
reference (Rockafellar-Uryasev minimisation), never by calling the function under test."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings, strategies as st

from src.backtest import BacktestConfig, backtest_from_positions
from src.risk_metrics import historical_cvar, historical_var_cvar

ABS = 1e-12  # pure float arithmetic on a handful of numbers

TEN = [0.06, -0.05, 0.02, -0.01, 0.0, 0.05, -0.03, 0.03, 0.01, 0.04]  # deliberately unsorted


def test_hand_example_integer_tail():
    # n=10, alpha=0.8 -> m=2: worst two returns -0.05, -0.03 -> CVaR = 0.04; VaR = -r_(2) = 0.03
    var, cvar = historical_var_cvar(TEN, 0.80)
    assert var == pytest.approx(0.03, abs=ABS)
    assert cvar == pytest.approx(0.04, abs=ABS)


def test_hand_example_fractional_tail():
    # alpha=0.75 -> m=2.5: (0.05 + 0.03 + 0.5*0.01) / 2.5 = 0.034; VaR = -r_(3) = 0.01
    var, cvar = historical_var_cvar(TEN, 0.75)
    assert var == pytest.approx(0.01, abs=ABS)
    assert cvar == pytest.approx(0.034, abs=ABS)


def test_undefined_tail_is_nan_not_zero():
    # alpha=0.95, n=10 -> m=0.5 < 1 observation: undefined
    var, cvar = historical_var_cvar(TEN, 0.95)
    assert math.isnan(var) and math.isnan(cvar)
    assert all(math.isnan(x) for x in historical_var_cvar([], 0.95))


def test_bad_inputs_raise():
    with pytest.raises(ValueError):
        historical_cvar([0.01, np.nan] * 20, 0.95)
    with pytest.raises(ValueError):
        historical_cvar([0.01, np.inf] * 20, 0.95)
    for a in (0.0, 1.0, -0.1, 1.5):
        with pytest.raises(ValueError):
            historical_cvar(TEN, a)


def _ru_reference(returns, alpha):
    """Rockafellar-Uryasev: CVaR = min_c c + sum(max(L - c, 0)) / (n(1-alpha)).
    The objective is piecewise linear and convex in c, so the minimum is at one of the losses."""
    losses = -np.asarray(returns, dtype=float)
    denom = losses.size * (1 - alpha)
    return min(c + np.maximum(losses - c, 0).sum() / denom for c in losses)


@settings(max_examples=300, deadline=None)
@given(
    st.lists(st.floats(-0.5, 0.5, allow_nan=False, allow_infinity=False), min_size=1, max_size=300),
    st.sampled_from([0.5, 0.8, 0.9, 0.95, 0.975, 0.99]),
)
def test_matches_rockafellar_uryasev_and_basic_properties(rets, alpha):
    var, cvar = historical_var_cvar(rets, alpha)
    if len(rets) * (1 - alpha) < 1 - 1e-9:
        assert math.isnan(cvar)
        return
    # independent reference; tolerance covers float summation order on <=300 values of size <=0.5
    assert cvar == pytest.approx(_ru_reference(rets, alpha), abs=1e-10)
    assert cvar >= var - 1e-12                           # CVaR is never below VaR
    assert cvar <= -min(rets) + 1e-12                    # and never beyond the worst loss
    perm = list(reversed(rets))                          # order of observations is irrelevant
    assert historical_cvar(perm, alpha) == pytest.approx(cvar, abs=1e-12)
    assert historical_cvar([2 * x for x in rets], alpha) == pytest.approx(2 * cvar, abs=1e-10)  # positive homogeneity


def test_normal_sample_close_to_closed_form():
    # N(0,1): ES_0.975 = pdf(1.959964) / 0.025 = 2.337803. With 2,000,000 draws the sampling s.e. is
    # about 0.004, so a 0.02 tolerance (~5 s.e.) catches formula errors without being flaky.
    rng = np.random.default_rng(20261218)
    x = rng.standard_normal(2_000_000)
    z = 1.959963984540054
    expected = math.exp(-z * z / 2) / math.sqrt(2 * math.pi) / 0.025
    assert historical_cvar(x, 0.975) == pytest.approx(expected, abs=0.02)


def test_backtest_metrics_report_cvar_of_strategy_returns():
    # 41 bars, always long, close execution, no costs: strategy returns are the close-to-close returns
    # (first bar 0). Worst 2 of 41 * 0.05 = 2.05 -> m=2.05: hand value below.
    closes = [100.0]
    moves = [-0.04, -0.02, -0.01] + [0.005] * 37
    for mv in moves:
        closes.append(closes[-1] * (1 + mv))
    df = pd.DataFrame({"date": pd.bdate_range("2020-01-01", periods=len(closes)), "close": closes})
    cfg = BacktestConfig(fee_bps=0.0, slippage_bps=0.0, execution="close")
    _, _, metrics = backtest_from_positions(df, positions=pd.Series([1] * len(df)), config=cfg)
    expected_cvar95 = (0.04 + 0.02 + 0.05 * 0.01) / 2.05
    assert metrics["cvar_95_1bar"] == pytest.approx(expected_cvar95, abs=1e-9)
    assert metrics["var_95_1bar"] == pytest.approx(0.01, abs=1e-9)        # ceil(2.05) = 3rd worst
    assert math.isnan(metrics["cvar_975_1bar"]) is False                  # m = 1.025 >= 1
    assert metrics["cvar_975_1bar"] == pytest.approx((0.04 + 0.025 * 0.02) / 1.025, abs=1e-9)


def test_flat_strategy_has_zero_tail_loss():
    df = pd.DataFrame({"date": pd.bdate_range("2020-01-01", periods=60),
                       "close": np.linspace(100, 80, 60), "open": np.linspace(100, 80, 60)})
    _, _, metrics = backtest_from_positions(df, positions=pd.Series([0] * 60), config=BacktestConfig())
    assert metrics["cvar_95_1bar"] == 0.0 and metrics["var_95_1bar"] == 0.0
