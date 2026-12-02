"""Frozen market data for deployments that cannot download or write files (e.g. Vercel).

    .venv/Scripts/python -m portfolio_engine.snapshot      (run locally, then commit snapshot/ and push)

Refreshes the local Yahoo cache if it is stale and writes snapshot/. Plain arrays and JSON only (no
pickles), so it loads with any pandas version.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from .config import SNAPSHOT_DIR, TREASURY_TICKERS
from .universe import ETFS, all_tickers


def load_prices() -> pd.DataFrame:
    with np.load(SNAPSHOT_DIR / "prices.npz", allow_pickle=False) as z:
        return pd.DataFrame(z["values"], index=pd.DatetimeIndex(z["dates"], name="Date"),
                            columns=[str(c) for c in z["columns"]])


def write_snapshot():
    from .data import MarketData
    md = MarketData()
    if md.snapshot:
        raise SystemExit("Unset PORTFOLIO_SNAPSHOT first: a snapshot cannot be made from a snapshot.")
    universe = all_tickers()
    prices = md.prices()
    if any("cached prices" in n for n in md.notes):
        raise SystemExit("Live download failed; snapshot not updated.")
    missing = [t for t in universe if t not in prices.columns]
    if missing:
        print("  no prices for:", ", ".join(missing))
    keep = [t for t in prices.columns if t in set(universe) | set(TREASURY_TICKERS.values())]
    prices = prices[keep]
    stocks = md.stock_fundamentals([t for t in universe if t not in ETFS])
    etfs = md.etf_info([t for t in universe if t in ETFS])

    SNAPSHOT_DIR.mkdir(exist_ok=True)
    np.savez_compressed(SNAPSHOT_DIR / "prices.npz", values=prices.to_numpy(float),
                        dates=prices.index.tz_localize(None).to_numpy("datetime64[ns]"),
                        columns=np.array(keep, dtype="U12"))
    for name, data in (("fundamentals", stocks), ("etf_info", etfs)):
        (SNAPSHOT_DIR / f"{name}.json").write_text(json.dumps(data, indent=1, default=float), encoding="utf-8")
    size = sum(f.stat().st_size for f in SNAPSHOT_DIR.iterdir()) / 1e6
    print(f"  snapshot: {len(keep)} tickers through {prices.index[-1].date()}, {size:.1f} MB")


if __name__ == "__main__":
    write_snapshot()
