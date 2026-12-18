"""Monte Carlo robustness tools for backtests.

1. `block_bootstrap`: resample a strategy's own per-bar returns (circular blocks keep short-range
   autocorrelation) to see the spread of total return and drawdown that the same returns could have produced
   in another order. It does not create new market regimes and assumes the returns are roughly stationary.
2. `gbm_ohlc`: synthetic price paths with no edge by construction (geometric Brownian motion). Running a
   strategy on many of them gives a null distribution of its metrics. These paths are a technical tool only;
   results on them are not evidence about real markets.
All randomness goes through `numpy.random.default_rng(seed)` so runs are reproducible.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def max_drawdown(equity: np.ndarray) -> np.ndarray:
    """Max drawdown (<= 0) along the last axis of an equity array."""
    eq = np.asarray(equity, dtype=float)
    return (eq / np.maximum.accumulate(eq, axis=-1) - 1).min(axis=-1)


def block_bootstrap(returns, *, n_sims: int, block_len: int = 1, seed: int) -> np.ndarray:
    """(n_sims, n) array of resampled returns: random circular blocks of `block_len` bars, cut to length n."""
    r = np.asarray(returns, dtype=float)
    n = len(r)
    if n == 0 or n_sims <= 0 or not 1 <= block_len <= n:
        raise ValueError("need returns, n_sims > 0 and 1 <= block_len <= len(returns)")
    if not np.isfinite(r).all():
        raise ValueError("returns contain NaN/inf")
    rng = np.random.default_rng(seed)
    n_blocks = -(-n // block_len)
    starts = rng.integers(0, n, size=(n_sims, n_blocks))
    idx = (starts[:, :, None] + np.arange(block_len)) % n
    return r[idx.reshape(n_sims, -1)[:, :n]]


def path_stats(sim_returns: np.ndarray, *, periods_per_year: float = 252.0) -> pd.DataFrame:
    """Per-simulation total return, CAGR, max drawdown and Sharpe (mean/std * sqrt(periods); NaN if std=0)."""
    r = np.atleast_2d(np.asarray(sim_returns, dtype=float))
    eq = np.cumprod(1 + r, axis=1)
    growth = eq[:, -1]
    std = r.std(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        sharpe = np.where(std > 0, r.mean(axis=1) / std * np.sqrt(periods_per_year), np.nan)
        cagr = np.where(growth > 0, growth ** (periods_per_year / r.shape[1]) - 1, np.nan)
    eq0 = np.concatenate([np.ones((len(r), 1)), eq], axis=1)  # drawdown measured from the starting equity
    return pd.DataFrame({"total_return": growth - 1, "cagr": cagr,
                         "max_drawdown": max_drawdown(eq0), "sharpe": sharpe})


def summarize(stats: pd.DataFrame, observed: dict | None = None,
              quantiles=(0.05, 0.25, 0.5, 0.75, 0.95)) -> pd.DataFrame:
    """Quantiles per metric; with `observed`, also the share of simulations <= the observed value."""
    out = stats.quantile(list(quantiles)).T
    out.columns = [f"q{int(q * 100):02d}" for q in quantiles]
    out["mean"] = stats.mean()
    if observed:
        out["observed"] = pd.Series(observed)
        out["pct_rank_of_observed"] = pd.Series(
            {k: float((stats[k].dropna() <= v).mean()) for k, v in observed.items() if k in stats})
    return out


def gbm_ohlc(*, n_paths: int, n_bars: int, mu: float, sigma: float, s0: float = 100.0, seed: int,
             start: str = "2000-01-03", freq: str = "B") -> list[pd.DataFrame]:
    """GBM paths with per-bar log-return drift mu - sigma^2/2 and vol sigma (so E[S_t+1/S_t] = e^mu).

    Each bar: open = previous close (no gaps), close from GBM; high/low = max/min(open, close). Bars have
    no intrabar range, so do not use these paths to test stops or limits.
    """
    if n_paths <= 0 or n_bars <= 0 or sigma < 0:
        raise ValueError("n_paths, n_bars > 0 and sigma >= 0 required")
    rng = np.random.default_rng(seed)
    logr = (mu - 0.5 * sigma ** 2) + sigma * rng.standard_normal((n_paths, n_bars))
    close = s0 * np.exp(np.cumsum(logr, axis=1))
    openp = np.concatenate([np.full((n_paths, 1), s0), close[:, :-1]], axis=1)
    dates = pd.date_range(start, periods=n_bars, freq=freq)
    return [pd.DataFrame({"date": dates, "open": o, "high": np.maximum(o, c), "low": np.minimum(o, c),
                          "close": c, "volume": 0.0}) for o, c in zip(openp, close)]
