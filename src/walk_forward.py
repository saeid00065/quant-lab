"""Walk-forward optimization (rolling or anchored in-sample fit, then an untouched out-of-sample test).

For each fold the parameter grid is ranked on the in-sample (IS) bars only; the best set is then applied to
the next out-of-sample (OOS) bars. OOS positions are computed from data up to the end of that OOS window
(earlier bars are allowed as indicator history; later bars are never passed in). All OOS positions are
stitched into one series and run through `backtest_from_positions` once, so fills, costs and positions carried
across fold boundaries are handled by the same engine as any other backtest.

Every trial (fold x parameter set) is kept in `trials`, not only the winners.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal

import numpy as np
import pandas as pd

from .backtest import BacktestConfig, backtest_from_positions, compute_metrics

Objective = Literal["sharpe", "total_return", "cagr", "max_drawdown", "sortino"]
SignalFn = Callable[..., pd.Series]


@dataclass(frozen=True)
class Fold:
    fold: int
    is_start: int  # positional, half-open [start, end)
    is_end: int
    oos_start: int
    oos_end: int


def walk_forward_splits(
    n: int,
    *,
    is_len: int,
    oos_len: int,
    step: int | None = None,
    gap: int = 0,
    anchored: bool = False,
) -> list[Fold]:
    """Index windows for walk-forward.

    Rolling: IS = [k*step, k*step + is_len), OOS = [IS end + gap, IS end + gap + oos_len).
    Anchored: IS always starts at 0 and grows. `gap` bars between IS and OOS are used by neither (purge for
    label/holding horizons). `step` defaults to `oos_len`, so OOS windows tile without overlap.
    The last OOS window is cut at `n`; a fold with no OOS bars is dropped.
    """
    step = oos_len if step is None else step
    if min(is_len, oos_len, step) <= 0 or gap < 0:
        raise ValueError("is_len, oos_len and step must be > 0 and gap >= 0")
    folds, k = [], 0
    while True:
        is_start = 0 if anchored else k * step
        is_end = k * step + is_len
        oos_start = is_end + gap
        if oos_start >= n:
            break
        folds.append(Fold(k, is_start, is_end, oos_start, min(oos_start + oos_len, n)))
        k += 1
    return folds


@dataclass
class WalkForwardResult:
    folds: pd.DataFrame      # one row per fold: windows, chosen params, IS objective, OOS metrics, WFE
    trials: pd.DataFrame     # every (fold, params) evaluated in-sample
    equity: pd.DataFrame     # stitched OOS backtest
    trades: pd.DataFrame
    metrics: dict            # metrics of the stitched OOS backtest


def _segment_metrics(equity: pd.DataFrame, periods_per_year: float) -> dict:
    rets = equity["strategy_return"].astype(float)
    growth = float((1 + rets).prod())
    n = len(rets)
    std = float(rets.std(ddof=0))
    eq = (1 + rets).cumprod()
    return {
        "total_return": growth - 1,
        "cagr": growth ** (periods_per_year / n) - 1 if n and growth > 0 else np.nan,
        "sharpe": float(rets.mean() / std * np.sqrt(periods_per_year)) if std else np.nan,
        "max_drawdown": float((eq / eq.cummax() - 1).min()) if n else np.nan,
    }


def walk_forward(
    df: pd.DataFrame,
    *,
    signal_fn: SignalFn,
    param_grid: list[dict],
    folds: list[Fold],
    config: BacktestConfig | None = None,
    objective: Objective = "sharpe",
    periods_per_year: float = 252.0,
) -> WalkForwardResult:
    """Run walk-forward with `signal_fn(df_slice, **params) -> positions` (0/1, same index as df_slice).

    `signal_fn` must be causal: positions[t] may use only rows <= t of the slice it is given.
    Selection: highest objective in-sample (max_drawdown: closest to 0); ties go to the earlier grid entry;
    NaN objectives never win. If every set is NaN the fold stays flat (chosen params = None).
    WFE (walk-forward efficiency) = OOS CAGR / IS CAGR of the chosen set; undefined (NaN) when IS CAGR <= 0.
    Note: `compute_metrics` (used for the stitched result and IS ranking) annualizes with 252 periods/year.
    """
    config = config or BacktestConfig()
    if not folds:
        raise ValueError("No folds")
    if not param_grid:
        raise ValueError("Empty param_grid")
    df = df.reset_index(drop=True)
    stitched = pd.Series(0, index=df.index, dtype=int)
    trial_rows, fold_rows = [], []

    for f in folds:
        is_df = df.iloc[f.is_start:f.is_end].reset_index(drop=True)
        best, best_score, best_is = None, -np.inf, None
        for j, params in enumerate(param_grid):
            pos = signal_fn(is_df, **params).reset_index(drop=True)
            _, _, m = backtest_from_positions(is_df, positions=pos, config=config)
            score = m.get(objective, np.nan)
            trial_rows.append({"fold": f.fold, "param_index": j, **params, **m})
            if score is not None and not np.isnan(score) and score > best_score:
                best, best_score, best_is = params, score, m

        row = {"fold": f.fold, "is_start": df["date"].iloc[f.is_start], "is_end": df["date"].iloc[f.is_end - 1],
               "oos_start": df["date"].iloc[f.oos_start], "oos_end": df["date"].iloc[f.oos_end - 1],
               "params": best, f"is_{objective}": best_score if best is not None else np.nan,
               "is_cagr": best_is["cagr"] if best_is else np.nan}
        if best is not None:
            hist = df.iloc[:f.oos_end].reset_index(drop=True)
            pos = signal_fn(hist, **best).reset_index(drop=True)
            stitched.iloc[f.oos_start:f.oos_end] = pos.iloc[f.oos_start:f.oos_end].astype(int).to_numpy()
        fold_rows.append(row)

    start, end = folds[0].oos_start, folds[-1].oos_end
    oos_df = df.iloc[start:end].reset_index(drop=True)
    equity, trades, metrics = backtest_from_positions(
        oos_df, positions=stitched.iloc[start:end].reset_index(drop=True), config=config)

    for f, row in zip(folds, fold_rows):
        seg = _segment_metrics(equity.iloc[f.oos_start - start:f.oos_end - start], periods_per_year)
        row.update({f"oos_{k}": v for k, v in seg.items()})
        is_cagr = row["is_cagr"]
        row["wfe"] = seg["cagr"] / is_cagr if is_cagr is not None and is_cagr > 0 and not np.isnan(seg["cagr"]) else np.nan

    return WalkForwardResult(pd.DataFrame(fold_rows), pd.DataFrame(trial_rows), equity, trades, metrics)


def sma_crossover_positions(df: pd.DataFrame, *, fast: int, slow: int) -> pd.Series:
    """Causal long/flat SMA crossover for `walk_forward` (flat during warm-up)."""
    from .strategy import sma_crossover_signals
    return sma_crossover_signals(df, fast=fast, slow=slow)["position"]


def sma_grid(fast: range, slow: range) -> list[dict]:
    return [{"fast": a, "slow": b} for a in fast for b in slow if a < b]


__all__ = ["Fold", "walk_forward_splits", "walk_forward", "WalkForwardResult",
           "sma_crossover_positions", "sma_grid", "compute_metrics"]
