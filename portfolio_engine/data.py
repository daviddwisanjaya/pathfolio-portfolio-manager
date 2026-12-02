"""Market data layer: live prices, fundamentals and ETF look-through from Yahoo Finance.

* Prices are total-return (dividend and split adjusted) daily closes since 2007.
* Everything is cached in ./data_cache so repeated runs are fast and the engine still
  works offline (it falls back to the last good cache and says so).
* Any ticker a user types in an override is fetched on demand, so the engine is not
  limited to the curated universe.
"""
from __future__ import annotations

import json
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from .config import CACHE_DIR, HISTORY_START, SNAPSHOT_DIR, TREASURY_TICKERS, USE_SNAPSHOT
from .universe import (BROAD_US_SECTORS_FALLBACK, ETFS, SECTOR_ETF, STOCK_SECTOR, SECTORS,
                       YAHOO_SECTOR_TO_KEY, all_tickers)

warnings.filterwarnings("ignore", category=FutureWarning)

PRICE_TTL_HOURS = 12
INFO_TTL_DAYS = 7


def _yf():
    import yfinance as yf  # imported lazily so the package imports without network libs
    return yf


def _fresh(path, max_age: timedelta) -> bool:
    return path.exists() and datetime.now() - datetime.fromtimestamp(path.stat().st_mtime) < max_age


