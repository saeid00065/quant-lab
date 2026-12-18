"""Lesson 1 — Book Chapter 1.1–1.3: the core ideas of quantitative finance, in code.

Run:  python lessons/ch01_concepts.py
Every number here is small enough to check by hand. Change them and predict the result before running.
"""
import numpy as np

# ---------------------------------------------------------------- 1. Expected return  E(R) = sum p_i * R_i
# A stock next year: 30% chance +20%, 50% chance +5%, 20% chance -15%
p = np.array([0.30, 0.50, 0.20])
R = np.array([0.20, 0.05, -0.15])
assert np.isclose(p.sum(), 1.0)          # probabilities must add to 1
ER = (p * R).sum()                         # 0.06 + 0.025 - 0.03 = 0.055
risk = np.sqrt((p * (R - ER) ** 2).sum())  # std dev of the outcomes = how wrong E(R) can be
print(f"1. Expected return {ER:.2%}, std dev {risk:.2%}")

# ---------------------------------------------------------------- 2. Time value of money
# FV = PV * (1 + r)^n          PV = FV / (1 + r)^n
PV, r, n = 1_000.0, 0.05, 10
FV = PV * (1 + r) ** n                     # 1628.89
print(f"2. $1,000 at 5% for 10 years -> ${FV:,.2f};  $1,628.89 in 10 years is worth ${FV / (1 + r) ** n:,.2f} today")

# ---------------------------------------------------------------- 3. Statistics on returns
# Daily returns of two assets, 5 days
a = np.array([0.01, -0.02, 0.03, 0.00, 0.01])
b = np.array([0.02, -0.01, 0.02, -0.01, 0.01])
mean_a = a.mean()                           # 0.006
var_a = a.var(ddof=1)                       # sample variance: divide by n-1
std_a = a.std(ddof=1)
cov_ab = np.cov(a, b, ddof=1)[0, 1]         # do they move together?
corr_ab = np.corrcoef(a, b)[0, 1]           # same, scaled to -1..+1
print(f"3. mean {mean_a:.4f}  var {var_a:.6f}  std {std_a:.4f}  cov {cov_ab:.6f}  corr {corr_ab:.3f}")
# Annualizing (252 trading days): mean x 252, std x sqrt(252). Assumes days are independent.
print(f"   annualized: mean {mean_a * 252:.1%}, vol {std_a * np.sqrt(252):.1%}")

# ---------------------------------------------------------------- 4. CAPM  E(Ri) = Rf + beta * (E(Rm) - Rf)
Rf, ERm, beta = 0.04, 0.10, 1.2
print(f"4. CAPM: beta 1.2 -> required return {Rf + beta * (ERm - Rf):.1%}")   # 4% + 1.2 * 6% = 11.2%
# Beta from data: beta = cov(asset, market) / var(market)
beta_est = np.cov(a, b, ddof=1)[0, 1] / b.var(ddof=1)                      # treat b as "the market"
print(f"   beta of a against b: {beta_est:.2f}")

# ---------------------------------------------------------------- 5. Simple vs log returns
p0, p1 = 100.0, 110.0
simple = p1 / p0 - 1            # 10%     -> add across ASSETS (portfolio = weighted sum)
logr = np.log(p1 / p0)          # 9.53%   -> add across TIME   (log returns of days sum to the period)
print(f"5. simple {simple:.2%}  log {logr:.2%};  +10% then -10% = {(1.1 * 0.9 - 1):.2%} (not zero!)")
