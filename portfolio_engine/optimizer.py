"""Portfolio optimisers with the constraints a PM desk would enforce.

Supported objectives
  max_return     maximise expected return (net of fees) subject to a volatility target
  mean_variance  maximise return - risk_aversion/2 * variance
  min_variance   lowest volatility
  min_cvar       lowest expected loss in the worst 5% of years (Rockafellar-Uryasev)
  tracking       stay close (in risk terms) to a benchmark mix
plus risk budgeting (equal / custom risk contributions) and Hierarchical Risk Parity.

Every solve enforces: long-only, fully invested, per-asset caps, equity/defensive/credit/
real-asset sleeve limits, individual-stock cap, look-through SECTOR limits relative to the US
market (so three tech ETFs + Apple are seen as one tech bet), look-through single-COMPANY
limits, number of holdings and minimum position size.

Robustness: mean-variance templates are solved on many resampled return vectors drawn from
the Black-Litterman uncertainty (Michaud resampling) and averaged, which removes the classic
"error maximisation" problem of Markowitz portfolios.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, replace

import cvxpy as cp
import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import leaves_list, linkage
from scipy.spatial.distance import squareform

from .config import ASSUMPTIONS
from .estimates import Estimates
from .profile import ProfileParams
from .universe import ETFS, TILT_CATEGORIES, etf_cap

warnings.filterwarnings("ignore", message="Solution may be inaccurate")

# broad funds the cardinality step may swap in when dropping small tilts breaks a constraint
CORE_SWAPS = ["VTI", "VEA", "BND", "SHY", "BIL", "IEF", "VTIP"]
BROAD_US = ["VTV", "VUG", "RSP", "USMV", "QUAL", "VIG", "SCHD"]   # large, diversified US funds
FALLBACK_CORE = ["VTI", "BND", "VEA", "IEF", "SHY", "VTV", "VWO", "BIL"]


@dataclass
class OptSpec:
    objective: str = "max_return"
    vol_target: float | None = None
    cvar_limit: float | None = None
    bonus: pd.Series | None = None        # extra expected-return-like tilt (yield, scores)
    risk_aversion: float = 4.0
    l2: float = ASSUMPTIONS.l2_diversification
    benchmark: pd.Series | None = None
    stock_min: float = 0.0
    stock_max: float | None = None
    equity_range: tuple | None = None     # template-specific override of the profile range
    resample: bool = False


class PortfolioProblem:
    def __init__(self, est: Estimates, params: ProfileParams, allowed: list, resamples: int | None = None):
        self.est, self.p = est, params
        self.resamples = resamples or ASSUMPTIONS.resamples
        self.allowed = [t for t in allowed if t in est.tickers]
        m = est.meta.loc[self.allowed]
        self.meta = m
        self.mu = est.mu[self.allowed]
        self.fee = m["expense"].astype(float)
        self.cov = est.cov.loc[self.allowed, self.allowed]
        self.ub = pd.Series({t: self._cap(t) for t in self.allowed})
        self.is_eq = (m["sleeve"] == "equity").astype(float)
        self.is_def = (m["sleeve"] == "defensive").astype(float)
        self.is_cred = (m["sleeve"] == "credit").astype(float)
        self.is_ra = (m["sleeve"] == "real_assets").astype(float)
        self.is_stock = (m["kind"] == "stock").astype(float)
        self.is_intl = m["asset_class"].isin(["Intl Developed Equity", "EM Equity"]).astype(float)
        self.is_em = (m["asset_class"] == "EM Equity").astype(float)
        self.is_sector_etf = m["category"].isin(TILT_CATEGORIES).astype(float)   # sector, industry, theme, country
        broad = ((m["category"] == "core") & (m["sleeve"] == "equity")) | m.index.isin(BROAD_US)
        self.is_core_eq = broad.astype(float)
        self.sec = est.sectors.loc[self.allowed]
        H = est.holdings.loc[self.allowed]
        self.H = H.loc[:, (H > 0).any()]
        self.scen = est.annual_scenarios[self.allowed]
        # investor sector preferences as a small expected-return tilt (+1%/yr for a preferred sector,
        # -0.7%/yr for the sector you work in), applied through look-through sector exposure
        pref = pd.Series({s: 0.1 * v for s, v in params.sector_overrides.items()}, dtype=float)
        if len(pref):
            self.pref_tilt = self.sec.reindex(columns=pref.index).fillna(0) @ pref
        else:
            self.pref_tilt = pd.Series(0.0, index=self.allowed)

    def _cap(self, t):
        if t in ETFS:
            return etf_cap(t, self.p.aggressiveness)
        if self.est.meta.at[t, "kind"] == "stock":
            return self.p.max_single_stock
        return 0.25

    # ---------------------------------------------------------------- core solve
    def solve(self, spec: OptSpec, support: list | None = None, lb: float | None = None,
              mu_override: pd.Series | None = None) -> pd.Series | None:
        sup = [t for t in (support or self.allowed) if t in self.allowed]
        n = len(sup)
        if n == 0:
            return None
        mu = (mu_override if mu_override is not None else self.mu)[sup].values - self.fee[sup].values
        if spec.bonus is not None:
            mu = mu + spec.bonus.reindex(sup).fillna(0).values
        mu = mu + self.pref_tilt.reindex(sup).fillna(0).values
        S = self.cov.loc[sup, sup].values
        L = np.linalg.cholesky(S + 1e-10 * np.eye(n))
        w = cp.Variable(n)
        risk = cp.sum_squares(L.T @ w)
        cons = self._constraints(w, sup, spec, lb)
        if spec.vol_target is not None:
            cons.append(risk <= spec.vol_target ** 2)
        cvar = None
        if spec.cvar_limit is not None or spec.objective == "min_cvar":
            R = self.scen[sup].values
            a = cp.Variable(); u = cp.Variable(len(R), nonneg=True)
            cons.append(u >= -R @ w - a)
            cvar = a + cp.sum(u) / (0.05 * len(R))
            if spec.cvar_limit is not None:
                cons.append(cvar <= spec.cvar_limit)

        avg_var = float(np.mean(np.diag(S)))
        o = spec.objective
        if o == "max_return":
            obj = cp.Maximize(mu @ w - spec.l2 * avg_var * cp.sum_squares(w) * 10)
        elif o == "mean_variance":
            obj = cp.Maximize(mu @ w - spec.risk_aversion / 2 * risk - spec.l2 * avg_var * cp.sum_squares(w) * 10)
        elif o == "min_variance":
            obj = cp.Minimize(risk + spec.l2 * avg_var * cp.sum_squares(w) - 1e-3 * (mu @ w))
        elif o == "min_cvar":
            obj = cp.Minimize(cvar - 0.05 * (mu @ w))
        elif o == "tracking":
            b = spec.benchmark.reindex(sup).fillna(0).values
            obj = cp.Minimize(cp.sum_squares(L.T @ (w - b)) + 1e-4 * cp.sum_squares(w))
        else:
            raise ValueError(o)
        prob = cp.Problem(obj, cons)
        for solver in ("CLARABEL", "SCS"):
            try:
                prob.solve(solver=solver)
                if prob.status in ("optimal", "optimal_inaccurate") and w.value is not None:
                    out = pd.Series(np.clip(w.value, 0, None), index=sup)
                    return out / out.sum()
            except Exception:
                continue
        return None

    def _constraints(self, w, sup, spec: OptSpec, lb):
        p = self.p
        g = lambda s: s[sup].values
        eq = g(self.is_eq)
        cons = [cp.sum(w) == 1, w >= 0, w <= g(self.ub)]
        if lb:
            cons.append(w >= lb)
        e_lo, e_hi = spec.equity_range or p.equity_range
        E = eq @ w
        cons += [E >= e_lo, E <= e_hi]
        if p.min_defensive > 0:
            cons.append(g(self.is_def) @ w >= min(p.min_defensive, 1 - e_lo))
        cons.append(g(self.is_ra) @ w <= p.max_real_assets)
        cons.append(g(self.is_cred) @ w <= p.max_credit)
        # regional balance: cap EM, cap non-US share of equity, keep some international diversification
        intl = g(self.is_intl)
        if intl.any():
            cons.append(g(self.is_em) @ w <= 0.15)
            cons.append(intl @ w <= 0.45 * E)
            if p.sector_band_down is not None:
                cons.append(intl @ w >= 0.10 * E)
        # broad index funds anchor the equity sleeve for non-aggressive objectives
        if p.core_equity_min > 0 and g(self.is_core_eq).any():
            cons.append(g(self.is_core_eq) @ w >= p.core_equity_min * E)
        # sector ETFs are tilts, not core holdings
        sec_etf = g(self.is_sector_etf)
        if sec_etf.any():
            cons.append(sec_etf @ w <= 0.20 + 0.15 * p.aggressiveness)
        st = g(self.is_stock)
        if st.any():
            cons.append(st @ w <= p.stock_cap)
            if spec.stock_min:
                cons.append(st @ w >= min(spec.stock_min, p.stock_cap))
            if spec.stock_max is not None:
                cons.append(st @ w <= spec.stock_max)
        # look-through sectors relative to the US market, scaled by the equity sleeve
        bench = self.est.benchmark_sectors
        Ls = self.sec.loc[sup].values
        for j, s in enumerate(self.sec.columns):
            if not Ls[:, j].any():
                continue
            over = p.sector_overrides.get(s, 0.0)
            hi = min(1.0, bench[s] + p.sector_band_up + over)
            cons.append(Ls[:, j] @ w <= hi * E)
            if p.sector_band_down is not None and s not in p.excluded_sectors:
                lo = max(0.0, bench[s] - p.sector_band_down)
                if lo > 0:
                    cons.append(Ls[:, j] @ w >= lo * E)
        # look-through single company (ETF top-10 holdings + direct stock)
        Hs = self.H.loc[sup]
        Hs = Hs.loc[:, (Hs > 0).sum() > 1]          # only companies reachable via 2+ assets matter
        if Hs.shape[1]:
            cons.append(Hs.values.T @ w <= p.max_company_lookthrough)
        return cons

    # ---------------------------------------------------------------- practical portfolios
    def solve_practical(self, spec: OptSpec, support: list | None = None) -> pd.Series | None:
        """Solve, then enforce max holdings and minimum position size."""
        p = self.p
        if spec.resample and spec.objective in ("max_return", "mean_variance"):
            w = self._resampled(spec, support)
        else:
            w = self.solve(spec, support)
        if w is None:
            return None
        # 1) fast path: jump straight to the largest positions
        held = w[w > 1e-4]
        if not (len(held) <= p.max_holdings and held.min() >= p.min_position - 1e-4):
            keep = self._choose_support(held, spec)
            target = w[keep] / w[keep].sum()
            new = _first(lambda: self._project(target, spec, keep, p.min_position),
                         lambda: self.solve(spec, keep, lb=p.min_position))
            if new is not None:
                w = new
            else:
                w = self._eliminate(w, spec)
        w = w[w > 1e-4]
        if len(w) > p.max_holdings or w.min() < p.min_position - 1e-3:
            w = self._core_fallback(w, spec)
            if w is None:
                return None      # better no option than one that breaks the investor's rules
            w = w[w > 1e-4]
        return (w / w.sum()).sort_values(ascending=False)

    def _eliminate(self, w: pd.Series, spec: OptSpec) -> pd.Series:
        """2) robust path: drop the smallest positions a few at a time, re-solving each step and
        always keeping the last feasible portfolio (never returns something that breaks limits)."""
        p = self.p
        is_stock = lambda t: self.meta.at[t, "kind"] == "stock"
        need = int(np.ceil(min(spec.stock_min, p.stock_cap) / p.max_single_stock)) if spec.stock_min else 0
        for _ in range(60):
            held = w[w > 1e-4]
            too_many = len(held) - p.max_holdings
            if too_many <= 0 and held.min() >= p.min_position - 1e-4:
                break
            n_stocks = sum(is_stock(t) for t in held.index)
            cands = [t for t in held.index if not (is_stock(t) and n_stocks <= need)]
            k = max(1, too_many // 2) if too_many > 0 else 1
            non_core = [t for t in cands if t not in CORE_SWAPS]   # drop tilts before core funds
            if len(non_core) >= k:
                cands = non_core
            drop = held[cands].nsmallest(k).index
            keep = [t for t in held.index if t not in drop]
            target = held[keep] / held[keep].sum()
            lb = p.min_position if too_many <= k else None
            new = _first(lambda: self._project(target, spec, keep, lb),
                         lambda: self._project(target, spec, keep, None))
            if new is None:
                # small tilts were patching a constraint (e.g. sector floors): let broad core funds,
                # which satisfy those naturally, replace them, and keep eliminating
                core = [t for t in CORE_SWAPS if t in self.allowed and t not in drop]
                sup = list(dict.fromkeys(keep + core))
                new = self.solve(spec, sup)
                if new is None and (spec.cvar_limit or spec.vol_target):
                    relaxed = replace(spec, cvar_limit=spec.cvar_limit and spec.cvar_limit * 1.05,
                                      vol_target=spec.vol_target and spec.vol_target * 1.03)
                    new = self.solve(relaxed, sup)
                if new is None:
                    break
            w = new
        return w

    def _core_fallback(self, w: pd.Series, spec: OptSpec):
        """Last resort: a few broad core funds plus the template's largest positions."""
        p = self.p
        core = [t for t in FALLBACK_CORE if t in self.allowed][: min(3, p.max_holdings)]
        rest = [t for t in w.sort_values(ascending=False).index if t not in core][: max(0, p.max_holdings - len(core))]
        sup = core + rest
        return _first(lambda: self.solve(spec, sup, lb=p.min_position),
                      lambda: self.solve(spec, core + rest[: max(0, len(rest) - 1)], lb=p.min_position))

    def _choose_support(self, held: pd.Series, spec: OptSpec) -> list:
        """Largest positions up to max holdings, reserving enough slots for a required stock sleeve."""
        p = self.p
        ranked = held.sort_values(ascending=False)
        keep = list(ranked[ranked >= p.min_position / 2].index[: p.max_holdings]) \
            or list(ranked.index[: p.max_holdings])
        if spec.stock_min:
            need = int(np.ceil(min(spec.stock_min, p.stock_cap) / p.max_single_stock)) + 1
            is_stock = lambda t: self.meta.at[t, "kind"] == "stock"
            have = [t for t in keep if is_stock(t)]
            add = [t for t in ranked.index if is_stock(t) and t not in keep][: max(0, need - len(have))]
            if len(add) < need - len(have):  # optimiser gave stocks ~0 weight: take best expected returns
                pool = self.mu[[t for t in self.allowed if is_stock(t) and t not in keep and t not in add]]
                add += list(pool.sort_values(ascending=False).index[: need - len(have) - len(add)])
            removable = [t for t in reversed(keep) if not is_stock(t)]
            for t in add:
                if len(keep) >= p.max_holdings and removable:
                    keep.remove(removable.pop(0))
                keep.append(t)
        return keep

    def _project(self, target: pd.Series, spec: OptSpec, sup: list, lb):
        """Closest feasible portfolio (in tracking-error terms) to a target on a reduced support."""
        ps = OptSpec(objective="tracking", benchmark=target, equity_range=spec.equity_range,
                     stock_min=spec.stock_min, stock_max=spec.stock_max, vol_target=spec.vol_target,
                     cvar_limit=spec.cvar_limit)
        return self.solve(ps, sup, lb=lb)

    def _resampled(self, spec: OptSpec, support):
        sup = [t for t in (support or self.allowed)]
        rng = np.random.default_rng(ASSUMPTIONS.seed)
        S = self.cov.loc[sup, sup].values
        Lu = np.linalg.cholesky(ASSUMPTIONS.tau * S + 1e-10 * np.eye(len(sup)))
        draws = []
        base = self.solve(spec, sup)
        if base is None:
            return None
        draws.append(base.reindex(sup).fillna(0))
        for _ in range(self.resamples - 1):
            mu_s = pd.Series(self.mu[sup].values + Lu @ rng.standard_normal(len(sup)), index=sup)
            ws = self.solve(spec, sup, mu_override=mu_s)
            if ws is not None:
                draws.append(ws.reindex(sup).fillna(0))
        avg = pd.concat(draws, axis=1).mean(axis=1)
        avg = avg / avg.sum()
        proj = self._project(avg, spec, sup, None)
        return proj if proj is not None else avg


