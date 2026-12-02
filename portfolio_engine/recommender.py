"""Orchestration: profile -> candidate portfolios -> analysis -> a menu of distinct options.

Engine.recommend(profile)
  1. compile the profile into constraints (risk score, sleeves, stock cap, sector bands ...)
  2. build candidates from every template the profile is eligible for
  3. quick-screen each (risk band, bad-year loss vs tolerance), score fit to the investor:
       utility = E[r] - risk_aversion/2 * vol^2 + objective affinity + goal probability
                 - penalties for breaking the risk band / loss tolerance / complexity
  4. pick 4-6 options that are good AND different from each other (overlap penalty),
     always including the passive index benchmark
  5. full analysis + 10,000-path Monte Carlo for each option; mark the best fit

Engine.analyze_custom(profile, weights)
  Re-runs the complete analysis for any user-edited portfolio (any US ticker, fetched on
  demand), checks it against the profile, and compares it with the option it came from.
"""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd

from .analytics import analyze, core_metrics
from .config import ASSUMPTIONS
from .estimates import Estimates, build_estimates
from .profile import InvestorProfile, ProfileParams, compile_profile
from .simulation import required_contribution, simulate
from .strategies import AFFINITY, Candidate, StrategyBuilder
from .universe import ETFS, SECTOR_LABELS, etf_cap

MAX_OPTIONS = 3        # recommended + 2 alternatives (the index benchmark is always one of the 3)


