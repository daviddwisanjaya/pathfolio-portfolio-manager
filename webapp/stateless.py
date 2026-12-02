"""Plans without server memory (needed for serverless hosting such as Vercel).

The browser keeps a small `token` describing its plan and sends it back with every action. The token
holds answers, the selected option and portfolio WEIGHTS only; every number shown to the user is
recomputed here, and limits always come from compile_profile, so a tampered token cannot raise the
risk capacity. All token and answer fields are validated because they come from the public internet.
"""
from __future__ import annotations

import math
from dataclasses import fields, replace

import pandas as pd

from portfolio_engine.analytics import analyze
from portfolio_engine.planning import CHECK_PATHS, SEARCH_PATHS, SEED, Assessor, PlanSession, chance_words, portfolio_key
from portfolio_engine.profile import KNOWLEDGE, OBJECTIVES, InvestorProfile, compile_profile
from portfolio_engine.recommender import DISCLAIMER, normalize_weights, suitability
from portfolio_engine.simulation import simulate
from portfolio_engine.strategies import AFFINITY
from portfolio_engine.universe import EXCLUSION_TAGS, SECTOR_LABELS, STOCK_SECTOR

TOKEN_VERSION = 1
MAX_RECS = 8          # cached recommendation sets (current risk level + the risk-step cards)
MAX_OPTIONS = 5

# ------------------------------------------------------------------ input validation
RANGES = {
    "age": (18, 100), "horizon_years": (1, 60), "initial_investment": (100, 1_000_000_000),
    "monthly_contribution": (0, 10_000_000), "goal_amount": (1, 100_000_000_000),
    "emergency_fund_months": (0, 60), "share_of_net_worth": (0.05, 1.0), "max_acceptable_loss": (0.05, 0.5),
    "self_rated_risk": (1, 10), "max_holdings": (3, 60), "accept_risk_score": (0.5, 10),
}
INTS = {"age", "horizon_years", "self_rated_risk", "max_holdings"}
NULLABLE = {"goal_amount", "max_holdings", "accept_risk_score", "employment_sector"}
CHOICES = {
    "goal_priority": {"essential", "important", "aspirational"},
    "income_stability": {"stable", "variable", "unstable"},
    "drawdown_reaction": {"sell_all", "sell_some", "hold", "buy_more"},
    "objective": set(OBJECTIVES), "knowledge": set(KNOWLEDGE), "employment_sector": set(SECTOR_LABELS),
}
LISTS = {"exclusions": set(EXCLUSION_TAGS), "exclude_sectors": set(SECTOR_LABELS),
         "preferred_sectors": set(SECTOR_LABELS), "exclude_tickers": set(STOCK_SECTOR)}
BOOLS = {"goal_in_todays_dollars", "has_high_interest_debt", "etf_only", "fractional_shares"}
FIELDS = {f.name for f in fields(InvestorProfile)} - {"name"}


