"""Safety and order-construction tests for the testnet executor. No network."""
from decimal import Decimal
import json

import pytest

from src.arb import testnet as T
from src.arb.core import PythonCore
from src.arb.venues import Book, Funding, Rules, floor_to


def test_binance_signature_matches_official_doc_example():
    # Example from Binance's public API docs (SIGNED endpoint section); demo key, not a credential.
    secret = "NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j"
    q = ("symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1"
         "&recvWindow=5000&timestamp=1499827319559")
    assert T.binance_signature(secret, q) == "c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71"


def test_only_testnet_hosts_can_receive_orders():
    assert "https://api.binance.com" not in T.TESTNET_ORDER_HOSTS
    assert "https://api.bybit.com" not in T.TESTNET_ORDER_HOSTS
    assert "https://fapi.binance.com" not in T.TESTNET_ORDER_HOSTS
    for key in T.KEY_ENV:
        c = T.TestnetClient(*key, dry_run=True)
        assert c.base in T.TESTNET_ORDER_HOSTS and "testnet" in c.base


def test_live_mode_without_keys_refuses(monkeypatch):
    for k, s in T.KEY_ENV.values():
        monkeypatch.delenv(k, raising=False)
        monkeypatch.delenv(s, raising=False)
    with pytest.raises(RuntimeError, match="need"):
        T.TestnetClient("binance", "spot", dry_run=False)


def test_price_rounding_never_more_aggressive():
    tick = Decimal("0.01")
    assert T.round_price(100.019, tick, "BUY") == Decimal("100.01")   # pay no more
    assert T.round_price(100.011, tick, "SELL") == Decimal("100.02")  # receive no less
    assert T.round_price(100.01, tick, "BUY") == Decimal("100.01")
    assert floor_to(Decimal("0.123456"), Decimal("0.0001")) == Decimal("0.1234")


def test_orders_are_limit_ioc():
    m, p, params = T.TestnetClient("binance", "spot").build_order("BTCUSDT", "BUY", Decimal("0.001"), Decimal("50000.10"))
    assert (m, p) == ("POST", "/api/v3/order")
    assert params["type"] == "LIMIT" and params["timeInForce"] == "IOC"
    assert params["quantity"] == "0.001" and params["price"] == "50000.1"
    m, p, params = T.TestnetClient("bybit", "perp").build_order("BTCUSDT", "SELL", Decimal("0.001"), Decimal("50000"))
    assert p == "/v5/order/create" and params["orderType"] == "Limit" and params["timeInForce"] == "IOC"
    assert params["category"] == "linear" and params["side"] == "Sell" and params["price"] == "50000"


def test_last_level_price():
    lv = [(100, 1), (101, 1), (102, 5)]
    assert T._last_level_price(lv, 0.5) == 100
    assert T._last_level_price(lv, 1.0) == 100
    assert T._last_level_price(lv, 1.5) == 101
    assert T._quote_walk_limit(lv, 150) == 101


# ---- executor with fake markets -------------------------------------------------

RULES = Rules(Decimal("0.01"), Decimal("0.0001"), Decimal("0.0001"), Decimal("5"))


class FakeMarket:
    def __init__(self, asks, bids, funding=0.0):
        self._a, self._b, self._f = asks, bids, funding

    def book(self, symbol, depth=20):
        return Book("x", "spot", symbol, self._a, self._b, None, 0)

    def rules(self, symbol):
        return RULES

    def funding(self, symbol):
        return Funding(self._f, 3.0, None, "test")


def make_exec(tmp_path, dry_run=True, **lim):
    ex = T.Executor(PythonCore(), tmp_path / "j.jsonl",
                    T.RiskLimits(kill_file=tmp_path / "KILL", **lim), dry_run=dry_run)
    return ex


def install(ex, key, market, fill_qty=None):
    c = T.TestnetClient(*key, dry_run=True)
    c.market = market
    if fill_qty is not None:  # simulate a live testnet fill of the given size
        def place(sym, side, q, p, _c=c):
            return T.Fill(_c.name, sym, side, q, p, "FILLED", fill_qty, float(p), "1")
        c.place_ioc = place
    ex._clients[key] = c
    return c


def journal(tmp_path):
    return [json.loads(x) for x in (tmp_path / "j.jsonl").read_text().splitlines()]


def test_cross_dry_run_builds_both_legs(tmp_path):
    ex = make_exec(tmp_path)
    install(ex, ("binance", "spot"), FakeMarket([(100.0, 1.0)], [(99.0, 1.0)]))
    install(ex, ("bybit", "spot"), FakeMarket([(103.0, 1.0)], [(102.0, 1.0)]))
    fills = ex.cross(("binance", "spot"), ("bybit", "spot"), "BTCUSDT", 10, 10, 0, 0.2)
    assert [f.side for f in fills] == ["BUY", "SELL"]
    assert all(f.status == "dry_run" for f in fills)
    assert fills[0].qty_req == fills[1].qty_req == Decimal("0.2")
    assert fills[0].price == Decimal("100") and fills[1].price == Decimal("102")
    assert not (tmp_path / "KILL").exists()


