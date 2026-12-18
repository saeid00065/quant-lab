"""Lesson 1 in practice — Chapter 1 concepts used on real data: GLD (gold ETF) and SPY (S&P 500 ETF).

Run:  python lessons/ch01_practice.py
Data: Yahoo Finance via yfinance, daily, 2015-01-02 .. 2026-11-30, auto_adjust=True (prices adjusted for
splits AND dividends, so SPY returns include dividends). Raw download is saved to data/raw/yahoo/ (git-ignored)
and its SHA-256 printed so the run can be reproduced. This is descriptive analysis, not a strategy backtest.
"""
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

START, END = "2015-01-01", "2026-12-01"
raw = Path("data/raw/yahoo/GLD_SPY_1d_adj_2015_2026-11.csv")
if not raw.exists():
    raw.parent.mkdir(parents=True, exist_ok=True)
    yf.download(["GLD", "SPY"], start=START, end=END, auto_adjust=True, progress=False)["Close"].to_csv(raw)
px = pd.read_csv(raw, index_col=0, parse_dates=True)
print(f"data {raw}  sha256 {hashlib.sha256(raw.read_bytes()).hexdigest()[:16]}...")

# ---- 0. Quality check first (never skip): dates unique & sorted, no gaps in values, no crazy moves
assert px.index.is_unique and px.index.is_monotonic_increasing
print(f"0. QC: {len(px)} days {px.index[0].date()}..{px.index[-1].date()}, NaN per column {px.isna().sum().to_dict()}")
px = px.dropna()                                            # rows kept: both assets traded that day
rets = px.pct_change().dropna()                             # simple daily returns
for t in rets:  # list the biggest moves with dates so they can be checked against the news (kept, not removed)
    big = rets[t].loc[rets[t].abs().nlargest(3).index]
    print(f"   {t} biggest days: " + ", ".join(f"{d.date()} {v:+.1%}" for d, v in big.items()))

# ---- 1. Return and risk per year — the two numbers to know about anything you hold
yrs = (px.index[-1] - px.index[0]).days / 365.25
cagr = (px.iloc[-1] / px.iloc[0]) ** (1 / yrs) - 1          # what you actually earned per year
vol = rets.std() * np.sqrt(252)                            # typical yearly swing
arith = rets.mean() * 252
print("1. per year:")
for t in px:
    print(f"   {t}: CAGR {cagr[t]:.1%}  vol {vol[t]:.1%}  mean*252 {arith[t]:.1%}  "
          f"(gap = volatility drag ~ vol^2/2 = {vol[t]**2/2:.1%})")

# ---- 2. Worst cases — what risk feels like
dd = px / px.cummax() - 1
print(f"2. max drawdown: {dd.min().round(3).to_dict()}  worst day: {rets.min().round(3).to_dict()}")

# ---- 3. Correlation -> diversification: is a 60/40 SPY/GLD mix less risky?
corr = rets.corr().loc["GLD", "SPY"]
w = np.array([0.4, 0.6])                                   # GLD, SPY (column order)
cov = rets.cov() * 252
port_vol_formula = np.sqrt(w @ cov.values @ w)             # sigma_p = sqrt(w' C w)
mix = (rets * w).sum(axis=1)                               # rebalanced daily to 40/60
print(f"3. corr GLD-SPY {corr:.2f};  40/60 vol by formula {port_vol_formula:.1%}, "
      f"measured {mix.std() * np.sqrt(252):.1%}, vs SPY alone {vol['SPY']:.1%}")
mix_eq = (1 + mix).cumprod()
print(f"   40/60 mix: CAGR {mix_eq.iloc[-1] ** (1 / yrs) - 1:.1%}  max drawdown {(mix_eq / mix_eq.cummax() - 1).min():.1%}")

# ---- 4. Beta (CAPM): how much does gold move when stocks move?
beta = rets.cov().loc["GLD", "SPY"] / rets["SPY"].var()
crash = rets.loc["2020-02-20":"2020-03-23"]
print(f"4. beta of GLD vs SPY {beta:.2f};  Feb-Mar 2020 crash: SPY {(1 + crash['SPY']).prod() - 1:.1%}, "
      f"GLD {(1 + crash['GLD']).prod() - 1:.1%}")

# ---- 5. Position sizing from volatility: how much to buy so a normal bad day costs ~$X
account, max_daily_loss = 10_000, 100                       # risk $100 on a "2-sigma" day
for t in px:
    d_vol = rets[t].std()
    size = max_daily_loss / (2 * d_vol)
    print(f"5. {t}: daily vol {d_vol:.2%} -> position ${size:,.0f} ({size / account:.0%} of account)")

# ---- 6. Time value of money: $200/month saved for 10 years at each asset's past CAGR vs 4% cash
for name, r in [("cash 4%", 0.04), ("GLD", cagr["GLD"]), ("SPY", cagr["SPY"])]:
    m = (1 + r) ** (1 / 12) - 1
    fv = 200 * ((1 + m) ** 120 - 1) / m                    # future value of a monthly annuity
    print(f"6. $200/month x 10y at {name} ({r:.1%}/yr): ${fv:,.0f}  (paid in $24,000)")
print("   Past returns are not a forecast; this shows the math, not a promise.")
