"""Pure-Python reference for the OCaml core (engine/ocaml/lib/arbcore.ml).

Same conventions, same arithmetic order, so results agree to float rounding.
It exists so that (a) the engine runs where OCaml is not installed and
(b) tests/test_arb_parity.py can check the two implementations against each
other on random books. Read the OCaml file for the model notes; in short:

- a book side is a list of (price, qty), best first;
- fees are fractions charged in quote currency on each fill's notional;
- these are prices a taker order WOULD see on one snapshot, not fills.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

Level = Tuple[float, float]
Side = Sequence[Level]


class InvalidInput(ValueError):
    pass


def check_side(name: str, levels: Side, ascending: bool) -> None:
    prev = None
    for px, qty in levels:
        if not (math.isfinite(px) and math.isfinite(qty)):
            raise InvalidInput(f"{name}: non-finite level")
        if px <= 0 or qty <= 0:
            raise InvalidInput(f"{name}: price and quantity must be > 0")
        if prev is not None and (px < prev if ascending else px > prev):
            raise InvalidInput(f"{name}: {'asks not ascending' if ascending else 'bids not descending'}")
        prev = px


def check_fee(name: str, fee: float) -> None:
    if not math.isfinite(fee) or fee < 0 or fee >= 1:
        raise InvalidInput(f"{name}: fee must be in [0, 1)")


@dataclass(frozen=True)
class CrossResult:
    filled: float
    buy_notional: float
    sell_notional: float
    fees: float
    net: float

    @property
    def net_bps(self) -> float:
        """Net P&L over buy notional, in bps; NaN when nothing crosses (undefined, not zero)."""
        return self.net / self.buy_notional * 1e4 if self.buy_notional > 0 else float("nan")

    @property
    def avg_buy(self) -> float:
        return self.buy_notional / self.filled if self.filled > 0 else float("nan")

    @property
    def avg_sell(self) -> float:
        return self.sell_notional / self.filled if self.filled > 0 else float("nan")


def cross(fee_buy: float, fee_sell: float, min_edge: float, max_qty: float,
          asks: Side, bids: Side) -> CrossResult:
    check_fee("fee_buy", fee_buy)
    check_fee("fee_sell", fee_sell)
    check_side("asks", asks, True)
    check_side("bids", bids, False)
    if not math.isfinite(min_edge):
        raise InvalidInput("min_edge must be finite")
    if not max_qty > 0:
        raise InvalidInput("max_qty must be > 0")
    i = j = 0
    ra = rb = 0.0
    filled = bn_t = sn_t = fees = net = 0.0
    while i < len(asks) and j < len(bids):
        apx, aq = asks[i]
        bpx, bq = bids[j]
        ra = aq if ra <= 0 else ra
        rb = bq if rb <= 0 else rb
        left = max_qty - filled
        if left <= 0:
            break
        edge = bpx * (1.0 - fee_sell) - apx * (1.0 + fee_buy)
        if edge < min_edge * apx:
            break
        q = min(left, min(ra, rb))
        bn = apx * q
        sn = bpx * q
        f = bn * fee_buy + sn * fee_sell
        filled += q
        bn_t += bn
        sn_t += sn
        fees += f
        net += sn - bn - f
        ra -= q
        rb -= q
        if ra <= 0:
            i += 1
        if rb <= 0:
            j += 1
    return CrossResult(filled, bn_t, sn_t, fees, net)


def _buy_with_quote(amount: float, asks: Side) -> Optional[float]:
    spend, got = amount, 0.0
    for px, qty in asks:
        if spend <= 0:
            return got
        cost = px * qty
        if cost >= spend:
            return got + spend / px
        spend -= cost
        got += qty
    return None if spend > 1e-12 * amount else got


def _sell_base(amount: float, bids: Side) -> Optional[float]:
    left, got = amount, 0.0
    for px, qty in bids:
        if left <= 0:
            return got
        if qty >= left:
            return got + left * px
        left -= qty
        got += qty * px
    return None if left > 1e-12 * amount else got


def convert(fee: float, side: str, amount: float, levels: Side) -> Optional[float]:
    """side 'BUY': spend quote on asks, receive base. 'SELL': spend base on bids, receive quote."""
    check_fee("fee", fee)
    if side == "BUY":
        check_side("asks", levels, True)
        r = _buy_with_quote(amount, levels)
    elif side == "SELL":
        check_side("bids", levels, False)
        r = _sell_base(amount, levels)
    else:
        raise InvalidInput(f"bad side: {side}")
    return None if r is None else r * (1.0 - fee)


def triangle(start: float, legs: Sequence[Tuple[float, str, Side]]) -> Optional[float]:
    """Final amount after three conversions, or None if a book is too thin for the whole amount."""
    if not start > 0:
        raise InvalidInput("start must be > 0")
    if len(legs) != 3:
        raise InvalidInput("triangle needs exactly 3 legs")
    amt: Optional[float] = start
    for fee, side, levels in legs:
        if amt is None:
            return None
        amt = convert(fee, side, amt, levels)
    return amt


@dataclass(frozen=True)
class BasisResult:
    entry_basis: float
    funding: float
    fees_rt: float
    net: float
    annualized: float


def basis(spot_ask: float, perp_bid: float, fee_spot: float, fee_perp: float,
          funding_rate: float, intervals_per_day: float, hold_days: float) -> BasisResult:
    check_fee("fee_spot", fee_spot)
    check_fee("fee_perp", fee_perp)
    if not (spot_ask > 0 and perp_bid > 0):
        raise InvalidInput("prices must be > 0")
    if not math.isfinite(funding_rate):
        raise InvalidInput("funding_rate must be finite")
    if not (intervals_per_day > 0 and hold_days > 0):
        raise InvalidInput("intervals_per_day and hold_days must be > 0")
    funding = funding_rate * intervals_per_day * hold_days
    fees_rt = 2.0 * (fee_spot + fee_perp)
    net = funding - fees_rt
    return BasisResult(perp_bid / spot_ask - 1.0, funding, fees_rt, net, net * 365.0 / hold_days)
