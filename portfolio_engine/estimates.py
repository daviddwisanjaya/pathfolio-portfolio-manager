"""Capital market assumptions: expected returns, risk model, stock scores, scenarios.

Pipeline (the part a senior PM spends most of their time on):
  1. Weekly total returns since 2007 (includes the 2008 crisis).
  2. Young assets are BACKFILLED from long-history factor proxies (regression + bootstrapped
     residuals), so a fund launched in 2013 still "experiences" 2008 in the risk model.
  3. Covariance = exponentially-weighted Ledoit-Wolf shrinkage, blended with crisis-period
     correlations (diversification disappears in crashes; the model assumes it).
  4. Expected returns = Black-Litterman: equilibrium returns implied by a global reference
     portfolio, updated with (a) live bond yields, (b) valuation views, (c) stock-selection
     alphas from quality / momentum / value / risk scores. Never raw historical means.
  5. Factor betas for hypothetical stress tests; 1-year return scenarios for CVaR.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.covariance import LedoitWolf

from .config import (ASSUMPTIONS, ESTIMATION_START, FACTOR_PROXIES, PERIODS_PER_YEAR,
                     REFERENCE_PORTFOLIO, TREASURY_TICKERS)
from .data import MarketData, weekly_returns
from .universe import ETFS, SECTORS, STOCK_REGION, STOCK_SECTOR, all_tickers

N = PERIODS_PER_YEAR


@dataclass
class Estimates:
    tickers: list
    meta: pd.DataFrame                 # per-asset descriptive data
    weekly: pd.DataFrame               # backfilled weekly returns (estimation window)
    mu: pd.Series                      # expected annual total return (BL posterior)
    mu_equilibrium: pd.Series
    cov: pd.DataFrame                  # annualised covariance
    rf: float
    yields: dict
    sectors: pd.DataFrame              # look-through sector weights
    holdings: pd.DataFrame             # look-through company weights (ETF top-10 + direct stocks)
    benchmark_sectors: pd.Series       # US market sector mix (from VTI)
    scores: pd.DataFrame               # stock factor scores (z) and composites
    stock_metrics: pd.DataFrame        # raw metrics behind the scores (for explanations)
    betas: pd.DataFrame                # factor betas for hypothetical stress tests
    annual_scenarios: pd.DataFrame     # overlapping 1-year returns, re-centred on forward mu
    backfilled_share: pd.Series
    notes: list = field(default_factory=list)


# ----------------------------------------------------------------------------- helpers
def _z(x: pd.Series, lo=None, hi=None) -> pd.Series:
    x = x.astype(float)
    if lo is not None or hi is not None:
        x = x.clip(lo, hi)
    s = x.std()
    if not np.isfinite(s) or s == 0:
        return pd.Series(0.0, index=x.index)
    z = ((x - x.mean()) / s).clip(-3, 3)
    return ((z - z.mean()) / (z.std() or 1)).fillna(0.0)


def _nearest_psd(m: np.ndarray, floor=1e-10) -> np.ndarray:
    m = (m + m.T) / 2
    vals, vecs = np.linalg.eigh(m)
    return (vecs * np.maximum(vals, floor)) @ vecs.T


def _backfill(rets: pd.DataFrame, factors: list, rng) -> tuple[pd.DataFrame, pd.Series]:
    F = rets[factors].fillna(0.0)
    X = np.column_stack([np.ones(len(F)), F.values])
    out = rets.copy()
    share = pd.Series(0.0, index=rets.columns)
    for t in rets.columns:
        if t in factors:
            continue
        y = rets[t]
        miss = y.isna()
        if not miss.any():
            continue
        ok = ~miss
        Xo, yo = X[ok.values], y[ok].values
        ridge = 1e-4 * np.eye(X.shape[1]); ridge[0, 0] = 0
        beta = np.linalg.solve(Xo.T @ Xo + ridge * len(yo), Xo.T @ yo)
        resid = yo - Xo @ beta
        # intercept dropped: we do not extrapolate an asset's past out-performance backwards
        fill = X[miss.values, 1:] @ beta[1:] + rng.choice(resid, size=miss.sum(), replace=True)
        out.loc[miss, t] = fill
        share[t] = miss.mean()
    return out, share


# ----------------------------------------------------------------------------- main build
def build_estimates(md: MarketData | None = None, extra: list | None = None, verbose=True) -> Estimates:
    A = ASSUMPTIONS
    md = md or MarketData(verbose=verbose)
    rng = np.random.default_rng(A.seed)
    extra = [t.upper() for t in (extra or [])]

    prices = md.prices(extra=extra)
    yields = md.treasury_yields(prices)
    rf = yields["3m"]
    universe = [t for t in dict.fromkeys(all_tickers() + extra) if t in prices.columns]

    stock_list = [t for t in universe if t not in ETFS]
    fundamentals = md.stock_fundamentals(stock_list)
    etf_list = [t for t in universe if t in ETFS or (fundamentals.get(t) or {}).get("quote_type") == "ETF"]
    etf_info = md.etf_info(etf_list)
    stock_list = [t for t in stock_list if t not in etf_list]

    rets_all = weekly_returns(prices[universe])
    rets = rets_all.loc[ESTIMATION_START:]
    # keep assets with at least 2 years of real history
    enough = rets.notna().sum() >= 104
    dropped = list(enough[~enough].index)
    rets = rets.loc[:, enough]
    notes = list(md.notes)
    if dropped:
        notes.append(f"Excluded (under 2 years of history): {', '.join(dropped)}")
    tickers = list(rets.columns)

    weekly, backfilled = _backfill(rets, [f for f in FACTOR_PROXIES if f in tickers], rng)
    weekly = weekly.fillna(0.0)

    # ------------------------------------------------------------------ meta
    meta_rows = {}
    last_px = prices[tickers].ffill().iloc[-1]
    for t in tickers:
        if t in ETFS:
            name, aclass, sleeve, cat, er, role = ETFS[t]
            info = etf_info.get(t, {})
            meta_rows[t] = dict(name=name, kind="etf", asset_class=aclass, sleeve=sleeve, category=cat,
                                expense=info.get("expense_ratio") if info.get("expense_ratio") is not None else er,
                                yld=info.get("yield") or 0.0, sector=None, role=role)
        elif t in etf_list:  # unknown ETF typed by the user
            info = etf_info.get(t, {})
            nm = (info.get("name") or t)
            aclass, sleeve, cat = classify_etf_name(nm)
            meta_rows[t] = dict(name=nm, kind="etf", asset_class=aclass, sleeve=sleeve, category=cat,
                                expense=info.get("expense_ratio") or 0.005, yld=info.get("yield") or 0.0,
                                sector=None, role=f"User-selected fund ({aclass})")
        else:
            f = fundamentals.get(t, {})
            # region drives the international / EM limits; Canada counts as international developed
            region = STOCK_REGION.get(t, "us")
            aclass = {"us": "US Equity", "em": "EM Equity"}.get(region, "Intl Developed Equity")
            meta_rows[t] = dict(name=f.get("name") or t, kind="stock", asset_class=aclass, sleeve="equity",
                                category="stock", expense=0.0, yld=f.get("dividend_yield") or 0.0,
                                sector=f.get("sector") or STOCK_SECTOR.get(t), role="Individual stock")
    meta = pd.DataFrame(meta_rows).T
    meta["price"] = last_px
    meta["backfilled"] = backfilled.reindex(tickers).fillna(0.0)
    meta["expense"] = meta["expense"].astype(float)
    meta["yld"] = meta["yld"].astype(float)

    # ------------------------------------------------------------------ covariance
    X = weekly.values
    T = len(X)
    decay = 0.5 ** (np.arange(T)[::-1] / A.ewma_halflife_weeks)
    wts = decay / decay.sum()
    mean_w = wts @ X
    Xc = (X - mean_w) * np.sqrt(wts * T)[:, None]
    # Shrink CORRELATIONS, not variances: shrinking raw covariance toward a common variance
    # would make T-bills look as risky as stocks.
    sd = Xc.std(axis=0)
    sd[sd == 0] = 1e-6
    lw = LedoitWolf(assume_centered=True).fit(Xc / sd)
    corr_n = lw.covariance_
    d = np.sqrt(np.diag(corr_n))
    corr_n = corr_n / np.outer(d, d)

    mkt = weekly["VTI"] if "VTI" in weekly else weekly.mean(axis=1)
    roll_vol = mkt.rolling(13).std()
    stress_weeks = roll_vol >= roll_vol.quantile(A.stress_quantile)
    corr_s = np.corrcoef(weekly[stress_weeks].values, rowvar=False)
    corr_s = np.nan_to_num(0.5 * corr_s + 0.5 * corr_n)
    corr_b = (1 - A.stress_blend) * corr_n + A.stress_blend * corr_s
    np.fill_diagonal(corr_b, 1.0)
    cov_w = _nearest_psd(np.outer(sd, sd) * corr_b)
    cov = pd.DataFrame(cov_w * N, index=tickers, columns=tickers)

    # ------------------------------------------------------------------ stock scores
    scores, metrics = _stock_scores(prices, rets_all, stock_list, fundamentals, tickers)

    # ------------------------------------------------------------------ Black-Litterman
    w_ref = pd.Series(0.0, index=tickers)
    for t, w in REFERENCE_PORTFOLIO.items():
        if t in w_ref:
            w_ref[t] = w
    w_ref /= w_ref.sum()
    S = cov.values
    var_m = float(w_ref @ S @ w_ref)
    delta = A.market_sharpe / np.sqrt(var_m)
    pi = pd.Series(delta * S @ w_ref.values, index=tickers)   # equilibrium EXCESS returns

    P_rows, Q, conf = [], [], []
    idx = {t: i for i, t in enumerate(tickers)}
    # (a) bond views from live yields
    curve = _curve_fallback(yields)
    for t in tickers:
        if meta.at[t, "sleeve"] in ("defensive", "credit") and meta.at[t, "kind"] == "etf":
            # Treasuries/cash: live market yields (trailing distributions lag rate moves).
            # Credit/aggregate/TIPS/intl: fund yield, falling back to curve + spread.
            if meta.at[t, "asset_class"] in ("US Treasury", "Cash / T-Bills") and t in curve:
                y = curve[t]
            else:
                y = meta.at[t, "yld"] or curve.get(t)
            if not y:
                continue
            exp_total = y - A.credit_loss.get(meta.at[t, "asset_class"], 0.0)
            row = np.zeros(len(tickers)); row[idx[t]] = 1
            P_rows.append(row); Q.append(exp_total - rf); conf.append(A.bond_view_confidence)
    # (b) valuation views
    for long, short, q, c in A.valuation_views:
        if c > 0 and long in idx and short in idx:
            row = np.zeros(len(tickers)); row[idx[long]] = 1; row[idx[short]] = -1
            P_rows.append(row); Q.append(q); conf.append(c)
    # (c) stock-selection alphas (Grinold: IC x residual vol x score)
    if len(scores):
        beta_m = cov["VTI"] / cov.at["VTI", "VTI"] if "VTI" in cov else pd.Series(1.0, index=tickers)
        for t in scores.index:
            if t not in idx:
                continue
            resid_vol = np.sqrt(max(cov.at[t, t] - beta_m[t] ** 2 * cov.at["VTI", "VTI"], 1e-4))
            alpha = A.information_coefficient * resid_vol * scores.at[t, "house"]
            row = np.zeros(len(tickers)); row[idx[t]] = 1
            P_rows.append(row); Q.append(pi[t] + alpha); conf.append(A.stock_view_confidence)

    mu_ex = pi.copy()
    if P_rows:
        P = np.array(P_rows); Qv = np.array(Q); c = np.clip(np.array(conf), 1e-3, 0.999)
        tS = A.tau * S
        PtSP = P @ tS @ P.T
        omega = np.diag(((1 - c) / c) * np.diag(PtSP))
        adj = tS @ P.T @ np.linalg.solve(PtSP + omega, Qv - P @ pi.values)
        mu_ex = pd.Series(pi.values + adj, index=tickers)
    mu = mu_ex + rf
    mu_eq = pi + rf

    # ------------------------------------------------------------------ look-through
    sectors = md.sector_exposures(tickers, etf_info, fundamentals)
    # Sector benchmark = equity part of the reference portfolio (US + intl + EM), look-through.
    eq_ref = {t: w for t, w in REFERENCE_PORTFOLIO.items()
              if t in sectors.index and meta.at[t, "sleeve"] == "equity"}
    if eq_ref:
        bench = sum(sectors.loc[t] * w for t, w in eq_ref.items())
    else:
        bench = pd.Series(1 / len(SECTORS), index=SECTORS)
    bench = bench / bench.sum()
    holdings = _holdings_matrix(tickers, meta, etf_info)

    # ------------------------------------------------------------------ factor betas & scenarios
    fac = [f for f in FACTOR_PROXIES if f in tickers]
    Fm = weekly[fac].values
    B = np.linalg.solve(Fm.T @ Fm + 1e-3 * np.eye(len(fac)) * len(Fm), Fm.T @ weekly.values)
    betas = pd.DataFrame(B.T, index=tickers, columns=fac)

    logr = np.log1p(weekly.clip(lower=-0.95))
    ann = np.expm1(logr.rolling(52).sum()).dropna().iloc[::2]
    ann = ann - ann.mean() + mu  # keep crash shapes, centre on forward-looking expectations

    if backfilled.max() > 0:
        bf = backfilled[backfilled > 0.25].sort_values(ascending=False)
        if len(bf):
            notes.append("Backfilled from factor proxies (history <75% of window): "
                         + ", ".join(f"{t} {v:.0%}" for t, v in bf.head(12).items())
                         + ("..." if len(bf) > 12 else ""))

    return Estimates(tickers=tickers, meta=meta, weekly=weekly, mu=mu, mu_equilibrium=mu_eq, cov=cov, rf=rf,
                     yields=yields, sectors=sectors, holdings=holdings, benchmark_sectors=bench,
                     scores=scores, stock_metrics=metrics, betas=betas, annual_scenarios=ann,
                     backfilled_share=backfilled, notes=notes)


def classify_etf_name(name: str) -> tuple:
    """Best-effort (asset_class, sleeve, category) for a fund outside the curated universe."""
    n = name.lower()
    has = lambda *ks: any(k in n for k in ks)
    if has("gold", "silver", "precious"):
        return "Gold", "real_assets", "core"
    if has("commodit", "oil fund", "natural gas"):
        return "Commodities", "real_assets", "core"
    if has("real estate", "reit"):
        return "Real Estate", "real_assets", "core"
    if has("high yield", "junk", "floating rate", "senior loan"):
        return "High Yield", "credit", "core"
    if has("t-bill", "treasury bill", "0-3 month", "money market", "ultra short", "ultra-short"):
        return "Cash / T-Bills", "defensive", "core"
    if has("tips", "inflation-protected", "inflation protected"):
        return "TIPS", "defensive", "core"
    if has("treasury", "government bond", "govt"):
        return "US Treasury", "defensive", "core"
    if has("bond", "aggregate", "fixed income", "corporate", "credit", "municipal", "muni"):
        return "Aggregate Bond", "defensive", "core"
    if has("emerging"):
        return "EM Equity", "equity", "core"
    if has("international", "developed", "ex-us", "ex us", "europe", "japan", "world ex", "eafe"):
        return "Intl Developed Equity", "equity", "core"
    if has("total stock", "total market", "s&p 500", "500 index", "russell 1000", "russell 3000"):
        return "US Equity", "equity", "core"
    if has("sector", "technology", "semiconductor", "health", "financial", "energy", "biotech",
           "innovation", "clean", "cyber", "robot", "internet"):
        return "US Equity", "equity", "sector"
    return "US Equity", "equity", "style"


def _curve_fallback(y: dict) -> dict:
    s, m, l, ll = y.get("3m", .04), y.get("5y", .04), y.get("10y", .043), y.get("30y", .046)
    return {"BIL": s, "SHY": (s + m) / 2, "IEF": l, "TLT": ll, "BND": m + 0.003, "TIP": l, "VTIP": m,
            "VCIT": m + 0.009, "BNDX": s + 0.003, "HYG": m + 0.03}


def _holdings_matrix(tickers, meta, etf_info) -> pd.DataFrame:
    """Company exposure per asset (ETF top-10 holdings + 100% for direct stocks).
    Top-10 data understates true overlap, so treat look-through numbers as lower bounds."""
    cols = set(t for t in tickers if meta.at[t, "kind"] == "stock")
    for t in tickers:
        cols |= set((etf_info.get(t) or {}).get("top_holdings", {}).keys())
    cols = sorted(c for c in cols if c and c != "nan")
    H = pd.DataFrame(0.0, index=tickers, columns=cols)
    for t in tickers:
        if meta.at[t, "kind"] == "stock":
            H.at[t, t] = 1.0
        for c, p in ((etf_info.get(t) or {}).get("top_holdings", {}) or {}).items():
            if c in H.columns:
                H.at[t, c] += float(p)
    # Yahoo uses BRK.B style symbols inside funds; align with our BRK-B ticker
    if "BRK.B" in H.columns and "BRK-B" in H.columns:
        H["BRK-B"] += H.pop("BRK.B")
    return H


def _stock_scores(prices, rets_all, stocks, fundamentals, tickers):
    stocks = [s for s in stocks if s in tickers]
    if not stocks:
        return pd.DataFrame(), pd.DataFrame()
    wk = prices[stocks].resample("W-FRI").last()
    r = rets_all[stocks].iloc[-52:]
    vol = r.std() * np.sqrt(N)
    mom = (wk.iloc[-5] / wk.iloc[-53] - 1)                       # 12-1 month momentum
    mkt = rets_all["VTI"].iloc[-104:] if "VTI" in rets_all else rets_all[stocks].mean(axis=1).iloc[-104:]
    r2 = rets_all[stocks].iloc[-104:]
    beta = r2.apply(lambda c: c.cov(mkt) / mkt.var())

    f = pd.DataFrame({t: fundamentals.get(t, {}) for t in stocks}).T.reindex(stocks)
    num = lambda c: pd.to_numeric(f.get(c), errors="coerce") if c in f else pd.Series(np.nan, index=stocks)
    pe = num("forward_pe").where(lambda x: x > 0)
    ey = (1 / pe).fillna(num("forward_pe").apply(lambda x: -0.05 if pd.notna(x) and x <= 0 else np.nan))
    metrics = pd.DataFrame({
        "sector": [ (fundamentals.get(t) or {}).get("sector") or STOCK_SECTOR.get(t) for t in stocks],
        "momentum_12_1": mom, "volatility_1y": vol, "beta": beta,
        "roe": num("roe"), "profit_margin": num("profit_margin"), "gross_margin": num("gross_margin"),
        "debt_to_equity": num("debt_to_equity"), "forward_pe": num("forward_pe"), "earnings_yield": ey,
        "revenue_growth": num("revenue_growth"), "earnings_growth": num("earnings_growth"),
        "dividend_yield": num("dividend_yield").fillna(0.0),
    }, index=stocks)

    def sector_neutral(z):
        return z - z.groupby(metrics["sector"]).transform("mean")

    quality = (_z(metrics.roe, -0.5, 1.5).fillna(0) + _z(metrics.profit_margin, -0.5, 0.8).fillna(0)
               + 0.5 * _z(metrics.gross_margin).fillna(0) - _z(metrics.debt_to_equity, 0, 400).fillna(0))
    sc = pd.DataFrame(index=stocks)
    sc["quality"] = _z(sector_neutral(quality))
    sc["momentum"] = _z((mom / vol).replace([np.inf, -np.inf], np.nan).fillna(0))
    sc["value"] = _z(sector_neutral(_z(metrics.earnings_yield, -0.1, 0.15)))
    sc["growth"] = _z(_z(metrics.revenue_growth, -0.3, 1.0) + _z(metrics.earnings_growth, -1, 2))
    sc["income"] = _z(metrics.dividend_yield, 0, 0.08)
    sc["low_risk"] = _z(-(vol.rank(pct=True) + beta.rank(pct=True)))
    sc = sc.fillna(0.0)
    sc["house"] = _z(0.35 * sc.quality + 0.30 * sc.momentum + 0.20 * sc.value + 0.15 * sc.low_risk)
    return sc, metrics


OBJECTIVE_STOCK_WEIGHTS = {
    "preserve": {"low_risk": .5, "quality": .4, "income": .1},
    "income": {"income": .45, "quality": .30, "low_risk": .25},
    "balanced": {"quality": .35, "momentum": .25, "value": .20, "low_risk": .20},
    "growth": {"momentum": .35, "quality": .30, "growth": .25, "value": .10},
    "max_growth": {"momentum": .45, "growth": .30, "quality": .25},
}


def objective_composite(scores: pd.DataFrame, objective: str) -> pd.Series:
    w = OBJECTIVE_STOCK_WEIGHTS[objective]
    return _z(sum(scores[k] * v for k, v in w.items()))
