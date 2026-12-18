"""OCaml core vs Python reference on random books (hypothesis, fixed derandomized seed).

Two independent implementations of the same written spec must agree within
1e-9 relative. Skipped (not passed) when the OCaml core is not built.
"""
import math

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from src.arb.core import OCamlCore, PythonCore, find_binary

pytestmark = pytest.mark.skipif(find_binary() is None, reason="OCaml core not built")

PY = PythonCore()
_OC = None


def oc():
    global _OC
    if _OC is None:
        _OC = OCamlCore(find_binary())
    return _OC


px = st.floats(1.0, 1000.0, allow_nan=False)
qty = st.floats(0.001, 5.0, allow_nan=False)
fee = st.floats(0.0, 0.005)


def side(ascending):
    return st.lists(st.tuples(px, qty), min_size=0, max_size=8).map(
        lambda lv: sorted(lv, key=lambda x: x[0], reverse=not ascending))


def same(a, b):
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


SET = settings(max_examples=400, derandomize=True, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@SET
@given(side(True), side(False), fee, fee, st.floats(-0.01, 0.01), st.floats(0.01, 20))
def test_cross_parity(asks, bids, fb, fs, me, mq):
    a = PY.cross(fb, fs, me, mq, asks, bids)
    b = oc().cross(fb, fs, me, mq, asks, bids)
    for f in ("filled", "buy_notional", "sell_notional", "fees", "net"):
        assert same(getattr(a, f), getattr(b, f)), f


@SET
@given(st.floats(1, 5000), st.lists(st.tuples(fee, st.sampled_from(["BUY", "SELL"])), min_size=3, max_size=3),
       side(True), side(False), side(True))
def test_triangle_parity(start, fs, b1, b2, b3):
    books = [b1, b2, b3]
    legs = []
    for (f, s), bk in zip(fs, books):
        lv = sorted(bk, key=lambda x: x[0], reverse=(s == "SELL"))
        legs.append((f, s, lv))
    a = PY.triangle(start, legs)
    b = oc().triangle(start, legs)
    assert (a is None) == (b is None)
    if a is not None:
        assert same(a, b)


@SET
@given(px, px, fee, fee, st.floats(-0.003, 0.003), st.sampled_from([1.0, 3.0, 6.0, 24.0]), st.floats(0.5, 90))
def test_basis_parity(sa, pb, f1, f2, fr, ipd, hd):
    a = PY.basis(sa, pb, f1, f2, fr, ipd, hd)
    b = oc().basis(sa, pb, f1, f2, fr, ipd, hd)
    for f in ("entry_basis", "funding", "fees_rt", "net", "annualized"):
        assert same(getattr(a, f), getattr(b, f)), f
