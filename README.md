# Quant Lab

A research workspace for testing trading ideas honestly: real market data with quality checks,
a tested backtest engine, pre-registered research specs, and a static HTML dashboard.

For the full map of folders, module status and the roadmap, see [`PROJECT_MAP.md`](PROJECT_MAP.md).
Backtest rules every agent and contributor must follow are in [`AGENTS.md`](AGENTS.md).

## What is here

- **Data** — Dukascopy bid/ask and HistData 1-minute downloaders with quality checks
  (`src/modules/dukascopy.py`, `src/data_loader.py`, `src/data_quality.py`, `scripts/`).
- **Backtest engine** — `src/backtest.py`: long/flat positions, `open_next` or `close` fills,
  fees and slippage paid at the fill. No shorts, stops, targets or multi-asset yet.
- **Research** — one folder per idea under `research/`, each with a `SPEC.md` written before the data is seen.
- **Dashboard** — static pages in `dist/`, served with the data-download API by `scripts/dashboard_server.py`.
  The Overview, Equity, Trades and Risk pages still show demo numbers.
- **Agents** — edge, SSRN and supervisor agents in `.claude/agents/`.

## Quick start

```bash
pip install -r requirements.txt pytest
python3 -m pytest -q
python3 scripts/dashboard_server.py 8502
```

On Windows, double-click `Run Dashboard.cmd` (dashboard) or `Download Data.cmd` (data).
