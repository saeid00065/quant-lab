"""Public market data (no keys) for Binance and Bybit, spot and USDT perpetuals.

Each venue has a mainnet and a testnet base URL. Market data from mainnet is
what the scanner should measure (testnet books are thin and do not track the
real market); orders go only to testnet (see testnet.py).

Nothing is silently repaired: a malformed book raises, a locked/crossed book is
returned with `crossed=True` so the caller can log and skip it.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import List, Optional, Tuple

import requests

Level = Tuple[float, float]

HOSTS = {
    ("binance", "spot", False): "https://api.binance.com",
    ("binance", "spot", True): "https://testnet.binance.vision",
    ("binance", "perp", False): "https://fapi.binance.com",
    ("binance", "perp", True): "https://testnet.binancefuture.com",
    ("bybit", "spot", False): "https://api.bybit.com",
    ("bybit", "spot", True): "https://api-testnet.bybit.com",
    ("bybit", "perp", False): "https://api.bybit.com",
    ("bybit", "perp", True): "https://api-testnet.bybit.com",
}


@dataclass
class Book:
    venue: str
    kind: str
    symbol: str
    asks: List[Level]          # ascending
    bids: List[Level]          # descending
    exch_ts_ms: Optional[int]  # exchange timestamp if the venue gives one
    recv_ts_ms: int            # local clock when the response arrived
    crossed: bool = False

    @property
    def mid(self) -> float:
        return (self.asks[0][0] + self.bids[0][0]) / 2


@dataclass
class Rules:
    tick: Decimal
    step: Decimal
    min_qty: Decimal
    min_notional: Decimal


@dataclass
class Funding:
    rate: float                 # fraction per interval; >0 means longs pay shorts
    intervals_per_day: float
    next_ts_ms: Optional[int]
    interval_source: str        # where intervals_per_day came from


@dataclass
class Venue:
    exchange: str               # "binance" | "bybit"
    kind: str                   # "spot" | "perp"
    testnet: bool = False
    timeout: float = 5.0
    session: requests.Session = field(default_factory=requests.Session, repr=False)

    def __post_init__(self):
        key = (self.exchange, self.kind, self.testnet)
        if key not in HOSTS:
            raise ValueError(f"unknown venue {key}")
        self.base = HOSTS[key]

    @property
    def name(self) -> str:
        return f"{self.exchange}-{self.kind}{'-testnet' if self.testnet else ''}"

    def _get(self, path: str, **params):
        r = self.session.get(self.base + path, params=params, timeout=self.timeout)
        r.raise_for_status()
        data = r.json()
        if self.exchange == "bybit":
            if data.get("retCode") != 0:
                raise RuntimeError(f"{self.name} {path}: {data.get('retCode')} {data.get('retMsg')}")
            return data["result"]
        return data

    # ---- order book -------------------------------------------------------
    def book(self, symbol: str, depth: int = 20) -> Book:
        if self.exchange == "binance":
            path = "/api/v3/depth" if self.kind == "spot" else "/fapi/v1/depth"
            if self.kind == "perp" and depth not in (5, 10, 20, 50, 100, 500, 1000):
                depth = 20
            d = self._get(path, symbol=symbol, limit=depth)
            asks, bids, ts = d["asks"], d["bids"], d.get("E") or d.get("T")
        else:
            cat = "spot" if self.kind == "spot" else "linear"
            d = self._get("/v5/market/orderbook", category=cat, symbol=symbol, limit=depth)
            asks, bids, ts = d["a"], d["b"], d.get("ts")
        recv = int(time.time() * 1000)
        a = [(float(p), float(q)) for p, q in asks]
        b = [(float(p), float(q)) for p, q in bids]
        _validate(self.name, symbol, a, b)
        crossed = bool(a and b and b[0][0] >= a[0][0])
        return Book(self.exchange, self.kind, symbol, a, b, int(ts) if ts else None, recv, crossed)

    # ---- funding (perp only) ---------------------------------------------
    def funding(self, symbol: str) -> Funding:
        if self.kind != "perp":
            raise ValueError("funding is for perpetuals only")
        if self.exchange == "binance":
            d = self._get("/fapi/v1/premiumIndex", symbol=symbol)
            ipd, src = 3.0, "default 8h (not listed in fundingInfo)"
            try:
                for row in self._get("/fapi/v1/fundingInfo"):
                    if row.get("symbol") == symbol and row.get("fundingIntervalHours"):
                        ipd, src = 24.0 / float(row["fundingIntervalHours"]), "fundingInfo"
            except Exception as e:  # recorded, not hidden
                src = f"default 8h (fundingInfo failed: {e.__class__.__name__})"
            return Funding(float(d["lastFundingRate"]), ipd, int(d.get("nextFundingTime") or 0) or None, src)
        t = self._get("/v5/market/tickers", category="linear", symbol=symbol)["list"][0]
        ins = self._get("/v5/market/instruments-info", category="linear", symbol=symbol)["list"][0]
        minutes = float(ins.get("fundingInterval") or 480)
        return Funding(float(t["fundingRate"]), 1440.0 / minutes, int(t.get("nextFundingTime") or 0) or None,
                       "instruments-info fundingInterval")

    # ---- trading rules ----------------------------------------------------
    def rules(self, symbol: str) -> Rules:
        if self.exchange == "binance":
            if self.kind == "spot":
                s = self._get("/api/v3/exchangeInfo", symbol=symbol)["symbols"][0]
            else:
                s = next(x for x in self._get("/fapi/v1/exchangeInfo")["symbols"] if x["symbol"] == symbol)
            f = {x["filterType"]: x for x in s["filters"]}
            mn = f.get("NOTIONAL", {}).get("minNotional") or f.get("MIN_NOTIONAL", {}).get("minNotional") \
                or f.get("MIN_NOTIONAL", {}).get("notional") or "0"
            return Rules(Decimal(f["PRICE_FILTER"]["tickSize"]), Decimal(f["LOT_SIZE"]["stepSize"]),
                         Decimal(f["LOT_SIZE"]["minQty"]), Decimal(mn))
        cat = "spot" if self.kind == "spot" else "linear"
        s = self._get("/v5/market/instruments-info", category=cat, symbol=symbol)["list"][0]
        lot, pf = s["lotSizeFilter"], s["priceFilter"]
        step = lot.get("qtyStep") or lot.get("basePrecision")
        mn = lot.get("minOrderAmt") or lot.get("minNotionalValue") or "0"
        return Rules(Decimal(pf["tickSize"]), Decimal(step), Decimal(lot["minOrderQty"]), Decimal(mn))


def _validate(venue: str, symbol: str, asks: List[Level], bids: List[Level]) -> None:
    for side, lv, asc in (("asks", asks, True), ("bids", bids, False)):
        if not lv:
            raise ValueError(f"{venue} {symbol}: empty {side}")
        for k, (p, q) in enumerate(lv):
            if not (p > 0 and q > 0):
                raise ValueError(f"{venue} {symbol}: bad {side} level {k}: {p}@{q}")
            if k and (p < lv[k - 1][0] if asc else p > lv[k - 1][0]):
                raise ValueError(f"{venue} {symbol}: {side} out of order at level {k}")


def floor_to(x: Decimal, step: Decimal) -> Decimal:
    """Round down to the exchange step (never up: rounding up could exceed balance)."""
    if step <= 0:
        return x
    return (x // step) * step
