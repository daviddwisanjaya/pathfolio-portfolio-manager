"""Strategy templates: different portfolio-construction philosophies the engine can offer.

Each template is how a different PM school would build the book for the SAME client:
  index_core        passive, cheapest, the benchmark every other option must beat
  optimized         Black-Litterman mean-variance, resampled (return-seeking, ETFs)
  all_weather       risk budgeting across growth / rates / inflation assets
  tail_managed      maximise return with a hard limit on bad-year losses (CVaR)
  hrp               hierarchical risk parity: diversification without forecasts
  low_vol           defensive: lowest volatility for the required equity share
  income            yield-tilted optimisation (dividend ETFs, bonds, dividend stocks)
  core_satellite    index core + optimised sleeve of high-quality individual stocks
  conviction_growth concentrated high-momentum / high-growth / quality stocks + growth ETFs

Which templates are offered depends on the profile (objective, risk score, knowledge,
preferences), so a cautious beginner never sees a 60%-stock portfolio, and an aggressive
expert gets stock-heavy options in addition to the ETF baseline.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import ASSUMPTIONS
from .estimates import Estimates, objective_composite
from .optimizer import OptSpec, PortfolioProblem, hrp_weights, risk_budget_weights
from .profile import InvestorProfile, ProfileParams
from .universe import ETFS, etf_cap


@dataclass
class Candidate:
    template: str
    name: str
    description: str
    weights: pd.Series
    vol_target: float | None = None
    notes: list = field(default_factory=list)


TEMPLATE_INFO = {
    "index_core": ("Simple Index Core", "Low-cost total-market index funds at your risk level. The passive "
                   "benchmark: every other option has to justify its extra complexity against this one."),
    "optimized": ("Optimized Multi-Asset", "Forward-looking return estimates (Black-Litterman) and a risk "
                  "model that includes crisis correlations, optimized across all ETF asset classes and "
                  "resampled for stability."),
    "all_weather": ("All-Weather Risk Budget", "Balances risk (not dollars) across growth, interest-rate and "
                    "inflation assets so no single economic regime dominates the outcome."),
    "tail_managed": ("Tail-Risk Managed", "Maximizes return with a hard cap on the expected loss in a "
                     "1-in-20 bad year (CVaR). For investors who care most about the worst case."),
    "hrp": ("Hierarchical Diversified", "Groups assets by how they actually move together and spreads risk "
            "across the groups. Needs no return forecasts, so it is hard to get badly wrong."),
    "low_vol": ("Defensive Low-Volatility", "The smoothest ride for the equity share you need: min-vol, "
                "staples, healthcare, short bonds."),
    "income": ("Income Focus", "Tilted toward cash yield: dividend-growth equity, bonds, REITs and "
               "(if eligible) high-quality dividend stocks."),
    "core_satellite": ("Core + Quality Stocks", "Index-fund core plus a satellite of individual stocks ranked "
                       "on quality, momentum, value and risk, with sector and position limits."),
    "conviction_growth": ("High-Conviction Growth", "Stock-heavy portfolio of the highest-ranked growth "
                          "leaders (momentum + earnings growth + quality filter) with growth ETFs; "
                          "maximum expected return at the top of your risk band."),
}

# How well each template matches each objective (used in the fit score).
AFFINITY = {
    "index_core":        {"preserve": .6, "income": .4, "balanced": .7, "growth": .5, "max_growth": .3},
    "optimized":         {"preserve": .5, "income": .4, "balanced": .8, "growth": .7, "max_growth": .5},
    "all_weather":       {"preserve": .8, "income": .5, "balanced": .7, "growth": .3, "max_growth": .1},
    "tail_managed":      {"preserve": 1., "income": .6, "balanced": .6, "growth": .3, "max_growth": .1},
    "hrp":               {"preserve": .6, "income": .4, "balanced": .7, "growth": .4, "max_growth": .2},
    "low_vol":           {"preserve": .9, "income": .6, "balanced": .4, "growth": .1, "max_growth": 0.},
    "income":            {"preserve": .5, "income": 1., "balanced": .5, "growth": .2, "max_growth": 0.},
    "core_satellite":    {"preserve": 0., "income": .4, "balanced": .6, "growth": .9, "max_growth": .8},
    "conviction_growth": {"preserve": 0., "income": 0., "balanced": .2, "growth": .8, "max_growth": 1.},
}

EQ_CORE = {"VTI": 0.70, "VEA": 0.22, "VWO": 0.08}


def cvar95(returns: pd.Series) -> float:
    """Expected loss in the worst 5% of scenarios (positive number = loss)."""
    r = np.sort(np.asarray(returns))
    k = max(1, int(np.ceil(0.05 * len(r))))
    return float(-r[:k].mean())


class StrategyBuilder:
    def __init__(self, est: Estimates, profile: InvestorProfile, params: ProfileParams,
                 resamples: int | None = None):
        self.est, self.prof, self.p = est, profile, params
        self.resamples = resamples          # None = full resampling (fewer inside the goal search)
        m = est.meta
        excl_sec = params.excluded_sectors
        self.etfs = [t for t in est.tickers if m.at[t, "kind"] == "etf" and t in ETFS
                     and t not in params.excluded_tickers
                     and not (t in est.sectors.index and any(est.sectors.at[t, s] > 0.9 for s in excl_sec))]
        stocks = [t for t in est.tickers if m.at[t, "kind"] == "stock" and t not in params.excluded_tickers
                  and m.at[t, "sector"] not in excl_sec]
        self.stocks = stocks if params.stock_cap > 0 else []
        self.notes = []

    # ------------------------------------------------------------------ helpers
    def top_stocks(self, objective: str, k: int, per_sector: int) -> list:
        if not self.stocks or self.est.scores.empty:
            return []
        comp = objective_composite(self.est.scores.loc[self.stocks], objective).sort_values(ascending=False)
        picked, count = [], {}
        for t in comp.index:
            sec = self.est.meta.at[t, "sector"]
            if count.get(sec, 0) >= per_sector:
                continue
            picked.append(t)
            count[sec] = count.get(sec, 0) + 1
            if len(picked) >= k:
                break
        return picked

    def alpha_tilt(self, objective: str, stocks: list, ic: float = 0.06) -> pd.Series:
        """Objective-specific expected-return tilt for the selected stocks (Grinold: IC x vol x z)."""
        if not stocks:
            return pd.Series(dtype=float)
        z = objective_composite(self.est.scores.loc[self.stocks], objective).reindex(stocks).fillna(0)
        vol = np.sqrt(np.diag(self.est.cov.loc[stocks, stocks]))
        return pd.Series(ic * vol * z.values, index=stocks)

    def problem(self, allowed) -> PortfolioProblem:
        return PortfolioProblem(self.est, self.p, allowed, resamples=self.resamples)

    def vol_targets(self, n=3):
        lo, hi = self.p.vol_band
        t = self.p.target_vol
        return sorted({round(float(np.clip(v, lo, hi)), 4) for v in np.linspace(t - 0.015, t + 0.015, n)})

    def _equity_share_for_vol(self, eq_mix: pd.Series, def_mix: pd.Series, extra: pd.Series | None = None):
        lo, hi = self.p.equity_range
        best, best_err = lo, 9
        for e in np.linspace(lo, hi, 31):
            w = self._combine(e, eq_mix, def_mix, extra)
            v = float(np.sqrt(w @ self.est.cov.loc[w.index, w.index] @ w))
            if abs(v - self.p.target_vol) < best_err:
                best, best_err = e, abs(v - self.p.target_vol)
        return best

    @staticmethod
    def _combine(e, eq_mix, def_mix, extra=None):
        extra = extra if extra is not None else pd.Series(dtype=float)
        rest = 1 - e - extra.sum()
        w = pd.concat([eq_mix / eq_mix.sum() * e, def_mix / def_mix.sum() * rest, extra])
        return w.groupby(level=0).sum()

    def _feasible(self, w: pd.Series, allowed: list, name: str) -> pd.Series:
        """Project a rule-based portfolio onto the profile's constraints, enforce holdings limits."""
        prob = self.problem(allowed)
        spec = OptSpec(objective="tracking", benchmark=w)
        out = prob.solve_practical(spec, support=list(w.index))
        if out is None:
            out = prob.solve_practical(spec, support=allowed)
        if out is None:
            self.notes.append(f"{name}: no portfolio meets all your limits with this method; option omitted.")
            return None
        return out

    def _avail(self, mix: dict) -> pd.Series:
        s = pd.Series({k: v for k, v in mix.items() if k in self.etfs}, dtype=float)
        return s[s > 0]

    # ------------------------------------------------------------------ templates
    def eligible(self) -> list:
        p, o = self.p, self.prof.objective
        s = p.risk_score
        out = ["index_core", "optimized", "hrp"]
        if o != "max_growth" and 2 <= s <= 8.5:
            out.append("all_weather")
        if o in ("preserve", "income", "balanced") or self.prof.max_acceptable_loss <= 0.2 \
                or self.prof.drawdown_reaction in ("sell_all", "sell_some"):
            out.append("tail_managed")
        if s <= 6 or o in ("preserve", "income"):
            out.append("low_vol")
        if o in ("income", "balanced", "preserve") and s >= 2:
            out.append("income")
        if p.stock_cap >= 0.10 and self.stocks:
            out.append("core_satellite")
        if o in ("growth", "max_growth") and s >= 6.5 and p.stock_cap >= 0.25 and self.stocks:
            out.append("conviction_growth")
        return out

    def build(self, only: set | None = None) -> list[Candidate]:
        cands = []
        for key in self.eligible():
            if only is not None and key not in only:
                continue
            fn = getattr(self, f"_t_{key}")
            try:
                for w, vt in fn():
                    if w is not None and len(w):
                        name, desc = TEMPLATE_INFO[key]
                        cands.append(Candidate(key, name, desc, w, vt))
            except Exception as exc:  # one template failing must not kill the run
                self.notes.append(f"{TEMPLATE_INFO[key][0]} skipped: {exc}")
        return cands

    def _defensive_mix(self):
        # shorten bond duration gradually as risk falls (blend, no cliff)
        t = float(np.clip((4.0 - self.p.risk_score) / 2.0, 0.0, 1.0))
        short = {"BND": .45, "VTIP": .20, "SHY": .20, "BIL": .15}
        normal = {"BND": .65, "VTIP": .20, "BNDX": .15}
        mix = {k: t * short.get(k, 0) + (1 - t) * normal.get(k, 0) for k in set(short) | set(normal)}
        w = self._avail({k: v for k, v in mix.items() if v > 0.03})
        if w.empty:  # investor excluded the core bond funds: use other high-quality bond funds
            w = self._avail({"IEF": 1, "VCIT": 1, "TIP": 1, "SHY": 1, "BIL": 1}).iloc[:3]
        return w / w.sum() if len(w) else w

    def _with_subs(self, prefs) -> pd.Series:
        """Preferred funds with substitutes when the investor excluded one."""
        out = {}
        for t, wt, subs in prefs:
            if t in self.etfs:
                out[t] = out.get(t, 0) + wt
            else:
                av = [s for s in subs if s in self.etfs]
                for s in av:
                    out[s] = out.get(s, 0) + wt / len(av)
        return pd.Series(out, dtype=float)

    def _t_index_core(self):
        p = self.p
        eq = self._with_subs([("VTI", .70, ["VTV", "VUG", "RSP"]), ("VEA", .22, []), ("VWO", .08, ["VEA"])])
        df = self._defensive_mix()
        if eq.empty or df.empty:
            return
        e = self._equity_share_for_vol(eq, df)
        # give each sleeve its share of the holdings budget, largest funds first
        n_e, n_d = len(eq), len(df)
        if n_e + n_d > p.max_holdings:      # share the slots in proportion to each sleeve's weight
            n_e = int(np.clip(round(p.max_holdings * e), 1 if e > 0 else 0, len(eq)))
            n_d = int(np.clip(p.max_holdings - n_e, 1 if e < 1 else 0, len(df)))
            n_e = min(n_e, p.max_holdings - n_d) if e < 1 else n_e
        sleeves = []
        for mix, total, n in ((eq, e, n_e), (df, 1 - e, n_d)):
            if total <= 1e-9:
                continue
            m = mix.sort_values(ascending=False).iloc[:n]
            m = m / m.sum() * total
            while len(m) > 1 and m.min() < p.min_position:      # merge small funds inside the sleeve
                m = m.drop(m.idxmin())
                m = m / m.sum() * total
            for _ in range(3):                                   # move any excess over a fund cap
                caps = pd.Series({t: etf_cap(t, p.aggressiveness) for t in m.index})
                over = (m - caps).clip(lower=0)
                room = (caps - m).clip(lower=0)
                if over.sum() < 1e-9 or room.sum() < 1e-9:
                    break
                m = m - over + room / room.sum() * min(over.sum(), room.sum())
            sleeves.append(m)
        w = pd.concat(sleeves)
        yield (w / w.sum()).sort_values(ascending=False), None

    def _t_optimized(self):
        prob = self.problem(self.etfs)
        for vt in self.vol_targets(3):
            yield prob.solve_practical(OptSpec("max_return", vol_target=vt, resample=True)), vt

    def _t_all_weather(self):
        s = self.p.risk_score
        eq_budget = float(np.clip(0.30 + 0.065 * s, 0.40, 0.90))
        rest = 1 - eq_budget
        budgets = {"VTI": .60 * eq_budget, "VEA": .25 * eq_budget, "VWO": .15 * eq_budget,
                   "IEF": .30 * rest, "BNDX": .15 * rest, "VCIT": .10 * rest,
                   "TIP": .20 * rest, "IAU": .15 * rest, "DBC": .10 * rest}
        b = self._avail(budgets)
        w = risk_budget_weights(self.est.cov, b)
        yield self._feasible(w, self.etfs, "All-Weather"), None

    def _t_tail_managed(self):
        prob = self.problem(self.etfs)
        idx = next(self._t_index_core(), None)
        if idx is not None:
            idx_w = idx[0]
            idx_cvar = cvar95(self.est.annual_scenarios[idx_w.index] @ idx_w)
        else:
            idx_cvar = self.p.max_cvar
        lim = min(0.75 * idx_cvar, 0.8 * self.p.max_cvar)
        self.notes.append(f"Tail-Risk Managed targets a bad-year loss (CVaR95) of {lim:.1%} "
                          f"vs {idx_cvar:.1%} for the index core.")
        yield prob.solve_practical(OptSpec("max_return", vol_target=self.p.vol_band[1], cvar_limit=lim)), None

    def _t_hrp(self):
        eq = self._avail(dict.fromkeys(["VTI", "VEA", "VWO", "USMV", "QUAL", "VTV", "IJR", "SCHD"], 1))
        df = self._avail(dict.fromkeys(["BND", "IEF", "TIP", "VTIP", "VCIT", "BNDX", "SHY"], 1))
        ra = self._avail({"IAU": 1, "VNQ": 1})
        we, wd = hrp_weights(self.est.cov.loc[eq.index, eq.index]), hrp_weights(self.est.cov.loc[df.index, df.index])
        ra_w = hrp_weights(self.est.cov.loc[ra.index, ra.index]) * min(0.08, self.p.max_real_assets) if len(ra) else None
        e = self._equity_share_for_vol(we, wd, ra_w)
        w = self._combine(e, we, wd, ra_w)
        yield self._feasible(w[w > 0], self.etfs, "Hierarchical Diversified"), None

    def _t_low_vol(self):
        prob = self.problem(self.etfs)
        lo, hi = self.p.equity_range
        e_mid = (lo + hi) / 2
        yield prob.solve_practical(OptSpec("min_variance", equity_range=(e_mid, hi), l2=0.05)), None

    def _t_income(self):
        income_stocks = self.top_stocks("income", 20, 4)
        growthy = {"QQQ", "VUG", "MTUM", "IJR", "XLK", "XLY", "XLC"}
        allowed = [t for t in self.etfs if t not in growthy] + income_stocks
        prob = self.problem(allowed)
        yld = self.est.meta.loc[allowed, "yld"].astype(float)
        spec = OptSpec("max_return", vol_target=self.p.target_vol, bonus=0.6 * yld, resample=True)
        yield prob.solve_practical(spec), self.p.target_vol

    def _t_core_satellite(self):
        obj = self.prof.objective if self.prof.objective != "preserve" else "balanced"
        picks = self.top_stocks(obj, ASSUMPTIONS.stock_candidates, ASSUMPTIONS.max_stocks_per_sector_candidates)
        core = [t for t in self.etfs if ETFS[t][3] in ("core",) or t in ("QUAL", "USMV", "VIG", "SCHD")]
        prob = self.problem(core + picks)
        lo, hi = self.p.equity_range
        t = self.p.target_vol
        for vt in sorted({t, min(t + 0.015, self.p.vol_band[1])}):
            # a growth-oriented option: aim at (not below) the investor's target risk, keep at least the
            # lower third of the growth-asset range, and keep the stock satellite a minority sleeve
            spec = OptSpec("max_return", vol_target=vt, stock_min=0.25 * self.p.stock_cap,
                           stock_max=min(self.p.stock_cap, 0.40), resample=True,
                           equity_range=(lo + (hi - lo) / 3, hi), bonus=self.alpha_tilt(obj, picks))
            yield prob.solve_practical(spec), vt

    def _t_conviction_growth(self):
        picks = self.top_stocks("max_growth", 25, 5)
        growth_etfs = [t for t in ["QQQ", "VUG", "MTUM", "XLK", "VTI", "IJR", "VEA", "VWO", "QUAL",
                                   "BIL", "SHY", "IEF", "BND", "IAU"] if t in self.etfs]
        prob = self.problem(growth_etfs + picks)
        eq_hi = self.p.equity_range[1]
        spec = OptSpec("max_return", vol_target=self.p.vol_band[1], stock_min=0.75 * self.p.stock_cap,
                       equity_range=(max(self.p.equity_range[0], eq_hi - 0.10), eq_hi), resample=True, l2=0.005,
                       bonus=self.alpha_tilt("max_growth", picks, ic=0.10))
        yield prob.solve_practical(spec), self.p.vol_band[1]
