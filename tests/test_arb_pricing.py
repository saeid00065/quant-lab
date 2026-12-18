"""Hand-computed expected values for the arbitrage pricing core, run on every available core.

The OCaml case is skipped (shown as SKIPPED, not passed) when engine/ocaml is not built.
Tolerance: 1e-9 relative, float rounding only.
"""
import math

import pytest

from src.arb import pricing
from src.arb.core import OCamlCore, PythonCore, find_binary
from src.arb.pricing import InvalidInput


def _cores():
    yield pytest.param("python", id="python")
    yield pytest.param("ocaml", id="ocaml", marks=pytest.mark.skipif(
        find_binary() is None, reason="OCaml core not built (cd engine/ocaml && dune build)"))


@pytest.fixture(params=list(_cores()))
def core(request):
    c = PythonCore() if request.param == "python" else OCamlCore(find_binary())
    yield c
    c.close()


def close(a, b):
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


def test_cross_walks_two_levels(core):
    # step 1: 100 x 102, q=1, fees .1+.102=.202, net 1.798
    # step 2: 101 x 102 (0.5 left), q=.5, fees .0505+.051=.1015, net .3985
    # step 3: 101 x 100.5 -> edge negative, stop
    r = core.cross(0.001, 0.001, 0.0, 10.0, [(100, 1), (101, 2)], [(102, 1.5), (100.5, 1)])
    assert close(r.filled, 1.5)
    assert close(r.buy_notional, 150.5)
    assert close(r.sell_notional, 153.0)
    assert close(r.fees, 0.3035)
    assert close(r.net, 2.1965)
    assert close(r.net_bps, 2.1965 / 150.5 * 1e4)


def test_cross_respects_max_qty_and_fees_and_min_edge(core):
    r = core.cross(0.001, 0.001, 0.0, 0.25, [(100, 1)], [(102, 1)])
    assert close(r.filled, 0.25) and close(r.net, 0.25 * 1.798)
    # gap 5 bps, fees 20 bps -> nothing
    r = core.cross(0.001, 0.001, 0.0, 10.0, [(100.1, 1)], [(100.15, 1)])
    assert r.filled == 0 and r.net == 0 and math.isnan(pricing.CrossResult(0, 0, 0, 0, 0).net_bps)
    # edge 179.8 bps < required 200 bps
    assert core.cross(0.001, 0.001, 0.02, 10.0, [(100, 1)], [(102, 1)]).filled == 0


def test_cross_empty_side_is_no_trade(core):
    assert core.cross(0.0, 0.0, 0.0, 1.0, [], [(102, 1)]).filled == 0


@pytest.mark.parametrize("asks,bids,fee", [
    ([(101, 1), (100, 1)], [(102, 1)], 0.0),       # asks not ascending
    ([(100, 1)], [(99, 1), (100, 1)], 0.0),        # bids not descending
    ([(100, 0)], [(102, 1)], 0.0),                 # zero qty
    ([(100, 1)], [(102, 1)], 1.0),                 # fee 100%
    ([(float("nan"), 1)], [(102, 1)], 0.0),
])
def test_cross_rejects_bad_input(core, asks, bids, fee):
    with pytest.raises(InvalidInput):
        core.cross(fee, 0.0, 0.0, 1.0, asks, bids)


def test_triangle_hand_value(core):
    btc = (0.01 + 500 / 50100) * 0.999
    eth = btc / 0.05 * 0.999
    usdt = eth * 2510 * 0.999
    legs = [(0.001, "BUY", [(50000, 0.01), (50100, 1)]),
            (0.001, "BUY", [(0.05, 100)]),
            (0.001, "SELL", [(2510, 100)])]
    assert close(core.triangle(1000, legs), usdt)
    assert core.triangle(1e9, legs) is None   # too thin for the whole amount


def test_triangle_no_fee_no_spread_is_identity(core):
    # BTC=50000 USDT, ETH=0.05 BTC=2500 USDT, consistent prices and no fees -> back to start
    legs = [(0.0, "BUY", [(50000, 10)]), (0.0, "BUY", [(0.05, 1000)]), (0.0, "SELL", [(2500, 1000)])]
    assert close(core.triangle(1000, legs), 1000)


def test_basis_components(core):
    b = core.basis(100, 100.1, 0.001, 0.0005, 0.0001, 3, 30)
    assert close(b.entry_basis, 0.001)
    assert close(b.funding, 0.009)
    assert close(b.fees_rt, 0.003)
    assert close(b.net, 0.006)
    assert close(b.annualized, 0.073)
    # negative funding: the short perp pays
    b = core.basis(100, 100, 0.0, 0.0, -0.0001, 3, 10)
    assert close(b.net, -0.003)