class Engine:
    def __init__(self, verbose: bool = True, extra: list | None = None):
        self.verbose = verbose
        self.extras = [t.upper() for t in (extra or [])]
        self.est: Estimates = build_estimates(extra=self.extras, verbose=verbose)

    def log(self, msg):
        if self.verbose:
            print(f"  [engine] {msg}")

    # ================================================================== recommendation
    def recommend(self, prof: InvestorProfile, paths: int | None = None, screen_paths: int = 2000,
                  plan: bool = True) -> dict:
        params = compile_profile(prof)
        self.log(f"risk score {params.risk_score:.2f}/10 (capacity {params.capacity:.2f}, tolerance {params.tolerance:.2f})")
        sb = StrategyBuilder(self.est, prof, params)
        cands = sb.build()
        self.log(f"{len(cands)} candidate portfolios from {len(set(c.template for c in cands))} strategies")

        scored = []
        for c in cands:
            m = core_metrics(c.weights, self.est)
            mc = simulate(c.weights, self.est, prof.initial_investment, prof.monthly_contribution,
                          prof.horizon_years, prof.goal_real(), paths=screen_paths, seed=11)
            u, flags = self._utility(c, m, mc, prof, params)
            scored.append({"cand": c, "m": m, "u": u, "flags": flags})

        if not scored:
            raise ValueError("No portfolio satisfies all of this profile's limits (check exclusions and holdings limit).")
        chosen = self._select(scored, params)
        # the recommended option must respect the investor's limits; alternatives may exceed them
        # (shown with a warning) so the trade-off is visible
        lo, hi = params.vol_band
        for s in chosen:
            s["ok"] = s["m"]["volatility"] <= hi + 0.005 and s["m"]["cvar95_1y"] <= params.max_cvar + 0.005
        chosen = sorted(chosen, key=lambda s: (not s["ok"], -s["u"]))
        best_u = chosen[0]["u"]
        if not chosen[0]["ok"]:
            params.warnings.append("No option fully meets your loss limit and risk band; the closest one is "
                                   "recommended. Consider a cash/T-bill savings account for this money.")
        options = []
        for i, s in enumerate(chosen, 1):
            c = s["cand"]
            options.append(self._build_option(i, c, prof, params, paths, s["u"], best_u))
            options[-1]["within_limits"] = s["ok"]
            if not s["ok"]:
                options[-1]["match_score"] = min(options[-1]["match_score"], 99)
        options[0]["recommended"] = True
        idx = next((o for o in options if o["template"] == "index_core"), None)
        for o in options:
            o["why_for_you"] = self._why(o, prof, params, idx)

        result = {
            "generated": datetime.now().isoformat(timespec="seconds"),
            "profile": prof.to_dict(),
            "risk": {
                "capacity": round(params.capacity, 2), "tolerance": round(params.tolerance, 2),
                "risk_score": round(params.risk_score, 2),
                "target_volatility": params.target_vol, "volatility_band": params.vol_band,
                "equity_range": params.equity_range, "max_individual_stocks": params.stock_cap,
                "max_holdings": params.max_holdings, "max_bad_year_loss": params.max_cvar,
            },
            "warnings": params.warnings,
            "market": {"risk_free": self.est.rf, "treasury_yields": self.est.yields,
                       "data_through": str(self.est.weekly.index[-1].date())},
            "options": options,
            "notes": self.est.notes + sb.notes,
            "disclaimer": DISCLAIMER,
            "goal_plan": None,
        }
        if plan and prof.goal_amount:
            from .planning import assess_goal   # local import: planning builds on this module
            self.log("goal check: testing saving, time, lump sum, goal and risk adjustments ...")
            result["goal_plan"] = assess_goal(self, prof, result)
        return result

    def _utility(self, c: Candidate, m: dict, mc: dict, prof, params: ProfileParams):
        lo, hi = params.vol_band
        u = m["expected_return"] - params.risk_aversion / 2 * m["volatility"] ** 2
        u += 0.02 * AFFINITY[c.template][prof.objective]
        if prof.goal_amount:
            u += 0.02 * (mc["prob_goal"] or 0)
        flags = []
        if m["volatility"] > hi:
            u -= 2 * (m["volatility"] - hi); flags.append("above risk band")
        if m["volatility"] < lo:
            u -= 0.5 * (lo - m["volatility"]); flags.append("below risk band")
        if m["cvar95_1y"] > params.max_cvar:
            u -= 1.0 * (m["cvar95_1y"] - params.max_cvar); flags.append("bad-year loss above tolerance")
        if prof.knowledge == "beginner":
            u -= 0.001 * max(0, m["n_holdings"] - 6)
        return u, flags

    def _select(self, scored, params):
        ok = [s for s in scored if s["m"]["volatility"] <= params.vol_band[1] + 0.015
              and s["m"]["cvar95_1y"] <= params.max_cvar * 1.15]
        pool = ok if len(ok) >= 3 else sorted(scored, key=lambda s: -s["u"])[:max(3, len(ok))]
        pool = sorted(pool, key=lambda s: -s["u"])
        umax, umin = pool[0]["u"], min(s["u"] for s in pool)
        span = max(umax - umin, 1e-6)
        chosen, per_tpl = [pool[0]], {pool[0]["cand"].template: 1}
        while len(chosen) < MAX_OPTIONS:
            best, best_score = None, -9
            for s in pool:
                if any(s is c for c in chosen) or per_tpl.get(s["cand"].template, 0) >= (2 if s["cand"].template == "optimized" else 1):
                    continue
                ov = max(overlap(s["cand"].weights, c["cand"].weights) for c in chosen)
                if ov > 0.75:
                    continue
                sc = (s["u"] - umin) / span - 0.6 * ov
                if sc > best_score:
                    best, best_score = s, sc
            if best is None:
                break
            chosen.append(best)
            per_tpl[best["cand"].template] = per_tpl.get(best["cand"].template, 0) + 1
        if not any(s["cand"].template == "index_core" for s in chosen):
            ic = next((s for s in scored if s["cand"].template == "index_core"), None)
            if ic:
                if len(chosen) >= MAX_OPTIONS:
                    chosen = chosen[:-1]
                chosen.append(ic)
        # name variants of the same template by risk
        by_t = {}
        for s in chosen:
            by_t.setdefault(s["cand"].template, []).append(s)
        for t, lst in by_t.items():
            if len(lst) > 1:
                lst.sort(key=lambda s: s["m"]["volatility"])
                lst[0]["cand"].name += " (lower risk)"
                lst[-1]["cand"].name += " (higher risk)"
        return chosen

    def _build_option(self, i, c: Candidate, prof, params, paths, u, best_u):
        a = analyze(c.weights, self.est, prof.initial_investment, prof.fractional_shares)
        mc = simulate(c.weights, self.est, prof.initial_investment, prof.monthly_contribution,
                      prof.horizon_years, prof.goal_real(), paths=paths)
        return {
            "id": i, "name": c.name, "template": c.template, "description": c.description,
            "recommended": False,
            "match_score": int(np.clip(100 - 1000 * (best_u - u), 0, 100)),
            "analysis": a, "projection": mc,
            "suitability": suitability(a, params, self.est),
        }

    def _why(self, o, prof, p: ProfileParams, idx):
        a, mc = o["analysis"], o["projection"]
        amt = prof.initial_investment
        lines = []
        cls = a["asset_classes"]
        top_risk = cls["risk"].idxmax()
        lines.append(f"{a['equity_share']:.0%} growth assets"
                     + (f" (of which {a['stock_share']:.0%} individual stocks)" if a["stock_share"] > 0 else "")
                     + f" / {a['defensive_share']:.0%} high-quality bonds & cash"
                     + (f" / {1 - a['equity_share'] - a['defensive_share']:.0%} real assets & credit"
                        if 1 - a['equity_share'] - a['defensive_share'] > 0.005 else "")
                     + f": volatility {a['volatility']:.1%} vs your target {p.target_vol:.1%}.")
        lines.append(f"{top_risk} drives {cls.loc[top_risk, 'risk']:.0%} of the portfolio's risk; "
                     f"{a['effective_bets']:.1f} effective independent bets.")
        lines.append(f"In a 1-in-20 bad year expect to lose about {a['cvar95_1y']:.0%} "
                     f"(~${a['cvar95_1y'] * amt:,.0f} on ${amt:,.0f}); you said you can accept {prof.max_acceptable_loss:.0%}.")
        if prof.goal_amount and mc.get("prob_goal") is not None:
            req = mc.get("required_return")
            lines.append(f"{mc['prob_goal']:.0%} chance of reaching {prof.goal_label()} in "
                         f"{prof.horizon_years} years" + (f"; the goal needs ~{req:.1%}/yr." if req is not None else "."))
        if idx and o is not idx:
            d_r = a["expected_return"] - idx["analysis"]["expected_return"]
            d_v = a["volatility"] - idx["analysis"]["volatility"]
            d_c = a["cvar95_1y"] - idx["analysis"]["cvar95_1y"]
            lines.append(f"vs Simple Index Core: {d_r:+.2%} expected return/yr, {d_v:+.1%} volatility, "
                         f"{d_c:+.1%} bad-year loss, fees {a['fee']:.2%} vs {idx['analysis']['fee']:.2%}.")
        if a["backfilled_weight"] > 0.3:
            lines.append("Note: part of this portfolio's history is reconstructed from proxies (young funds/stocks).")
        if o["template"] in ("core_satellite", "conviction_growth"):
            lines.append("Historical backtest uses today's stock picks; picks that look good today look great in "
                         "hindsight, so trust the forward projection more than the backtest.")
        return lines

    # ================================================================== overrides
    def ensure_tickers(self, tickers: list):
        """Make any US ticker usable: download its history and re-estimate if it is new."""
        unknown = [t for t in tickers if t not in self.est.tickers]
        if not unknown:
            return
        self.log(f"adding {', '.join(unknown)} to the universe and re-estimating ...")
        self.extras = sorted(set(self.extras) | set(unknown))
        self.est = build_estimates(extra=self.extras, verbose=self.verbose)
        still = [t for t in tickers if t not in self.est.tickers]
        if still:
            raise ValueError(f"No usable price history (needs 2+ years) for: {', '.join(still)}")

    def analyze_custom(self, prof: InvestorProfile, weights: dict, compare_to: dict | None = None,
                       label: str = "Your portfolio", paths: int | None = None) -> dict:
        w = normalize_weights(weights)
        self.ensure_tickers(list(w.index))
        params = compile_profile(prof)
        a = analyze(w, self.est, prof.initial_investment, prof.fractional_shares)
        mc = simulate(w, self.est, prof.initial_investment, prof.monthly_contribution, prof.horizon_years,
                      prof.goal_real(), paths=paths)
        res = {"name": label, "analysis": a, "projection": mc, "suitability": suitability(a, params, self.est),
               "warnings": params.warnings, "disclaimer": DISCLAIMER}
        fails = [c for c in res["suitability"] if c["level"] == "fail"]
        warns = [c for c in res["suitability"] if c["level"] == "warn"]
        res["verdict"] = ("Within your profile" if not fails and not warns else
                          f"Outside your profile on {len(fails)} hard limit(s)" if fails else
                          f"Acceptable with {len(warns)} caution(s)")
        if compare_to:
            cw = normalize_weights(compare_to)
            ca = analyze(cw, self.est, prof.initial_investment, prof.fractional_shares)
            cm = simulate(cw, self.est, prof.initial_investment, prof.monthly_contribution, prof.horizon_years,
                          prof.goal_real(), paths=paths)
            res["comparison"] = compare(a, mc, ca, cm)
        return res