def clean_fields(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("Answers must be an object")
    out = {}
    for k, v in raw.items():
        if k not in FIELDS:
            continue
        if v is None:
            if k not in NULLABLE:
                raise ValueError(f"Missing answer: {k}")
        elif k in RANGES:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ValueError(f"{k} must be a number")
            v = int(round(v)) if k in INTS else float(v)
            lo, hi = RANGES[k]
            if not lo - 1e-9 <= v <= hi + 1e-9:
                raise ValueError(f"{k} must be between {lo:,} and {hi:,}")
        elif k in CHOICES:
            if not isinstance(v, str) or v not in CHOICES[k]:
                raise ValueError(f"Unknown answer for {k}")
        elif k in LISTS:
            if not isinstance(v, list) or any(not isinstance(x, str) or x not in LISTS[k] for x in v):
                raise ValueError(f"Unknown answer for {k}")
            v = sorted(set(v))
        elif k in BOOLS and not isinstance(v, bool):
            raise ValueError(f"{k} must be yes or no")
        out[k] = v
    return out


def make_profile(raw: dict) -> InvestorProfile:
    return InvestorProfile(**clean_fields(raw))


# ------------------------------------------------------------------ token <-> recommendation
def _pack(rec: dict) -> dict:
    return {"profile": rec["profile"], "options": [
        {"name": o["name"], "template": o["template"], "description": o["description"],
         "match_score": o["match_score"], "within_limits": bool(o["within_limits"]),
         "weights": [[t, float(w)] for t, w in o["analysis"]["weights"].items()]} for o in rec["options"]]}


def _weights(engine, raw) -> pd.Series:
    if not isinstance(raw, list) or not 1 <= len(raw) <= 80:
        raise ValueError("Invalid plan data")
    out = {}
    for row in raw:
        if not (isinstance(row, list) and len(row) == 2):
            raise ValueError("Invalid plan data")
        t, w = row
        if (not isinstance(t, str) or isinstance(w, bool) or not isinstance(w, (int, float))
                or not math.isfinite(w) or not 0 < w <= 1.001):
            raise ValueError("Invalid plan data")
        if t not in engine.est.tickers:
            raise ValueError("This plan uses a fund or stock that is no longer available. Please rebuild it.")
        out[t] = float(w)
    # keep the stored order (normalize_weights sorts by ticker) so results match the original exactly
    return normalize_weights(out).reindex(list(out))


def _unpack(engine, packed: dict, prof: InvestorProfile, paths) -> dict:
    """Recompute a full recommendation from stored weights, for `prof`."""
    params = compile_profile(prof)
    raw = packed.get("options")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_OPTIONS:
        raise ValueError("Invalid plan data")
    options = []
    for i, o in enumerate(raw, 1):
        if not isinstance(o, dict) or o.get("template") not in AFFINITY:
            raise ValueError("Invalid plan data")
        w = _weights(engine, o.get("weights"))
        a = analyze(w, engine.est, prof.initial_investment, prof.fractional_shares)
        options.append({
            "id": i, "name": str(o.get("name", ""))[:80], "template": o["template"],
            "description": str(o.get("description", ""))[:400], "recommended": i == 1,
            "match_score": int(o.get("match_score") or 0), "within_limits": o.get("within_limits") is True,
            "analysis": a, "suitability": suitability(a, params, engine.est),
            "projection": simulate(w, engine.est, prof.initial_investment, prof.monthly_contribution,
                                   prof.horizon_years, prof.goal_real(), paths=paths)})
    idx = next((o for o in options if o["template"] == "index_core"), None)
    for o in options:
        o["why_for_you"] = engine._why(o, prof, params, idx)
    return {
        "profile": prof.to_dict(),
        "risk": {"capacity": round(params.capacity, 2), "tolerance": round(params.tolerance, 2),
                 "risk_score": round(params.risk_score, 2), "target_volatility": params.target_vol,
                 "volatility_band": params.vol_band, "equity_range": params.equity_range,
                 "max_individual_stocks": params.stock_cap, "max_holdings": params.max_holdings,
                 "max_bad_year_loss": params.max_cvar},
        "warnings": params.warnings, "options": options, "disclaimer": DISCLAIMER,
        "market": {"data_through": str(engine.est.weekly.index[-1].date())},
    }


class _LazyCache(dict):
    """portfolio_key -> recommendation; stored weights are only re-analysed when actually needed."""

    def __init__(self, engine):
        super().__init__()
        self.engine, self.packed = engine, {}

    def __contains__(self, k):
        return super().__contains__(k) or k in self.packed

    def __missing__(self, k):
        packed, prof = self.packed[k]
        self[k] = _unpack(self.engine, packed, prof, CHECK_PATHS)
        return self[k]


# ------------------------------------------------------------------ the plan
class Plan(PlanSession):
    """A PlanSession rebuilt from the browser's token for one request."""

    def __init__(self, engine, profile: InvestorProfile, packed: list | None = None):
        self.engine, self.paths, self.history = engine, None, []
        self.assessor = Assessor(engine, _LazyCache(engine))
        for p in packed or []:
            q = make_profile(p.get("profile"))
            self.assessor.cache.packed[portfolio_key(q)] = (p, q)
        self._profile = profile

    @property
    def profile(self):
        return self.history[-1]["profile"] if self.history else self._profile

    def show(self, profile: InvestorProfile, option_id: int) -> "Plan":
        key, cache = portfolio_key(profile), self.assessor.cache
        if key in cache.packed:          # known portfolios: recompute numbers only, no re-optimising
            cache[key] = _unpack(self.engine, cache.packed[key][0], profile, self.paths)
        rec = self.assessor.recommend(profile, self.paths)
        self._push(profile, rec, self._from_option(rec, option_id), "")
        return self

    def token(self) -> dict:
        cur = portfolio_key(self.profile)
        cache = self.assessor.cache
        recs = {cur: {**_pack(self.recommendation)}}
        for k in list(dict.keys(cache)):
            recs.setdefault(k, _pack(cache[k]))
        for k, (p, _) in cache.packed.items():
            recs.setdefault(k, p)
        return {"v": TOKEN_VERSION, "profile": self.profile.to_dict(), "option": self.selected["option_id"],
                "recs": list(recs.values())[:MAX_RECS]}


def _read(token):
    if not isinstance(token, dict) or token.get("v") != TOKEN_VERSION:
        raise ValueError("This saved plan is from an older version. Please rebuild it.")
    recs, opt = token.get("recs"), token.get("option")
    if not isinstance(recs, list) or not 1 <= len(recs) <= MAX_RECS or any(not isinstance(r, dict) for r in recs):
        raise ValueError("Invalid plan data")
    if isinstance(opt, bool) or not isinstance(opt, int) or not 1 <= opt <= MAX_OPTIONS:
        raise ValueError("Invalid plan data")
    return make_profile(token.get("profile")), opt, recs


def new_plan(engine, answers) -> Plan:
    prof = make_profile(answers)
    return Plan(engine, prof).show(prof, 1)


def choose(engine, token, option_id) -> Plan:
    prof, _, recs = _read(token)
    if isinstance(option_id, bool) or not isinstance(option_id, int):
        raise ValueError("Invalid option")
    return Plan(engine, prof, recs).show(prof, option_id)


def apply(engine, token, changes) -> Plan:
    prof, opt, recs = _read(token)
    ch = clean_fields(changes)
    if not ch:
        raise ValueError("Nothing changed")
    new = replace(prof, **ch)
    # money, time or goal only -> same portfolios, keep the selected one; otherwise new recommendations
    same = portfolio_key(new) == portfolio_key(prof)
    return Plan(engine, prof, recs).show(new, opt if same else 1)


def what_if(engine, token, changes) -> dict:
    prof, opt, recs = _read(token)
    q = replace(prof, **clean_fields(changes))
    key = portfolio_key(prof)
    packed = next((r for r in recs if portfolio_key(make_profile(r.get("profile"))) == key), None)
    options = (packed or {}).get("options") or []
    if opt > len(options) or not isinstance(options[opt - 1], dict):
        raise ValueError("Invalid plan data")
    w = _weights(engine, options[opt - 1].get("weights"))
    mc = simulate(w, engine.est, q.initial_investment, q.monthly_contribution, q.horizon_years,
                  q.goal_real(), paths=SEARCH_PATHS, seed=SEED)
    return {"chance": mc["prob_goal"], "chance_words": chance_words(mc["prob_goal"]),
            "median_end_today": mc["median_end_real"], "pessimistic_end_today": mc["p10_end_real"], "mc": mc}
