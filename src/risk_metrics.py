"""Historical Value-at-Risk and Conditional Value-at-Risk (CVaR, a.k.a. Expected Shortfall).

Conventions (stated, not hidden):
- Input: a 1-D series of simple per-period returns (e.g. daily strategy returns). Loss L = -r.
- Output: VaR and CVaR as POSITIVE loss fractions of equity per period (0.02 = a 2% loss).
  A negative value means even the tail is a gain.
- Method: historical (empirical) distribution, every observation weighted 1/n. No distributional fit.
- Tail size m = n * (1 - alpha), possibly fractional. With returns sorted ascending r_(1) <= ... <= r_(n):
    VaR_alpha  = -r_(ceil(m))                                   (lower empirical (1-alpha)-quantile)
    CVaR_alpha = -(1/m) * [ r_(1) + ... + r_(k) + (m - k) * r_(k+1) ],  k = floor(m)
  i.e. the mean of exactly the worst m observations, the last one counted fractionally
  (Acerbi & Tasche 2002). This equals the Rockafellar-Uryasev minimum
    min_c  c + 1/(n(1-alpha)) * sum_i max(L_i - c, 0).
- Undefined -> NaN (never 0): when m < 1, i.e. fewer than one whole observation lies in the tail.
- NaN/inf returns raise ValueError: nothing is dropped silently.
"""
from __future__ import annotations

import math

import numpy as np


def _clean(returns, alpha: float) -> np.ndarray:
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"alpha must be in (0, 1), got {alpha!r}")
    r = np.asarray(returns, dtype=float).ravel()
    if not np.all(np.isfinite(r)):
        raise ValueError("returns contain NaN or inf; clean them explicitly before computing VaR/CVaR")
    return r


def historical_var_cvar(returns, alpha: float = 0.95) -> tuple[float, float]:
    """Return (VaR, CVaR) at confidence `alpha` as positive per-period loss fractions. See module docstring."""
    r = np.sort(_clean(returns, alpha))
    n = r.size
    m = n * (1.0 - alpha)
    # guard against float noise such as 10 * (1 - 0.8) = 1.9999999999999996
    if abs(m - round(m)) < 1e-9:
        m = float(round(m))
    if n == 0 or m < 1.0:
        return math.nan, math.nan
    k = int(math.floor(m))
    var = -float(r[int(math.ceil(m)) - 1])
    tail_sum = float(r[:k].sum())
    if m > k:
        tail_sum += (m - k) * float(r[k])
    cvar = -tail_sum / m
    return var, cvar


def historical_cvar(returns, alpha: float = 0.95) -> float:
    return historical_var_cvar(returns, alpha)[1]