# ====================================================================== helpers
DISCLAIMER = ("Model output for personal research, not investment advice. Expected returns are estimates "
              "with wide uncertainty; past data and simulations do not guarantee future results.")


def overlap(a: pd.Series, b: pd.Series) -> float:
    idx = a.index.union(b.index)
    return float(np.minimum(a.reindex(idx).fillna(0), b.reindex(idx).fillna(0)).sum())


def normalize_weights(weights) -> pd.Series:
    w = pd.Series(weights, dtype=float)
    w.index = [str(t).upper().strip() for t in w.index]
    w = w.groupby(level=0).sum()
    w = w[w > 0]
    if w.empty:
        raise ValueError("No positive weights given")
    return w / w.sum()


def apply_overrides(base: pd.Series | dict, set_weights: dict | None = None, remove: list | None = None) -> pd.Series:
    """Edit a portfolio: pin some weights, drop some tickers, scale the rest to fill the remainder."""
    w = pd.Series(base, dtype=float)
    for t in remove or []:
        w = w.drop(t.upper(), errors="ignore")
    fixed = {k.upper(): float(v) for k, v in (set_weights or {}).items()}
    if sum(fixed.values()) > 1 + 1e-9:
        raise ValueError("Pinned weights add up to more than 100%")
    rest = w.drop([k for k in fixed if k in w.index])
    rem = 1 - sum(fixed.values())
    if rest.sum() > 0:
        rest = rest / rest.sum() * rem
    elif rem > 1e-9:
        raise ValueError("Nothing left to absorb the remaining weight")
    out = pd.concat([rest, pd.Series(fixed)])
    return out[out > 0].sort_values(ascending=False)


