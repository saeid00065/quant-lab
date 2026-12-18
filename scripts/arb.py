"""Arbitrage engine command line.

  python scripts/arb.py core                       # which pricing core is in use
  python scripts/arb.py keys                       # check testnet keys (read-only balances)
  python scripts/arb.py scan --iterations 30       # read-only scan of real (mainnet) books
  python scripts/arb.py testnet --strategy cross   # dry run against testnet books (no orders)
  python scripts/arb.py testnet --strategy cross --send   # real TESTNET orders (needs keys)

Outputs go to results/arb/ (git-ignored). Delete results/arb/KILL to resume after a halt.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.arb.core import get_core  # noqa: E402
from src.arb.scanner import BasisConfig, CrossConfig, Scanner, TriangleConfig  # noqa: E402
from src.arb.testnet import KEY_ENV, Executor, RiskLimits, TestnetClient, load_env_file  # noqa: E402

OUT = ROOT / "results" / "arb"


def venue(s: str):
    ex, kind = s.split("-")
    return ex, kind


def check_keys() -> int:
    """For each testnet venue: are keys set, and does a signed read-only call work? Places no orders."""
    import os
    bad = 0
    for (ex, kind), (k, sec) in KEY_ENV.items():
        name = f"{ex}-{kind}-testnet"
        if not (os.environ.get(k) and os.environ.get(sec)):
            print(f"{name:28s} MISSING  set {k} and {sec}")
            continue
        try:
            bal = TestnetClient(ex, kind, dry_run=False).balances()
            print(f"{name:28s} OK       balances {bal or '(none of USDT/BTC/ETH)'}")
        except Exception as e:
            bad += 1
            print(f"{name:28s} FAILED   {str(e)[:160]}")
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--core", default="auto", choices=["auto", "ocaml", "python"])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("core")
    sub.add_parser("keys", help="check testnet API keys with a read-only balance call")

    sc = sub.add_parser("scan", help="read-only opportunity scan")
    sc.add_argument("--strategies", default="cross,triangle,basis")
    sc.add_argument("--iterations", type=int, default=1)
    sc.add_argument("--interval", type=float, default=2.0)
    sc.add_argument("--testnet-data", action="store_true", help="scan testnet books instead of mainnet")
    sc.add_argument("--venue-a", default="binance-spot")
    sc.add_argument("--venue-b", default="bybit-spot")
    sc.add_argument("--symbol", default="BTCUSDT")
    sc.add_argument("--fee-a-bps", type=float, default=10.0)
    sc.add_argument("--fee-b-bps", type=float, default=10.0)
    sc.add_argument("--max-qty", type=float, default=0.01)
    sc.add_argument("--tri-venue", default="binance-spot")
    sc.add_argument("--tri-legs", default="BTCUSDT:BUY,ETHBTC:BUY,ETHUSDT:SELL")
    sc.add_argument("--tri-start", type=float, default=100.0)
    sc.add_argument("--perp", default="binance-perp")
    sc.add_argument("--fee-perp-bps", type=float, default=5.0)
    sc.add_argument("--hold-days", type=float, default=7.0)

    tn = sub.add_parser("testnet", help="evaluate on testnet books and (with --send) place testnet orders")
    tn.add_argument("--strategy", required=True, choices=["cross", "triangle", "basis"])
    tn.add_argument("--send", action="store_true", help="actually send testnet orders (default: dry run)")
    tn.add_argument("--iterations", type=int, default=1)
    tn.add_argument("--interval", type=float, default=5.0)
    tn.add_argument("--symbol", default="BTCUSDT")
    tn.add_argument("--buy", default="binance-spot")
    tn.add_argument("--sell", default="bybit-spot")
    tn.add_argument("--fee-buy-bps", type=float, default=10.0)
    tn.add_argument("--fee-sell-bps", type=float, default=10.0)
    tn.add_argument("--min-edge-bps", type=float, default=5.0)
    tn.add_argument("--qty", type=float, default=0.0005)
    tn.add_argument("--venue", default="binance-spot")
    tn.add_argument("--legs", default="BTCUSDT:BUY,ETHBTC:BUY,ETHUSDT:SELL")
    tn.add_argument("--start", type=float, default=20.0)
    tn.add_argument("--min-ret-bps", type=float, default=5.0)
    tn.add_argument("--spot", default="binance-spot")
    tn.add_argument("--perp", default="binance-perp")
    tn.add_argument("--fee-spot-bps", type=float, default=10.0)
    tn.add_argument("--fee-perp-bps", type=float, default=5.0)
    tn.add_argument("--hold-days", type=float, default=7.0)
    tn.add_argument("--min-net-bps", type=float, default=0.0)
    tn.add_argument("--max-notional", type=float, default=50.0)
    tn.add_argument("--max-orders", type=int, default=20)
    a = ap.parse_args(argv)
    loaded = load_env_file(ROOT / ".env")
    if loaded:
        print(f"loaded from .env: {', '.join(sorted(loaded))}")
    if a.cmd == "keys":
        return check_keys()

    core = get_core(a.core)
    try:
        if a.cmd == "core":
            print(f"pricing core: {core.name}" + (f" ({core.binary})" if core.name == "ocaml" else ""))
            return 0
        if a.cmd == "scan":
            st = set(a.strategies.split(","))
            out = OUT / f"scan_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"
            s = Scanner(core, out, testnet_data=a.testnet_data)
            legs = [tuple(x.split(":")) for x in a.tri_legs.split(",")]
            n = s.run(
                CrossConfig(venue(a.venue_a), venue(a.venue_b), a.symbol, a.symbol, a.fee_a_bps, a.fee_b_bps,
                            0.0, a.max_qty) if "cross" in st else None,
                TriangleConfig(venue(a.tri_venue), legs, a.fee_a_bps, a.tri_start) if "triangle" in st else None,
                BasisConfig(venue(a.venue_a), venue(a.perp), a.symbol, a.fee_a_bps, a.fee_perp_bps, a.hold_days)
                if "basis" in st else None,
                interval_s=a.interval, iterations=a.iterations)
            print(f"core={core.name} successful scans={n} -> {out}")
            return 0
        journal = OUT / f"testnet_{a.strategy}_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"
        ex = Executor(core, journal, RiskLimits(a.max_notional, a.max_orders, OUT / "KILL"), dry_run=not a.send)
        ex.log(event="START", strategy=a.strategy, args=vars(a), core=core.name)
        for i in range(a.iterations):
            if ex.halted():
                print(f"halted: {ex.limits.kill_file.read_text().strip()}")
                break
            try:
                if a.strategy == "cross":
                    ex.cross(venue(a.buy), venue(a.sell), a.symbol, a.fee_buy_bps, a.fee_sell_bps,
                             a.min_edge_bps, a.qty)
                elif a.strategy == "basis":
                    ex.basis(venue(a.spot), venue(a.perp), a.symbol, a.qty, a.fee_spot_bps, a.fee_perp_bps,
                             a.hold_days, a.min_net_bps)
                else:
                    ex.triangle(venue(a.venue), [tuple(x.split(":")) for x in a.legs.split(",")], a.start,
                                a.fee_spot_bps, a.min_ret_bps)
            except Exception as e:
                ex.log(event="ERROR", error=f"{e.__class__.__name__}: {e}"[:500])
                print(f"error: {e}")
            if i + 1 < a.iterations:
                time.sleep(a.interval)
        print(f"core={core.name} dry_run={not a.send} orders_sent={ex.orders_sent} journal={journal}")
        return 0
    finally:
        core.close()


if __name__ == "__main__":
    raise SystemExit(main())