def test_cross_risk_limit_rejects(tmp_path):
    ex = make_exec(tmp_path, max_notional_per_order=10.0)
    install(ex, ("binance", "spot"), FakeMarket([(100.0, 1.0)], [(99.0, 1.0)]))
    install(ex, ("bybit", "spot"), FakeMarket([(103.0, 1.0)], [(102.0, 1.0)]))
    assert ex.cross(("binance", "spot"), ("bybit", "spot"), "BTCUSDT", 10, 10, 0, 0.5) is None
    assert any(r["event"] == "REJECT" and "risk limit" in r["reason"] for r in journal(tmp_path))


def test_unbalanced_fill_halts_and_blocks_further_orders(tmp_path):
    ex = make_exec(tmp_path, dry_run=False)
    install(ex, ("binance", "spot"), FakeMarket([(100.0, 1.0)], [(99.0, 1.0)]), fill_qty=0.2)
    install(ex, ("bybit", "spot"), FakeMarket([(103.0, 1.0)], [(102.0, 1.0)]), fill_qty=0.0)
    ex.cross(("binance", "spot"), ("bybit", "spot"), "BTCUSDT", 10, 10, 0, 0.2)
    assert (tmp_path / "KILL").exists()
    assert "unbalanced" in (tmp_path / "KILL").read_text()
    assert ex.cross(("binance", "spot"), ("bybit", "spot"), "BTCUSDT", 10, 10, 0, 0.2) is None
    assert journal(tmp_path)[-1]["event"] == "SKIP"


def test_no_opportunity_sends_nothing(tmp_path):
    ex = make_exec(tmp_path)
    install(ex, ("binance", "spot"), FakeMarket([(100.0, 1.0)], [(99.9, 1.0)]))
    install(ex, ("bybit", "spot"), FakeMarket([(100.1, 1.0)], [(100.05, 1.0)]))
    assert ex.cross(("binance", "spot"), ("bybit", "spot"), "BTCUSDT", 10, 10, 0, 0.2) is None
    assert ex.orders_sent == 0


def test_basis_dry_run(tmp_path):
    ex = make_exec(tmp_path)
    install(ex, ("binance", "spot"), FakeMarket([(100.0, 1.0)], [(99.9, 1.0)]))
    install(ex, ("binance", "perp"), FakeMarket([(100.3, 1.0)], [(100.2, 1.0)], funding=0.0005))
    # funding 5 bp x 3 x 7 = 105 bps; fees 2*(10+5) = 30 bps -> net 75 bps
    fills = ex.basis(("binance", "spot"), ("binance", "perp"), "BTCUSDT", 0.1, 10, 5, 7, 50)
    assert [f.side for f in fills] == ["BUY", "SELL"]
    ev = [r for r in journal(tmp_path) if r["event"] == "EVAL"][0]
    assert abs(ev["net_bps"] - 75.0) < 1e-6


def test_triangle_dry_run_chains_amounts(tmp_path):
    ex = make_exec(tmp_path)

    class M(FakeMarket):
        books = {"BTCUSDT": ([(100.0, 10.0)], [(99.0, 10.0)]),
                 "ETHBTC": ([(0.05, 1000.0)], [(0.049, 1000.0)]),
                 "ETHUSDT": ([(6.0, 1000.0)], [(5.5, 1000.0)])}

        def book(self, symbol, depth=20):
            a, b = self.books[symbol]
            return Book("x", "spot", symbol, a, b, None, 0)

        def rules(self, symbol):  # ETHBTC notional is in BTC, so a 5-unit minimum would block it
            return RULES if symbol != "ETHBTC" else Rules(Decimal("0.000001"), Decimal("0.0001"),
                                                          Decimal("0.0001"), self.ethbtc_min)
        ethbtc_min = Decimal("0.0001")

    m = M([], [])
    install(ex, ("binance", "spot"), m)
    legs = [("BTCUSDT", "BUY"), ("ETHBTC", "BUY"), ("ETHUSDT", "SELL")]
    # 20 USDT -> 0.2 BTC -> 4 ETH -> 22 USDT, about +1000 bps before fees
    fills = ex.triangle(("binance", "spot"), legs, 20.0, 0.0, 5.0)
    assert [f.symbol for f in fills] == ["BTCUSDT", "ETHBTC", "ETHUSDT"]
    assert fills[0].qty_req == Decimal("0.2") and fills[2].qty_req == Decimal("4")
    assert not (tmp_path / "KILL").exists()

    # a leg rejected mid-cycle leaves inventory in the wrong coin: must halt, not continue
    m.ethbtc_min = Decimal("5")
    ex._clients[("binance", "spot")]._rules.clear()  # rules are cached per run
    fills = ex.triangle(("binance", "spot"), legs, 20.0, 0.0, 5.0)
    assert [f.symbol for f in fills] == ["BTCUSDT"]
    assert "triangle stopped after 1 leg" in (tmp_path / "KILL").read_text()