class MarketData:
    def __init__(self, verbose: bool = True):
        self.snapshot = USE_SNAPSHOT
        if not self.snapshot:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.verbose = verbose
        self.notes: list[str] = []

    def log(self, msg):
        if self.verbose:
            print(f"  [data] {msg}")

    # ------------------------------------------------------------------ prices
    def prices(self, extra: list[str] | None = None) -> pd.DataFrame:
        """Daily adjusted closes for the full universe (+ extra tickers) and Treasury yields."""
        if self.snapshot:
            from .snapshot import load_prices
            return load_prices()
        path = CACHE_DIR / "prices.pkl"
        wanted = sorted(set(all_tickers()) | set(extra or []) | set(TREASURY_TICKERS.values()))
        cached = pd.read_pickle(path) if path.exists() else None

        if cached is not None and _fresh(path, timedelta(hours=PRICE_TTL_HOURS)):
            missing = [t for t in wanted if t not in cached.columns]
            if not missing:
                return cached
            self.log(f"fetching {len(missing)} new ticker(s): {', '.join(missing)}")
            new = self._download(missing)
            if new is not None and not new.empty:
                cached = cached.join(new, how="outer")
                cached.to_pickle(path)
            return cached

        self.log(f"downloading {len(wanted)} price histories from Yahoo Finance ...")
        fresh = self._download(wanted)
        if fresh is None or fresh.empty:
            if cached is None:
                raise RuntimeError("Could not download prices and no cache exists. Check your internet connection.")
            self.notes.append("Live download failed - using cached prices from "
                              f"{datetime.fromtimestamp(path.stat().st_mtime):%Y-%m-%d %H:%M}.")
            return cached
        if cached is not None:  # keep any previously fetched extra tickers
            keep = [c for c in cached.columns if c not in fresh.columns]
            if keep:
                fresh = fresh.join(cached[keep], how="outer")
        fresh.to_pickle(path)
        return fresh

    def _download(self, tickers: list[str]) -> pd.DataFrame | None:
        yf = _yf()
        for attempt in range(3):
            try:
                raw = yf.download(tickers, start=HISTORY_START, auto_adjust=True, progress=False,
                                  threads=True, group_by="column")
                close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]].rename(
                    columns={"Close": tickers[0]})
                close = close.dropna(how="all")
                # drop a trailing row that is only partially filled (market still open / not settled)
                if len(close) > 2 and close.iloc[-1].notna().mean() < 0.8:
                    close = close.iloc[:-1]
                failed = [t for t in tickers if t not in close.columns or close[t].notna().sum() == 0]
                if failed:
                    self.log(f"no data for: {', '.join(failed)}")
                return close.drop(columns=[t for t in failed if t in close.columns])
            except Exception as exc:  # network hiccup / rate limit
                self.log(f"download attempt {attempt + 1} failed: {exc}")
                time.sleep(2 * (attempt + 1))
        return None

    def treasury_yields(self, prices: pd.DataFrame) -> dict:
        out = {}
        for k, t in TREASURY_TICKERS.items():
            if t in prices.columns and prices[t].notna().any():
                out[k] = float(prices[t].dropna().iloc[-1]) / 100.0
        out.setdefault("3m", 0.04)
        return out

    # ------------------------------------------------------------------ fundamentals / info
    def _cached_info(self, name: str, tickers: list[str], fetch_one, ttl_days=INFO_TTL_DAYS) -> dict:
        if self.snapshot:
            store = json.loads((SNAPSHOT_DIR / f"{name}.json").read_text(encoding="utf-8"))
            return {t: store[t] for t in tickers if t in store}
        path = CACHE_DIR / f"{name}.json"
        store = json.loads(path.read_text()) if path.exists() else {}
        cutoff = (datetime.now() - timedelta(days=ttl_days)).isoformat()
        todo = [t for t in tickers if t not in store or store[t].get("_fetched", "") < cutoff]
        if todo:
            self.log(f"fetching {name} for {len(todo)} ticker(s) ...")
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(lambda t: (t, self._safe(fetch_one, t)), todo))
            ok = 0
            for t, res in results:
                if res is not None:
                    res["_fetched"] = datetime.now().isoformat()
                    store[t] = res
                    ok += 1
            if ok < len(todo):
                self.notes.append(f"{len(todo) - ok} {name} lookups failed; engine used fallbacks for them.")
            path.write_text(json.dumps(store, indent=1, default=float))
        return {t: store[t] for t in tickers if t in store}

    @staticmethod
    def _safe(fn, t):
        for attempt in range(2):
            try:
                return fn(t)
            except Exception:
                time.sleep(1 + attempt)
        return None

    def stock_fundamentals(self, tickers: list[str]) -> dict:
        def fetch(t):
            i = _yf().Ticker(t).info
            pct = lambda v: (v / 100.0) if v is not None else None  # Yahoo gives dividendYield in %
            return {
                "name": i.get("shortName") or i.get("longName") or t,
                "quote_type": i.get("quoteType"),
                "sector": YAHOO_SECTOR_TO_KEY.get(i.get("sector"), STOCK_SECTOR.get(t)),
                "market_cap": i.get("marketCap"),
                "roe": i.get("returnOnEquity"),
                "profit_margin": i.get("profitMargins"),
                "gross_margin": i.get("grossMargins"),
                "debt_to_equity": i.get("debtToEquity"),
                "forward_pe": i.get("forwardPE"),
                "trailing_pe": i.get("trailingPE"),
                "revenue_growth": i.get("revenueGrowth"),
                "earnings_growth": i.get("earningsGrowth"),
                "dividend_yield": pct(i.get("dividendYield")),
                "beta": i.get("beta"),
            }
        return self._cached_info("fundamentals", tickers, fetch)

    def etf_info(self, tickers: list[str]) -> dict:
        def fetch(t):
            tk = _yf().Ticker(t)
            i = tk.info
            out = {
                "name": i.get("longName") or t,
                "quote_type": i.get("quoteType"),
                "yield": i.get("yield"),
                "expense_ratio": (i["netExpenseRatio"] / 100.0) if i.get("netExpenseRatio") is not None else None,
                "total_assets": i.get("totalAssets"),
                "sectors": {}, "top_holdings": {},
            }
            try:
                fd = tk.funds_data
                out["sectors"] = {k: float(v) for k, v in (fd.sector_weightings or {}).items() if k in SECTORS}
                th = fd.top_holdings
                if th is not None and not th.empty:
                    out["top_holdings"] = {str(s): float(p) for s, p in th["Holding Percent"].items()}
            except Exception:
                pass
            return out
        return self._cached_info("etf_info", tickers, fetch)

    # ------------------------------------------------------------------ helpers used by estimates
    def sector_exposures(self, tickers: list[str], etf_info: dict, fundamentals: dict) -> pd.DataFrame:
        """Look-through sector weights (rows = assets, cols = sectors). Non-equity assets are 0."""
        rows = {}
        for t in tickers:
            v = dict.fromkeys(SECTORS, 0.0)
            if t in ETFS or t in etf_info:
                if t in ETFS and ETFS[t][2] != "equity":
                    rows[t] = v
                    continue
                live = (etf_info.get(t) or {}).get("sectors") or {}
                if t not in ETFS and sum(live.values()) <= 0.5:   # unknown non-equity fund
                    rows[t] = v
                    continue
                if sum(live.values()) > 0.5:
                    tot = sum(live.values())
                    v.update({k: x / tot for k, x in live.items()})
                elif t in SECTOR_ETF:
                    v[SECTOR_ETF[t]] = 1.0
                else:
                    v.update(BROAD_US_SECTORS_FALLBACK)
            else:
                sec = (fundamentals.get(t) or {}).get("sector") or STOCK_SECTOR.get(t)
                if sec in v:
                    v[sec] = 1.0
            rows[t] = v
        return pd.DataFrame(rows).T[SECTORS].fillna(0.0)

    def classify_unknown(self, ticker: str) -> dict:
        """Metadata for a ticker outside the curated universe (used by overrides)."""
        info = self.stock_fundamentals([ticker]).get(ticker, {})
        if info.get("quote_type") == "ETF":
            e = self.etf_info([ticker]).get(ticker, {})
            info.update({"etf": e})
        return info


def weekly_returns(prices: pd.DataFrame) -> pd.DataFrame:
    """Friday-to-Friday simple returns; NaN where an asset did not yet exist."""
    wk = prices.resample("W-FRI").last()
    rets = wk.pct_change(fill_method=None)
    return rets.replace([np.inf, -np.inf], np.nan).iloc[1:]
