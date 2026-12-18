# Arbitrage engine (OCaml core + Python)

Status: **engineering prototype, testnet only. No edge has been shown.**
Nothing here is evidence that any of the three strategies makes money (AGENTS.md).

## Layout

| Part | Language | File | Job |
|---|---|---|---|
| Pricing core | OCaml | `engine/ocaml/lib/arbcore.ml` | Depth walk, fees, triangle conversion, carry maths. Pure functions, no I/O |
| Core CLI | OCaml | `engine/ocaml/bin/arbcore_cli.ml` | Line protocol over stdin/stdout, long-lived process |
| Reference core | Python | `src/arb/pricing.py` | Same maths from the same spec; fallback and parity check |
| Core selector | Python | `src/arb/core.py` | Uses OCaml if built, else Python (`--core` to force) |
| Market data | Python | `src/arb/venues.py` | Binance / Bybit, spot + USDT perps, mainnet + testnet, public REST |
| Scanner | Python | `src/arb/scanner.py` | Read-only; writes every evaluation (also the empty ones) to JSONL |
| Executor | Python | `src/arb/testnet.py` | LIMIT IOC orders on testnet hosts only, risk limits, kill switch, journal |
| CLI | Python | `scripts/arb.py` | `core`, `scan`, `testnet` |

Why split this way: the maths is small, must be exact and is where the speed
matters later, so it is in OCaml with no dependencies. Exchange APIs, signing
and logging change often and are easier in Python.

## The three strategies, as implemented

1. **Cross-exchange** (`cross`): buy on venue A's asks, sell on venue B's bids,
   walking both books while each chunk's marginal edge after fees is ≥ `min_edge`.
   *Needs inventory already on both venues* (quote on A, base on B). Transfers,
   withdrawal fees and rebalancing are **not modelled**.
2. **Triangular** (`triangle`): three conversions on one venue, e.g.
   USDT→BTC→ETH→USDT. A book too thin for the whole amount is reported as no
   opportunity, not a partial one.
3. **Funding / basis** (`basis`): long spot + short perpetual. The result is
   split into entry basis, funding, round-trip fees and net. **Assumptions:** the
   current funding rate persists for `hold_days`, and the basis is unchanged at
   exit. Entry basis is *not* counted as profit, because a perpetual never expires.

Fee model: fractions on each fill's notional, in quote currency, taker. The
default 10 bps spot and 5 bps perp fees are **assumptions** (base tiers). Pass
your real tier. Exchanges that charge the fee in the received coin differ
slightly; that is not modelled.

## Run

```bash
cd engine/ocaml && dune build && dune test      # OCaml core + its hand-computed tests
python -m pytest tests -q                       # Python tests incl. OCaml/Python parity
python scripts/arb.py core                      # shows which core is used
python scripts/arb.py scan --iterations 300 --interval 2     # read-only, REAL mainnet books
python scripts/arb.py testnet --strategy basis               # dry run on testnet books
python scripts/arb.py testnet --strategy basis --send        # real TESTNET orders
```

OCaml on Windows: install via https://ocaml.org/install (opam / Diskuv), then
`dune build`. Without it, everything runs on the Python core.

Testnet keys: copy `.env.example` to `.env` (git-ignored) and fill it in, or set the
same names as environment variables (those win over `.env`). Never commit keys or paste them in chat.
`python scripts/arb.py keys` checks each venue with a read-only signed balance call and places no orders.

| Testnet | Covers | Get keys |
|---|---|---|
| Binance Spot | triangular; spot leg of basis and cross | testnet.binance.vision, GitHub login |
| Binance Futures | perp leg of basis | testnet.binancefuture.com |
| Bybit | spot + perp in one account; second venue for cross | testnet.bybit.com |

Outputs: `results/arb/scan_*.jsonl`, `results/arb/testnet_*.jsonl`, and
`results/arb/KILL` when halted (git-ignored). Delete `KILL` by hand after checking positions.

## Safety rules in code

- Order hosts are a fixed testnet allow-list; there is no mainnet order path.
- Dry run unless `--send`. LIMIT IOC only, priced at the deepest level the walk
  used, rounded on the tick toward the safe side, so it is never worse than the price evaluated.
- Per-order notional limit (default 50) and max orders per run.
- Unbalanced hedge (legs filled different sizes) or a triangle stopped mid-cycle
  → writes `KILL` and stops. **No automatic unwind**: a human checks positions.

## What a testnet result does and does not show

Testnet books are thin and their prices do not follow the real market (on
2026-12-18 the Binance futures testnet showed BTC ≈ 44,240). A testnet run
checks **software**: signing, order rules, fills, journal, halts. It says
nothing about profit. To study whether an edge exists, use `scan` on **mainnet**
data, then paper-trade, following the EDGE process (`.claude/agents/edge.md`).

## Verified so far (2026-12-18, this container)

| Check | Command | Result |
|---|---|---|
| OCaml core, 17 hand-computed cases | `dune test` | pass |
| Python + OCaml cores, hand values | `pytest tests/test_arb_pricing.py` | pass (both cores) |
| OCaml vs Python, 400 random books per function | `pytest tests/test_arb_parity.py` | pass |
| Signing (Binance doc example), testnet-only hosts, IOC orders, tick rounding, risk reject, unbalanced-leg halt, triangle mid-cycle halt | `pytest tests/test_arb_testnet.py` | pass |
| Live public data: Binance futures testnet book, funding, rules | manual call | pass |
| Mainnet Binance/Bybit and Bybit testnet | `scan` | **not run**: geo-blocked from the cloud container (HTTP 451/403); logged as errors |
| Signed testnet orders (`--send`) | — | **not run**: no keys |
| Bybit signature against a known vector | — | **not tested**: no official vector used |

## Known limits

- REST polling, not WebSocket: books on two venues are fetched at different
  times. `book_skew_ms` is recorded with every row; real gaps need skew ≪ gap lifetime.
- No latency, queue or market-impact model; a scanned "opportunity" is not a fill.
- No inventory, transfer or rebalancing model for cross-exchange.
- Basis assumes constant funding; no borrow, margin or liquidation model.

## Jane Street open-source: what is useful here

Jane Street publishes OCaml **infrastructure** (github.com/janestreet), not
trading strategies or an arbitrage engine. Candidates, in order of usefulness:

| Library | Use for us | When |
|---|---|---|
| `ppx_expect`, `ppx_inline_test` | Expect tests for the pricing core | Next step; cheap |
| `core_bench` | Measure core latency per request | Before any speed claims |
| `incremental` | Recompute only cycles touched by a changed book when scanning many triangles | When scanning ≫ 10 cycles |
| `async` (+ websocket/ssl libs) | Let OCaml own the WebSocket feeds instead of Python | Only if Python becomes the bottleneck; weak on Windows |
| `core` / `base` | Stdlib replacement used by the above | Comes with them |
| `magic-trace`, `memtrace` | Profiling (Linux) | Optimisation phase |

The core is kept stdlib-only on purpose so it builds on Windows without opam packages.