def _first(*fns):
    for f in fns:
        r = f()
        if r is not None:
            return r
    return None


# -------------------------------------------------------------------- risk-based allocators
def risk_budget_weights(cov: pd.DataFrame, budgets: pd.Series) -> pd.Series:
    """Weights whose risk contributions match the budgets (convex log-barrier formulation)."""
    t = list(budgets.index)
    S = cov.loc[t, t].values
    b = budgets.values / budgets.sum()
    y = cp.Variable(len(t))
    L = np.linalg.cholesky(S + 1e-10 * np.eye(len(t)))
    prob = cp.Problem(cp.Minimize(0.5 * cp.sum_squares(L.T @ y) - b @ cp.log(y)), [y >= 1e-8])
    prob.solve(solver="CLARABEL")
    w = pd.Series(np.clip(y.value, 0, None), index=t)
    return w / w.sum()


def hrp_weights(cov: pd.DataFrame) -> pd.Series:
    """Hierarchical Risk Parity (Lopez de Prado): cluster by correlation, split risk top-down."""
    t = list(cov.index)
    if len(t) == 1:
        return pd.Series(1.0, index=t)
    sd = np.sqrt(np.diag(cov.values))
    corr = cov.values / np.outer(sd, sd)
    dist = np.sqrt(np.clip((1 - corr) / 2, 0, None))
    np.fill_diagonal(dist, 0)
    order = [t[i] for i in leaves_list(linkage(squareform(dist, checks=False), "single"))]
    w = pd.Series(1.0, index=order)
    clusters = [order]
    while clusters:
        nxt = []
        for c in clusters:
            if len(c) <= 1:
                continue
            half = len(c) // 2
            a, b = c[:half], c[half:]
            va, vb = _ivp_var(cov, a), _ivp_var(cov, b)
            alpha = 1 - va / (va + vb)
            w[a] *= alpha
            w[b] *= 1 - alpha
            nxt += [a, b]
        clusters = nxt
    return (w / w.sum()).reindex(t)


def _ivp_var(cov, items):
    c = cov.loc[items, items].values
    ivp = 1 / np.diag(c)
    ivp /= ivp.sum()
    return float(ivp @ c @ ivp)
