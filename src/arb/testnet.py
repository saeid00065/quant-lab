"""Order execution on exchange TESTNETS only. Mainnet trading is not supported.

Safety design:
- Order hosts are a fixed allow-list of testnet URLs; any other host raises.
- dry_run=True by default: orders are built, risk-checked and journaled, not sent.
- Only LIMIT IOC orders at prices taken from the book walk: never market orders,
  so a fill can never be worse than the price the core evaluated.
- Kill switch: if the file named by `kill_file` exists, nothing is sent. The
  executor creates it itself when a hedge ends up unbalanced (one leg filled,
  the other not), because that leaves open exposure a human has to look at.
  No automatic unwind is attempted.
- Every decision, request and response is appended to a JSONL journal.

Keys come from environment variables (never from code or chat):
  BINANCE_TESTNET_KEY / BINANCE_TESTNET_SECRET              (spot testnet)
  BINANCE_FUTURES_TESTNET_KEY / BINANCE_FUTURES_TESTNET_SECRET
  BYBIT_TESTNET_KEY / BYBIT_TESTNET_SECRET                   (spot + linear)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
import time
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlencode

import requests

from .venues import HOSTS, Rules, Venue, floor_to

TESTNET_ORDER_HOSTS = frozenset({
    "https://testnet.binance.vision",
    "https://testnet.binancefuture.com",
    "https://api-testnet.bybit.com",
})
assert TESTNET_ORDER_HOSTS == {h for (ex, k, t), h in HOSTS.items() if t}

KEY_ENV = {
    ("binance", "spot"): ("BINANCE_TESTNET_KEY", "BINANCE_TESTNET_SECRET"),
    ("binance", "perp"): ("BINANCE_FUTURES_TESTNET_KEY", "BINANCE_FUTURES_TESTNET_SECRET"),
    ("bybit", "spot"): ("BYBIT_TESTNET_KEY", "BYBIT_TESTNET_SECRET"),
    ("bybit", "perp"): ("BYBIT_TESTNET_KEY", "BYBIT_TESTNET_SECRET"),
}


def load_env_file(path: Path) -> List[str]:
    """Read KEY=VALUE lines from a local, git-ignored .env file into os.environ.

    Variables already set in the environment win. Returns the names loaded
    (never the values). Lines starting with # and blank lines are ignored.
    """
    loaded: List[str] = []
    path = Path(path)
    if not path.exists():
        return loaded
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v
            loaded.append(k)
    return loaded


def binance_signature(secret: str, query: str) -> str:
    return hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()


def bybit_signature(secret: str, ts_ms: str, api_key: str, recv_window: str, payload: str) -> str:
    return hmac.new(secret.encode(), (ts_ms + api_key + recv_window + payload).encode(), hashlib.sha256).hexdigest()


def round_price(px: float, tick: Decimal, side: str) -> Decimal:
    """Round a limit price onto the tick, never to a more aggressive price than `px`.
    BUY rounds down (pays at most px), SELL rounds up (receives at least px)."""
    d = Decimal(repr(px))
    if tick <= 0:
        return d
    mode = ROUND_FLOOR if side == "BUY" else ROUND_CEILING
    return (d / tick).to_integral_value(rounding=mode) * tick


@dataclass
class Fill:
    venue: str
    symbol: str
    side: str
    qty_req: Decimal
    price: Decimal
    status: str
    executed_qty: float = 0.0
    avg_price: float = 0.0
    order_id: Optional[str] = None
    raw: Optional[dict] = None


class TestnetClient:
    """Signed REST client for one testnet venue."""

    def __init__(self, exchange: str, kind: str, dry_run: bool = True, timeout: float = 10.0):
        self.exchange, self.kind, self.dry_run, self.timeout = exchange, kind, dry_run, timeout
        self.base = HOSTS[(exchange, kind, True)]
        if self.base not in TESTNET_ORDER_HOSTS:
            raise RuntimeError(f"refusing non-testnet order host {self.base}")
        self.market = Venue(exchange, kind, testnet=True)
        k, s = KEY_ENV[(exchange, kind)]
        self.key, self.secret = os.environ.get(k, ""), os.environ.get(s, "")
        if not dry_run and not (self.key and self.secret):
            raise RuntimeError(f"live testnet orders need {k} and {s} in the environment")
        self._rules: Dict[str, Rules] = {}

    @property
    def name(self) -> str:
        return f"{self.exchange}-{self.kind}-testnet"

    def rules(self, symbol: str) -> Rules:
        if symbol not in self._rules:
            self._rules[symbol] = self.market.rules(symbol)
        return self._rules[symbol]

    def build_order(self, symbol: str, side: str, qty: Decimal, price: Decimal) -> Tuple[str, str, dict]:
        """Returns (method, path, params) for a LIMIT IOC order, unsigned."""
        if side not in ("BUY", "SELL"):
            raise ValueError(side)
        if self.exchange == "binance":
            path = "/api/v3/order" if self.kind == "spot" else "/fapi/v1/order"
            p = dict(symbol=symbol, side=side, type="LIMIT", timeInForce="IOC",
                     quantity=format(qty.normalize(), "f"), price=format(price.normalize(), "f"))
            if self.kind == "spot":
                p["newOrderRespType"] = "FULL"
            else:
                p["newOrderRespType"] = "RESULT"
            return "POST", path, p
        return "POST", "/v5/order/create", dict(
            category="spot" if self.kind == "spot" else "linear", symbol=symbol,
            side="Buy" if side == "BUY" else "Sell", orderType="Limit", timeInForce="IOC",
            qty=format(qty.normalize(), "f"), price=format(price.normalize(), "f"))

    def _send(self, method: str, path: str, params: dict) -> dict:
        assert self.base in TESTNET_ORDER_HOSTS
        if self.exchange == "binance":
            p = dict(params, recvWindow=5000, timestamp=int(time.time() * 1000))
            q = urlencode(p)
            q += "&signature=" + binance_signature(self.secret, q)
            if not (self.key and self.secret):
                raise RuntimeError(f"{self.name}: no API key/secret in the environment")
            r = requests.request(method, f"{self.base}{path}?{q}", headers={"X-MBX-APIKEY": self.key},
                                 timeout=self.timeout)
            data = r.json()
            if r.status_code != 200:
                raise RuntimeError(f"{self.name} {path}: HTTP {r.status_code} {data}")
            return data
        if not (self.key and self.secret):
            raise RuntimeError(f"{self.name}: no API key/secret in the environment")
        ts, rw = str(int(time.time() * 1000)), "5000"
        if method == "GET":
            payload = urlencode(params)
            url, body = f"{self.base}{path}?{payload}", None
        else:
            payload = json.dumps(params, separators=(",", ":"))
            url, body = f"{self.base}{path}", payload
        h = {"X-BAPI-API-KEY": self.key, "X-BAPI-TIMESTAMP": ts, "X-BAPI-RECV-WINDOW": rw,
             "X-BAPI-SIGN": bybit_signature(self.secret, ts, self.key, rw, payload),
             "Content-Type": "application/json"}
        r = requests.request(method, url, data=body, headers=h, timeout=self.timeout)
        data = r.json()
        if data.get("retCode") != 0:
            raise RuntimeError(f"{self.name} {path}: {data.get('retCode')} {data.get('retMsg')}")
        return data["result"]

    def balances(self, assets=("USDT", "BTC", "ETH")) -> Dict[str, float]:
        """Read-only signed call: free balance of a few assets. Proves the keys work."""
        if self.exchange == "binance" and self.kind == "spot":
            rows = self._send("GET", "/api/v3/account", {"omitZeroBalances": "true"})["balances"]
            return {r["asset"]: float(r["free"]) for r in rows if r["asset"] in assets}
        if self.exchange == "binance":
            rows = self._send("GET", "/fapi/v2/balance", {})
            return {r["asset"]: float(r["availableBalance"]) for r in rows if r["asset"] in assets}
        res = self._send("GET", "/v5/account/wallet-balance", {"accountType": "UNIFIED"})
        out: Dict[str, float] = {}
        for acct in res.get("list", []):
            for c in acct.get("coin", []):
                if c["coin"] in assets:
                    out[c["coin"]] = float(c.get("walletBalance") or 0)
        return out

    def place_ioc(self, symbol: str, side: str, qty: Decimal, price: Decimal) -> Fill:
        method, path, params = self.build_order(symbol, side, qty, price)
        if self.dry_run:
            return Fill(self.name, symbol, side, qty, price, "dry_run", raw={"request": params})
        res = self._send(method, path, params)
        if self.exchange == "binance":
            exq = float(res.get("executedQty", 0))
            quote = float(res.get("cummulativeQuoteQty") or res.get("cumQuote") or 0)
            avg = quote / exq if exq > 0 else 0.0
            return Fill(self.name, symbol, side, qty, price, res.get("status", "?"), exq, avg,
                        str(res.get("orderId")), res)
        oid = res["orderId"]
        info = {}
        for _ in range(10):  # IOC is final almost immediately; poll briefly for its state
            lst = self._send("GET", "/v5/order/realtime",
                             {"category": params["category"], "symbol": symbol, "orderId": oid})["list"]
            if lst and lst[0].get("orderStatus") not in ("New", "PartiallyFilled", "Created"):
                info = lst[0]
                break
            time.sleep(0.2)
        exq = float(info.get("cumExecQty") or 0)
        avg = float(info.get("avgPrice") or 0)
        return Fill(self.name, symbol, side, qty, price, info.get("orderStatus", "unknown"), exq, avg, oid, info)


@dataclass
class RiskLimits:
    max_notional_per_order: float = 50.0   # quote currency
    max_orders_per_run: int = 20
    kill_file: Path = Path("results/arb/KILL")


class Executor:
    def __init__(self, core, journal: Path, limits: RiskLimits, dry_run: bool = True):
        self.core, self.limits, self.dry_run = core, limits, dry_run
        self.journal = Path(journal)
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        self.orders_sent = 0
        self._clients: Dict[Tuple[str, str], TestnetClient] = {}

    def client(self, key: Tuple[str, str]) -> TestnetClient:
        if key not in self._clients:
            self._clients[key] = TestnetClient(key[0], key[1], dry_run=self.dry_run)
        return self._clients[key]

    def log(self, **rec) -> None:
        rec = {"ts_ms": int(time.time() * 1000), "dry_run": self.dry_run, **rec}
        with self.journal.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, default=str, separators=(",", ":")) + "\n")

    def halted(self) -> bool:
        return self.limits.kill_file.exists()

    def halt(self, reason: str) -> None:
        self.limits.kill_file.parent.mkdir(parents=True, exist_ok=True)
        self.limits.kill_file.write_text(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {reason}\n", encoding="utf-8")
        self.log(event="HALT", reason=reason)

    def _prepare(self, client: TestnetClient, symbol: str, side: str, qty: float, px: float):
        """Quantize and risk-check one order. Returns (qty, price) or a rejection reason string."""
        r = client.rules(symbol)
        q = floor_to(Decimal(repr(qty)), r.step)
        p = round_price(px, r.tick, side)
        if q < r.min_qty or q <= 0:
            return f"qty {q} below min {r.min_qty}"
        notional = float(q * p)
        if r.min_notional and Decimal(repr(notional)) < r.min_notional:
            return f"notional {notional:.4f} below exchange minimum {r.min_notional}"
        if notional > self.limits.max_notional_per_order:
            return f"notional {notional:.2f} above risk limit {self.limits.max_notional_per_order}"
        if self.orders_sent >= self.limits.max_orders_per_run:
            return "max orders per run reached"
        return q, p

    def _gate(self) -> bool:
        if self.halted():
            self.log(event="SKIP", reason=f"kill switch present: {self.limits.kill_file}")
            return False
        return True

    def _pair(self, a: Tuple[TestnetClient, str, str, Decimal, Decimal],
              b: Tuple[TestnetClient, str, str, Decimal, Decimal]) -> List[Fill]:
        """Send two legs at the same time and check they filled the same quantity."""
        out: List[Optional[Fill]] = [None, None]
        err: List[Optional[str]] = [None, None]

        def go(i, leg):
            c, sym, side, q, p = leg
            try:
                out[i] = c.place_ioc(sym, side, q, p)
            except Exception as e:
                err[i] = f"{e.__class__.__name__}: {e}"

        ts = [threading.Thread(target=go, args=(i, leg)) for i, leg in enumerate((a, b))]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.orders_sent += 2
        fills = [f for f in out if f is not None]
        for f in fills:
            self.log(event="FILL", **{k: v for k, v in f.__dict__.items() if k != "raw"}, raw=f.raw)
        for e in err:
            if e:
                self.log(event="ORDER_ERROR", error=e)
        if not self.dry_run:
            qa = out[0].executed_qty if out[0] else 0.0
            qb = out[1].executed_qty if out[1] else 0.0
            step = float(max(a[0].rules(a[1]).step, b[0].rules(b[1]).step))
            if abs(qa - qb) > step / 2:
                self.halt(f"unbalanced legs: {a[0].name} {a[2]} {qa} vs {b[0].name} {b[2]} {qb}")
        return fills

    # ---- 1. cross-exchange on two testnets ---------------------------------
    def cross(self, buy: Tuple[str, str], sell: Tuple[str, str], symbol: str,
              fee_buy_bps: float, fee_sell_bps: float, min_edge_bps: float, max_qty: float) -> Optional[List[Fill]]:
        if not self._gate():
            return None
        cb, cs = self.client(buy), self.client(sell)
        ba, bb = cb.market.book(symbol), cs.market.book(symbol)
        r = self.core.cross(fee_buy_bps * 1e-4, fee_sell_bps * 1e-4, min_edge_bps * 1e-4, max_qty, ba.asks, bb.bids)
        self.log(event="EVAL", strategy="cross", buy=cb.name, sell=cs.name, symbol=symbol, qty=r.filled,
                 net=r.net, net_bps=None if r.filled == 0 else r.net_bps,
                 best_ask=ba.asks[0][0], best_bid=bb.bids[0][0])
        if r.filled <= 0:
            return None
        # limit prices: the last level the walk needed on each side
        ask_lim = _last_level_price(ba.asks, r.filled)
        bid_lim = _last_level_price(bb.bids, r.filled)
        la = self._prepare(cb, symbol, "BUY", r.filled, ask_lim)
        lb = self._prepare(cs, symbol, "SELL", r.filled, bid_lim)
        if isinstance(la, str) or isinstance(lb, str):
            self.log(event="REJECT", strategy="cross", reason=la if isinstance(la, str) else lb)
            return None
        q = min(la[0], lb[0])  # same base qty on both legs
        return self._pair((cb, symbol, "BUY", q, la[1]), (cs, symbol, "SELL", q, lb[1]))

    # ---- 3. basis: long spot + short perp ----------------------------------
    def basis(self, spot: Tuple[str, str], perp: Tuple[str, str], symbol: str, qty: float,
              fee_spot_bps: float, fee_perp_bps: float, hold_days: float, min_net_bps: float) -> Optional[List[Fill]]:
        if not self._gate():
            return None
        cs, cp = self.client(spot), self.client(perp)
        sb, pb = cs.market.book(symbol), cp.market.book(symbol)
        f = cp.market.funding(symbol)
        r = self.core.basis(sb.asks[0][0], pb.bids[0][0], fee_spot_bps * 1e-4, fee_perp_bps * 1e-4,
                            f.rate, f.intervals_per_day, hold_days)
        self.log(event="EVAL", strategy="basis", spot=cs.name, perp=cp.name, symbol=symbol,
                 funding_rate=f.rate, net_bps=r.net * 1e4, entry_basis_bps=r.entry_basis * 1e4)
        if r.net * 1e4 < min_net_bps:
            return None
        ls = self._prepare(cs, symbol, "BUY", qty, _last_level_price(sb.asks, qty))
        lp = self._prepare(cp, symbol, "SELL", qty, _last_level_price(pb.bids, qty))
        if isinstance(ls, str) or isinstance(lp, str):
            self.log(event="REJECT", strategy="basis", reason=ls if isinstance(ls, str) else lp)
            return None
        q = min(ls[0], lp[0])
        return self._pair((cs, symbol, "BUY", q, ls[1]), (cp, symbol, "SELL", q, lp[1]))

    # ---- 2. triangular: three IOC legs in sequence on one venue -------------
    def triangle(self, venue: Tuple[str, str], legs: List[Tuple[str, str]], start: float,
                 fee_bps: float, min_ret_bps: float) -> Optional[List[Fill]]:
        if not self._gate():
            return None
        c = self.client(venue)
        books = [c.market.book(s) for s, _ in legs]
        cl = [(fee_bps * 1e-4, side, b.asks if side == "BUY" else b.bids) for (s, side), b in zip(legs, books)]
        final = self.core.triangle(start, cl)
        ret_bps = None if final is None else (final / start - 1) * 1e4
        self.log(event="EVAL", strategy="triangle", venue=c.name, legs=legs, start=start, ret_bps=ret_bps)
        if ret_bps is None or ret_bps < min_ret_bps:
            return None
        fills: List[Fill] = []
        amount = start  # currency spent by the next leg
        for (sym, side), bk in zip(legs, books):
            if side == "BUY":
                lim = _quote_walk_limit(bk.asks, amount)
                qty = amount / lim
            else:
                lim = _last_level_price(bk.bids, amount)
                qty = amount
            prep = self._prepare(c, sym, side, qty, lim)
            if isinstance(prep, str):
                self.log(event="REJECT", strategy="triangle", leg=sym, reason=prep)
                if fills:
                    self.halt(f"triangle stopped after {len(fills)} leg(s): {prep}")
                return fills or None
            fill = c.place_ioc(sym, side, prep[0], prep[1])
            self.orders_sent += 1
            self.log(event="FILL", **{k: v for k, v in fill.__dict__.items() if k != "raw"}, raw=fill.raw)
            fills.append(fill)
            if self.dry_run:
                amount = float(prep[0]) if side == "BUY" else float(prep[0] * prep[1])
                amount *= 1 - fee_bps * 1e-4
                continue
            if fill.executed_qty <= 0 or fill.executed_qty < float(prep[0]) * 0.999:
                self.halt(f"triangle leg {sym} {side} filled {fill.executed_qty} of {prep[0]}")
                return fills
            amount = (fill.executed_qty if side == "BUY" else fill.executed_qty * fill.avg_price) * (1 - fee_bps * 1e-4)
        return fills


def _last_level_price(levels: List[Tuple[float, float]], qty: float) -> float:
    """Price of the deepest level needed to fill `qty` base (the IOC limit)."""
    left = qty
    for px, q in levels:
        left -= q
        if left <= 1e-15:
            return px
    return levels[-1][0]


def _quote_walk_limit(asks: List[Tuple[float, float]], quote: float) -> float:
    """Deepest ask needed to spend `quote` of the quote currency."""
    left = quote
    for px, q in asks:
        left -= px * q
        if left <= 1e-12:
            return px
    return asks[-1][0]
