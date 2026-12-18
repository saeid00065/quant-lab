"""Cross-check of src/indicators.py and src/backtest.py metrics against gs-quant (independent reference).

gs-quant (Goldman Sachs, Apache-2.0) is a separately written implementation of the same formulas.
Only its offline `gs_quant.timeseries` functions are used; nothing here calls a GS API.
Install with: pip install -r requirements-reference.txt   (pinned version, tested with gs-quant 2.5.1)
Without gs-quant every test here is SKIPPED — a skip is "not run", not a pass.

Convention differences, found by reading gs-quant's source and by the tests below:
  - Warm-up: quant-lab returns NaN until a full window exists (min_periods=length). gs-quant with
    Window(n, 0) computes on partial windows from bar 0. Values are compared only where quant-lab is defined.
  - EMA: gs `exponential_moving_average(x, beta)` uses alpha = 1 - beta, so span n <=> beta = 1 - 2/(n+1).
    Both seed with x[0] (adjust=False).
  - RSI: both are Wilder smoothing seeded with the first gain/loss; identical where both are defined.
    Difference: when the average loss is 0, gs-quant returns 100 and quant-lab returns NaN.
  - MACD: gs `macd(x, 12, 26, 1)` is the MACD line. gs `macd(x, 12, 26, 9)` smooths a line that starts at
    bar 0, while quant-lab's signal line starts at the first defined MACD value (bar 25); the two signal
    lines differ (seed) and are not compared directly. quant-lab's signal = gs EMA of the dropna'd MACD line.
  - Volatility: gs uses sample std (ddof=1) x sqrt(annualization) x 100. quant-lab's Sharpe uses population
    std (ddof=0) x sqrt(252), with no risk-free rate. Converted explicitly below.
  - Sharpe/CAGR: gs `sharpe_ratio` needs a GS rates API (excess returns vs. a currency rate) and defines
    return as CAGR on 365.25 calendar days; quant-lab uses mean bar return x 252 and (bars-1)/252 years.
    These are different definitions: not compared.
  - Annualization: gs infers the factor from the spacing of the dates (252 for daily). quant-lab
    hard-codes 252 bars/year, which is only right for daily bars.

Tolerance: 1e-9 absolute (prices ~100, equity ~1e4 -> relative ~1e-13 rounding expected; anything at
1e-9 is a real difference). Paths are seeded (numpy default_rng) so runs are reproducible.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.backtest import BacktestConfig, backtest_from_positions
from src.indicators import ema, macd, rsi, sma

gsq = pytest.importorskip("gs_quant.timeseries", reason="gs-quant not installed (requirements-reference.txt)")
Window = gsq.Window

TOL = 1e-9
SEEDS = [0, 1, 2, 3, 4]


def _prices(seed: int, n: int = 400) -> pd.Series:
    rng = np.random.default_rng(seed)
    return pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, n))), index=pd.bdate_range("2023-01-02", periods=n))


def _bars(seed: int, n: int = 300) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    prev_close = np.concatenate([[100.0], close[:-1]])
    open_ = prev_close * np.exp(rng.normal(0, 0.004, n))
    return pd.DataFrame({"date": pd.bdate_range("2023-01-02", periods=n), "open": open_, "close": close})


def _positions(seed: int, n: int) -> pd.Series:
    rng = np.random.default_rng(seed + 100)
    pos = (rng.random(n) < 0.5).astype(int)
    pos[0] = 0  # bar-0 entries are covered by test_metrics_match_gs_with_bar0_entry
    return pd.Series(pos)


def _max_abs_diff(a: pd.Series, b: pd.Series) -> float:
    joined = pd.concat([a, b], axis=1).dropna()
    assert len(joined) > 0, "nothing to compare"
    return float((joined.iloc[:, 0] - joined.iloc[:, 1]).abs().max())


# ---------- indicators ----------

@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("n", [5, 20, 50])
def test_sma_matches_gs(seed, n):
    x = _prices(seed)
    ours = sma(x, n)
    assert ours.iloc[: n - 1].isna().all()
    assert _max_abs_diff(ours, gsq.moving_average(x, Window(n, 0))) < TOL


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("n", [5, 12, 26])
def test_ema_matches_gs(seed, n):
    x = _prices(seed)
    ours = ema(x, n)
    assert ours.iloc[: n - 1].isna().all()
    assert _max_abs_diff(ours, gsq.exponential_moving_average(x, beta=1 - 2 / (n + 1))) < TOL


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("n", [7, 14, 21])
def test_rsi_matches_gs(seed, n):
    x = _prices(seed)
    ours = rsi(x, n)
    assert ours.first_valid_index() == x.index[n]  # n diffs needed
    ref = gsq.relative_strength_index(x, Window(n, 0))
    assert _max_abs_diff(ours, ref) < TOL
    assert ours.notna().sum() == len(x) - n


def test_rsi_zero_loss_convention_differs():
    """Documented difference, not a pass/fail of either: only gains -> gs 100, quant-lab NaN."""
    x = pd.Series(np.arange(100.0, 130.0), index=pd.bdate_range("2023-01-02", periods=30))
    assert rsi(x, 14).iloc[14:].isna().all()
    assert (gsq.relative_strength_index(x, Window(14, 0)) == 100).all()


@pytest.mark.parametrize("seed", SEEDS)
def test_macd_matches_gs(seed):
    x = _prices(seed)
    ours = macd(x, 12, 26, 9)
    assert ours["macd"].first_valid_index() == x.index[25]
    assert _max_abs_diff(ours["macd"], gsq.macd(x, 12, 26, 1)) < TOL
    ref_signal = gsq.exponential_moving_average(ours["macd"].dropna(), beta=1 - 2 / 10)
    assert ours["macd_signal"].first_valid_index() == x.index[25 + 8]
    assert _max_abs_diff(ours["macd_signal"], ref_signal) < TOL
    assert _max_abs_diff(ours["macd_hist"], ours["macd"] - ref_signal) < TOL


# ---------- backtest metrics ----------

def _run(seed: int, execution: str):
    df = _bars(seed)
    cfg = BacktestConfig(initial_capital=10_000.0, fee_bps=5.0, slippage_bps=2.0, execution=execution)
    eq, trades, metrics = backtest_from_positions(df, positions=_positions(seed, len(df)), config=cfg)
    curve = pd.Series(eq["equity"].to_numpy(), index=pd.DatetimeIndex(eq["date"]))
    # Equity before bar 0 = initial capital; dated one day earlier so every bar return is a gs return.
    with_capital = pd.concat([pd.Series([cfg.initial_capital], index=[curve.index[0] - pd.Timedelta(days=1)]), curve])
    return eq, metrics, curve, with_capital


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("execution", ["close", "open_next"])
def test_max_drawdown_matches_gs(seed, execution):
    _, metrics, _, with_capital = _run(seed, execution)
    ref = float(gsq.max_drawdown(with_capital).min())
    assert ref < 0
    assert abs(metrics["max_drawdown"] - ref) < TOL


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("execution", ["close", "open_next"])
def test_total_return_matches_gs(seed, execution):
    _, metrics, _, with_capital = _run(seed, execution)
    ref = float(gsq.returns(with_capital, len(with_capital) - 1).iloc[-1])
    assert abs(metrics["total_return"] - ref) < TOL


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("execution", ["close", "open_next"])
def test_bar_returns_and_sharpe_match_gs(seed, execution):
    eq, metrics, _, with_capital = _run(seed, execution)
    gs_rets = gsq.returns(with_capital).iloc[1:]
    assert np.allclose(gs_rets.to_numpy(), eq["strategy_return"].to_numpy(), rtol=0, atol=TOL)

    n = len(gs_rets)
    gs_vol = float(gsq.volatility(with_capital, annualization_factor=252).iloc[-1]) / 100  # ddof=1, x sqrt(252)
    pop_vol = gs_vol * np.sqrt((n - 1) / n)  # -> ddof=0, the quant-lab convention
    ref_sharpe = float(gsq.mean(gs_rets).iloc[-1]) * 252 / pop_vol
    assert abs(metrics["sharpe"] - ref_sharpe) < 1e-7  # Sharpe ~1, built from ~300 terms: allow 1e-7


def test_gs_infers_daily_annualization_252():
    """gs-quant reads 252 from daily dates; quant-lab assumes 252 for any bar size (see module docstring)."""
    x = _prices(0, 60)
    assert np.isclose(gsq.volatility(x).iloc[-1], gsq.volatility(x, annualization_factor=252).iloc[-1])


# ---------- regression: issue found by this cross-check (fixed) ----------

def test_close_mode_bar0_entry_cost_counted():
    """close mode, entry on bar 0: the entry cost was once left out of total_return/CAGR/max_drawdown."""
    # Hand-computed: 1% round cost on entry at bar 0 -> 9,900; +10% on the last bar -> 10,890.
    df = pd.DataFrame({"date": pd.bdate_range("2024-01-01", periods=4), "open": [100.0] * 4,
                       "close": [100.0, 100.0, 100.0, 110.0]})
    cfg = BacktestConfig(initial_capital=10_000.0, fee_bps=50.0, slippage_bps=50.0, execution="close")
    eq, _, metrics = backtest_from_positions(df, positions=pd.Series([1, 1, 1, 1]), config=cfg)
    assert eq["equity"].iloc[-1] == pytest.approx(10_890.0)
    assert metrics["total_return"] == pytest.approx(0.089, abs=TOL)
    assert metrics["max_drawdown"] == pytest.approx(-0.01, abs=TOL)
    assert metrics["cagr"] == pytest.approx(1.089 ** (252 / 3) - 1, rel=TOL)  # 3 bars of price movement


@pytest.mark.parametrize("seed", SEEDS)
def test_metrics_match_gs_with_bar0_entry(seed):
    """Same gs-quant checks as above, but with a position on bar 0 in close mode."""
    df = _bars(seed)
    pos = _positions(seed, len(df))
    pos.iloc[0] = 1
    cfg = BacktestConfig(execution="close")
    eq, _, metrics = backtest_from_positions(df, positions=pos, config=cfg)
    curve = pd.Series(eq["equity"].to_numpy(), index=pd.DatetimeIndex(eq["date"]))
    with_capital = pd.concat([pd.Series([cfg.initial_capital], index=[curve.index[0] - pd.Timedelta(days=1)]), curve])
    assert abs(metrics["max_drawdown"] - float(gsq.max_drawdown(with_capital).min())) < TOL
    assert abs(metrics["total_return"] - float(gsq.returns(with_capital, len(with_capital) - 1).iloc[-1])) < TOL
