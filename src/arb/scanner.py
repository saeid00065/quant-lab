"""Read-only opportunity scanner for the three strategies. Places no orders.

Every snapshot evaluated is written as one JSON line, including the ones with
no opportunity, so the record shows how often gaps occur and not only the
best ones. Results are what a taker WOULD have seen on that snapshot; they are
not fills (latency, queue position and the other leg moving are not modelled).
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .venues import Book, Venue

BPS = 1e-4


@dataclass
class CrossConfig:
    venue_a: Tuple[str, str] = ("binance", "spot")
    venue_b: Tuple[str, str] = ("bybit", "spot")
    symbol_a: str = "BTCUSDT"
    symbol_b: str = "BTCUSDT"
    fee_a_bps: float = 10.0       # ASSUMED taker fee, base tier; set yours
    fee_b_bps: float = 10.0
    min_edge_bps: float = 0.0
    max_qty: float = 0.01


@dataclass
class TriangleConfig:
    venue: Tuple[str, str] = ("binance", "spot")
    # cycle as (symbol, side): BUY spends the quote, SELL spends the base
    legs: List[Tuple[str, str]] = field(default_factory=lambda: [
        ("BTCUSDT", "BUY"), ("ETHBTC", "BUY"), ("ETHUSDT", "SELL")])
    fee_bps: float = 10.0
    start: float = 100.0          # in the first leg's quote currency


@dataclass
class BasisConfig:
    spot: Tuple[str, str] = ("binance", "spot")
    perp: Tuple[str, str] = ("binance", "perp")
    symbol: str = "BTCUSDT"
    fee_spot_bps: float = 10.0
    fee_perp_bps: float = 5.0
    hold_days: float = 7.0


def _nan_to_none(x):
    return None if isinstance(x, float) and not math.isfinite(x) else x


class Scanner:
    def __init__(self, core, out: Path, testnet_data: bool = False, depth: int = 20):
        self.core = core
        self.out = Path(out)
        self.out.parent.mkdir(parents=True, exist_ok=True)
        self.testnet_data = testnet_data
        self.depth = depth
        self._venues: Dict[Tuple[str, str], Venue] = {}

    def venue(self, key: Tuple[str, str]) -> Venue:
        if key not in self._venues:
            self._venues[key] = Venue(key[0], key[1], testnet=self.testnet_data)
        return self._venues[key]

    def _write(self, rec: dict) -> dict:
        rec = {k: _nan_to_none(v) for k, v in rec.items()}
        rec.setdefault("core", self.core.name)
        with self.out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        return rec

    def _book(self, key, symbol) -> Book:
        return self.venue(key).book(symbol, self.depth)

    # ---- 1. cross-exchange ---------------------------------------------------
    def scan_cross(self, c: CrossConfig) -> List[dict]:
        a = self._book(c.venue_a, c.symbol_a)
        b = self._book(c.venue_b, c.symbol_b)
        recs = []
        for buy, sell, fb, fs in ((a, b, c.fee_a_bps, c.fee_b_bps), (b, a, c.fee_b_bps, c.fee_a_bps)):
            base = dict(strategy="cross", ts_ms=int(time.time() * 1000),
                        buy_venue=self.venue((buy.venue, buy.kind)).name, sell_venue=self.venue((sell.venue, sell.kind)).name,
                        buy_symbol=buy.symbol, sell_symbol=sell.symbol,
                        buy_recv_ms=buy.recv_ts_ms, sell_recv_ms=sell.recv_ts_ms,
                        book_skew_ms=abs(buy.recv_ts_ms - sell.recv_ts_ms),
                        best_ask=buy.asks[0][0], best_bid=sell.bids[0][0],
                        top_gap_bps=(sell.bids[0][0] / buy.asks[0][0] - 1) / BPS,
                        fee_buy_bps=fb, fee_sell_bps=fs)
            if buy.crossed or sell.crossed:
                recs.append(self._write({**base, "status": "skipped_crossed_book"}))
                continue
            r = self.core.cross(fb * BPS, fs * BPS, c.min_edge_bps * BPS, c.max_qty, buy.asks, sell.bids)
            recs.append(self._write({**base, "status": "opportunity" if r.filled > 0 else "none",
                                     "qty": r.filled, "avg_buy": r.avg_buy, "avg_sell": r.avg_sell,
                                     "fees": r.fees, "net": r.net, "net_bps": r.net_bps}))
        return recs

    # ---- 2. triangular ---------------------------------------------------------
    def scan_triangle(self, t: TriangleConfig) -> dict:
        books = [self._book(t.venue, s) for s, _ in t.legs]
        base = dict(strategy="triangle", ts_ms=int(time.time() * 1000), venue=self.venue(t.venue).name,
                    legs=[f"{s}:{side}" for s, side in t.legs], fee_bps=t.fee_bps, start=t.start,
                    book_skew_ms=max(b.recv_ts_ms for b in books) - min(b.recv_ts_ms for b in books))
        if any(b.crossed for b in books):
            return self._write({**base, "status": "skipped_crossed_book"})
        legs = [(t.fee_bps * BPS, side, bk.asks if side == "BUY" else bk.bids)
                for (sym, side), bk in zip(t.legs, books)]
        final = self.core.triangle(t.start, legs)
        if final is None:
            return self._write({**base, "status": "insufficient_depth"})
        ret_bps = (final / t.start - 1) / BPS
        return self._write({**base, "status": "opportunity" if final > t.start else "none",
                            "final": final, "ret_bps": ret_bps})

    # ---- 3. funding / basis ----------------------------------------------------
    def scan_basis(self, c: BasisConfig) -> dict:
        s = self._book(c.spot, c.symbol)
        perp_v = self.venue(c.perp)
        p = perp_v.book(c.symbol, self.depth)
        f = perp_v.funding(c.symbol)
        r = self.core.basis(s.asks[0][0], p.bids[0][0], c.fee_spot_bps * BPS, c.fee_perp_bps * BPS,
                            f.rate, f.intervals_per_day, c.hold_days)
        return self._write(dict(
            strategy="basis", ts_ms=int(time.time() * 1000), spot_venue=self.venue(c.spot).name,
            perp_venue=perp_v.name, symbol=c.symbol, spot_ask=s.asks[0][0], perp_bid=p.bids[0][0],
            funding_rate=f.rate, intervals_per_day=f.intervals_per_day, interval_source=f.interval_source,
            next_funding_ms=f.next_ts_ms, hold_days=c.hold_days,
            entry_basis_bps=r.entry_basis / BPS, funding_bps=r.funding / BPS, fees_rt_bps=r.fees_rt / BPS,
            net_bps=r.net / BPS, annualized_pct=r.annualized * 100,
            status="opportunity" if r.net > 0 else "none",
            assumption="current funding rate persists; basis unchanged at exit"))

    def run(self, cross: Optional[CrossConfig], tri: Optional[TriangleConfig], bas: Optional[BasisConfig],
            interval_s: float = 2.0, iterations: int = 1) -> int:
        """Poll REST snapshots. Errors are logged as records and the loop continues."""
        n = 0
        for i in range(iterations):
            t0 = time.time()
            for name, fn, cfg in (("cross", self.scan_cross, cross), ("triangle", self.scan_triangle, tri),
                                  ("basis", self.scan_basis, bas)):
                if cfg is None:
                    continue
                try:
                    fn(cfg)
                    n += 1
                except Exception as e:
                    self._write(dict(strategy=name, ts_ms=int(time.time() * 1000), status="error",
                                     error=f"{e.__class__.__name__}: {e}"[:500]))
            if i + 1 < iterations:
                time.sleep(max(0.0, interval_s - (time.time() - t0)))
        return n