def suitability(a: dict, p: ProfileParams, est: Estimates) -> list:
    """Check a portfolio against the investor's limits. level: ok | warn | fail."""
    chk = []
    add = lambda lvl, name, detail: chk.append({"level": lvl, "check": name, "detail": detail})
    lo, hi = p.vol_band
    v = a["volatility"]
    if v < lo - 0.01:
        add("info", "Volatility", f"{v:.1%}, below your band {lo:.1%}-{hi:.1%}: safer than needed, less growth")
    else:
        add("ok" if v <= hi else ("fail" if v > hi + 0.02 else "warn"), "Volatility",
            f"{v:.1%} vs your band {lo:.1%}-{hi:.1%}")
    c = a["cvar95_1y"]
    add("ok" if c <= p.max_cvar + 0.005 else ("fail" if c > p.max_cvar * 1.2 else "warn"), "Bad-year loss (CVaR95)",
        f"{c:.1%} vs your stated limit {p.max_cvar:.0%}")
    e_lo, e_hi = p.equity_range
    e = a["equity_share"]
    add("ok" if e_lo - 0.02 <= e <= e_hi + 0.02 else "warn", "Growth-asset share", f"{e:.0%} vs range {e_lo:.0%}-{e_hi:.0%}")
    s = a["stock_share"]
    add("ok" if s <= p.stock_cap + 0.02 else ("fail" if s > p.stock_cap + 0.15 else "warn"), "Individual stocks",
        f"{s:.0%} vs your limit {p.stock_cap:.0%}")
    h = a["holdings"]
    big_stock = h[h["type"] == "stock"]["weight"].max() if (h["type"] == "stock").any() else 0
    if big_stock > p.max_single_stock + 0.005:
        add("fail" if big_stock > 2 * p.max_single_stock else "warn", "Single-stock concentration",
            f"{h[h['type'] == 'stock']['weight'].idxmax()} is {big_stock:.0%} (limit {p.max_single_stock:.0%})")
    for t, r in h[h["type"] == "etf"].iterrows():
        if t in ETFS:
            cap = etf_cap(t, p.aggressiveness)
        else:
            cat, sleeve = est.meta.at[t, "category"], est.meta.at[t, "sleeve"]
            cap = {"core": 0.70 if sleeve == "equity" else 0.60, "sector": 0.10}.get(cat, 0.25)
        if r["weight"] > cap + 0.01:
            add("warn", "Fund concentration", f"{t} is {r['weight']:.0%} (guideline {cap:.0%})")
    sec = a["sectors"]
    inv = {v: k for k, v in SECTOR_LABELS.items()}
    for lbl, r in sec.iterrows():
        key = inv.get(lbl, lbl)
        lim = r["market"] + p.sector_band_up + p.sector_overrides.get(key, 0)
        if r["of_equity"] > lim + 0.01:
            add("warn", "Sector concentration", f"{lbl} is {r['of_equity']:.0%} of equity vs market "
                f"{r['market']:.0%} (allowed up to {lim:.0%})")
        if key in p.excluded_sectors and r["portfolio"] > 0.005:
            add("info" if r["portfolio"] <= 0.05 else "warn", "Excluded sector",
                f"{lbl} {r['portfolio']:.1%} remains inside broad index funds (no direct holdings); a fully "
                "fossil-free portfolio needs ESG index funds")
    tc = a["top_companies"]
    if len(tc) and tc.iloc[0] > p.max_company_lookthrough + 0.005:
        add("warn", "Hidden overlap", f"{tc.index[0]} is {tc.iloc[0]:.1%} of the portfolio across holdings "
            f"(limit {p.max_company_lookthrough:.0%})")
    bad = [t for t in h.index if t in p.excluded_tickers]
    if bad:
        add("fail", "Excluded holdings", ", ".join(bad))
    if a["n_holdings"] > p.max_holdings + 2:
        add("warn", "Complexity", f"{a['n_holdings']} holdings vs preferred max {p.max_holdings}")
    if a["fee"] > 0.004:
        add("warn", "Fees", f"{a['fee']:.2%}/yr; over 30 years fees compound into a large drag")
    if a["backfilled_weight"] > 0.3:
        add("info", "Data quality", f"{a['backfilled_weight']:.0%} of history reconstructed from proxies")
    return chk


def compare(a, mc, ca, cm) -> dict:
    rows = {
        "Expected return": (a["expected_return"], ca["expected_return"]),
        "Volatility": (a["volatility"], ca["volatility"]),
        "Sharpe": (a["sharpe"], ca["sharpe"]),
        "Bad-year loss (CVaR95)": (a["cvar95_1y"], ca["cvar95_1y"]),
        "Max drawdown since 2007": (a["backtest"]["max_drawdown"], ca["backtest"]["max_drawdown"]),
        "Fees": (a["fee"], ca["fee"]),
        "Yield": (a["yield"], ca["yield"]),
        "Effective bets": (a["effective_bets"], ca["effective_bets"]),
        "Median end value (today's $)": (mc["median_end_real"], cm["median_end_real"]),
        "Pessimistic end value (10th pct)": (mc["p10_end_real"], cm["p10_end_real"]),
    }
    if mc.get("prob_goal") is not None:
        rows["Chance of reaching goal"] = (mc["prob_goal"], cm["prob_goal"])
    return {k: {"yours": v[0], "original": v[1], "change": v[0] - v[1]} for k, v in rows.items()}
