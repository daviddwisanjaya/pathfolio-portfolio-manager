"""Portfolio analytics: everything an investor (or an investment committee) needs to know.

  * forward-looking: expected return (arithmetic & compound), volatility, Sharpe, fees, yield
  * risk decomposition: risk contribution by holding / asset class, effective number of bets,
    diversification ratio (risk share, not capital share: a 60/40 is ~90% equity risk)
  * look-through: sector exposure vs the market, single-company exposure across ETFs + stocks
  * history: backtest of today's weights since 2007, drawdowns, recovery time
  * stress tests: six real crises + four hypothetical macro scenarios (factor betas)
  * explanations: rule-based "why is this here" for every holding (no LLM)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import HISTORICAL_SCENARIOS, HYPOTHETICAL_SCENARIOS, PERIODS_PER_YEAR
from .estimates import Estimates
from .universe import SECTOR_LABELS

N = PERIODS_PER_YEAR


def cvar95(r) -> float:
    r = np.sort(np.asarray(r))
    k = max(1, int(np.ceil(0.05 * len(r))))
    return float(-r[:k].mean())


def core_metrics(w: pd.Series, est: Estimates) -> dict:
    t = list(w.index)
    S = est.cov.loc[t, t].values
    wv = w.values
    var = float(wv @ S @ wv)
    vol = np.sqrt(var)
    fee = float(wv @ est.meta.loc[t, "expense"].astype(float).values)
    exp_ret = float(wv @ est.mu[t].values) - fee
    scen = est.annual_scenarios[t].values @ wv
    m = est.meta.loc[t]
    return {
        "expected_return": exp_ret,
        "expected_return_compound": exp_ret - var / 2,
        "volatility": vol,
        "sharpe": (exp_ret - est.rf) / vol if vol > 0 else 0.0,
        "cvar95_1y": cvar95(scen),
        "var95_1y": float(-np.quantile(scen, 0.05)),
        "fee": fee,
        "yield": float(wv @ m["yld"].astype(float).values),
        "equity_share": float(w[m["sleeve"] == "equity"].sum()),
        "defensive_share": float(w[m["sleeve"] == "defensive"].sum()),
        "stock_share": float(w[m["kind"] == "stock"].sum()),
        "n_holdings": int((w > 1e-4).sum()),
    }


def analyze(w: pd.Series, est: Estimates, amount: float, fractional: bool = True) -> dict:
    w = w[w > 1e-6]
    w = w / w.sum()
    t = list(w.index)
    S = est.cov.loc[t, t]
    m = est.meta.loc[t]
    out = core_metrics(w, est)
    vol = out["volatility"]

    # ---- risk decomposition
    mrc = S.values @ w.values
    rc = pd.Series(w.values * mrc / (vol ** 2), index=t)
    vols = pd.Series(np.sqrt(np.diag(S.values)), index=t)
    out["effective_holdings"] = float(1 / (w ** 2).sum())
    out["effective_bets"] = float(1 / (rc.clip(lower=0) ** 2).sum())
    out["diversification_ratio"] = float((w * vols).sum() / vol)
    stock_cls = m["asset_class"].map({"US Equity": "US Stocks", "EM Equity": "EM Stocks"}).fillna("Intl Stocks")
    by_class = pd.DataFrame({"weight": w, "risk": rc, "cls": m["asset_class"].where(m["kind"] == "etf", stock_cls)})
    out["asset_classes"] = by_class.groupby("cls")[["weight", "risk"]].sum().sort_values("weight", ascending=False)

    # ---- look-through sectors (share of total portfolio) vs benchmark scaled to equity share
    sec = (est.sectors.loc[t].T @ w)
    eq = out["equity_share"] or 1.0
    out["sectors"] = pd.DataFrame({
        "portfolio": sec, "of_equity": sec / eq, "market": est.benchmark_sectors,
    }).rename(index=SECTOR_LABELS).sort_values("portfolio", ascending=False)
    comp = (est.holdings.loc[t].T @ w).sort_values(ascending=False)
    out["top_companies"] = comp[comp > 0.005].head(10)

    # ---- holdings table
    price = m["price"].astype(float)
    dollars = w * amount
    shares = dollars / price if fractional else np.floor(dollars / price)
    mu = est.mu[t] - m["expense"].astype(float)
    hold = pd.DataFrame({
        "name": m["name"], "type": m["kind"], "asset_class": m["asset_class"],
        "weight": w, "amount": shares * price if not fractional else dollars, "price": price, "shares": shares,
        "exp_return": mu, "volatility": vols, "risk_share": rc, "expense": m["expense"].astype(float),
        "yield": m["yld"].astype(float), "why": [explain(x, est) for x in t],
    })
    out["holdings"] = hold.sort_values("weight", ascending=False)
    out["cash_left"] = float(amount - hold["amount"].sum())

    # ---- backtest of today's weights (weekly rebalanced)
    rp = est.weekly[t] @ w
    out["backtest"] = backtest(rp)
    out["backfilled_weight"] = float((w * m["backfilled"].astype(float)).sum())

    # ---- stress tests
    hist = {}
    for name, (a, b) in HISTORICAL_SCENARIOS.items():
        seg = rp.loc[a:b]
        if len(seg) > 1:
            hist[name] = float(np.prod(1 + seg) - 1)
    out["stress_historical"] = hist
    B = est.betas.loc[t]
    hyp = {}
    for name, shock in HYPOTHETICAL_SCENARIOS.items():
        sv = pd.Series(shock).reindex(B.columns).fillna(0)
        hyp[name] = float(w @ (B @ sv))
    out["stress_hypothetical"] = hyp
    out["weights"] = w.sort_values(ascending=False)
    return out


def backtest(rp: pd.Series) -> dict:
    idx = (1 + rp).cumprod()
    years = len(rp) / N
    peak = idx.cummax()
    dd = idx / peak - 1
    trough = dd.idxmin()
    peak_date = idx.loc[:trough].idxmax()
    rec = idx.loc[trough:]
    recovered = rec[rec >= idx.loc[peak_date]]
    rec_weeks = (len(idx.loc[trough:recovered.index[0]]) if len(recovered) else None)
    roll = (1 + rp).rolling(52).apply(np.prod, raw=True) - 1
    return {
        "start": str(rp.index[0].date()), "end": str(rp.index[-1].date()),
        "cagr": float(idx.iloc[-1] ** (1 / years) - 1), "volatility": float(rp.std() * np.sqrt(N)),
        "max_drawdown": float(dd.min()), "drawdown_peak": str(peak_date.date()), "drawdown_trough": str(trough.date()),
        "recovery_months": None if rec_weeks is None else round(rec_weeks * 12 / 52, 1),
        "worst_12m": float(roll.min()), "best_12m": float(roll.max()),
        "pct_positive_12m": float((roll.dropna() > 0).mean()),
    }


def explain(t: str, est: Estimates) -> str:
    m = est.meta.loc[t]
    if m["kind"] != "stock":
        return str(m["role"])
    if t not in est.scores.index:
        return "User-selected stock"
    sc = est.scores.loc[t]
    mt = est.stock_metrics.loc[t]
    pct = est.scores.rank(pct=True).loc[t]
    bits = []
    if pct["momentum"] >= 0.75 and pd.notna(mt["momentum_12_1"]):
        bits.append(f"strong momentum ({mt['momentum_12_1']:+.0%} over 12m, top {max(1, round((1 - pct['momentum']) * 100))}%)")
    if pct["quality"] >= 0.75 and pd.notna(mt["roe"]):
        bits.append(f"high quality (ROE {mt['roe']:.0%}, margin {mt['profit_margin']:.0%})")
    if pct["growth"] >= 0.75 and pd.notna(mt["revenue_growth"]):
        bits.append(f"fast growth (revenue {mt['revenue_growth']:+.0%})")
    if pct["value"] >= 0.75 and pd.notna(mt["forward_pe"]):
        bits.append(f"cheap vs sector (fwd P/E {mt['forward_pe']:.0f})")
    if pct["income"] >= 0.75:
        bits.append(f"dividend yield {mt['dividend_yield']:.1%}")
    if pct["low_risk"] >= 0.75:
        bits.append("lower volatility than peers")
    sector = SECTOR_LABELS.get(m["sector"], m["sector"])
    if not bits:
        bits.append("diversifier: adds return with low correlation to the rest")
    return f"{sector}: " + "; ".join(bits[:3])
