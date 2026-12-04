"""Investor profile -> risk score -> optimiser constraints.

The scoring follows standard suitability practice:
  * risk CAPACITY  - how much loss the investor can afford (horizon, income, buffers, debt)
  * risk TOLERANCE - how much loss they can stomach (behavioural answers in dollars)
  * risk NEED      - how much return the goal requires (checked after simulation)
Final risk score = min(capacity, tolerance). An aggressive objective never overrides a low
capacity; the engine explains the conflict instead of silently taking the risk.

Personalisation knobs that change WHAT gets recommended (not just how much risk):
  objective  : preserve | income | balanced | growth | max_growth
  knowledge  : beginner | intermediate | advanced | expert  -> how much individual-stock exposure
  preferences: exclusions, sector likes, dividend focus, ETF-only, max holdings, employer sector
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .config import ASSUMPTIONS
from .universe import EXCLUSION_TAGS, SECTOR_LABELS

OBJECTIVES = ["preserve", "income", "balanced", "growth", "max_growth"]
KNOWLEDGE = ["beginner", "intermediate", "advanced", "expert"]


@dataclass
class InvestorProfile:
    name: str = "Investor"
    age: int = 35
    horizon_years: int = 20
    initial_investment: float = 50_000
    monthly_contribution: float = 500
    goal_amount: float | None = None
    goal_in_todays_dollars: bool = True       # True: buying power today; False: amount shown on the statement
    goal_priority: str = "important"          # essential (85% confidence) | important (70%) | aspirational (50%)

    # capacity
    income_stability: str = "stable"          # stable | variable | unstable
    share_of_savings: float = 0.5             # this money as a share of ALL savings (cash + investments, not the home)
    high_interest_debt: float = 0.0           # dollars of credit-card or other high-interest debt (0 = none)

    # tolerance
    drawdown_reaction: str = "hold"           # sell_all | sell_some | hold | buy_more
    max_acceptable_loss: float = 0.25         # worst 1-year loss they can live with
    self_rated_risk: int = 5                  # 1-10

    # what they want
    objective: str = "balanced"
    knowledge: str = "intermediate"
    exclusions: list = field(default_factory=list)        # tags from universe.EXCLUSION_TAGS
    exclude_tickers: list = field(default_factory=list)
    exclude_sectors: list = field(default_factory=list)  # sector keys to avoid entirely (direct stocks + sector funds)
    preferred_sectors: list = field(default_factory=list) # sector keys, e.g. "technology"
    employment_sector: str | None = None      # human capital: avoid doubling up on your job's sector
    etf_only: bool = False
    max_holdings: int | None = None
    fractional_shares: bool = True

    # set by the goal planner (or by a user who explicitly accepts it): overrides tolerance, loss limit
    # and objective caps, but can NEVER exceed risk capacity
    accept_risk_score: float | None = None

    def goal_real(self, years: float | None = None) -> float | None:
        """Goal expressed in today's dollars (what the simulation compares against)."""
        if not self.goal_amount:
            return None
        if self.goal_in_todays_dollars:
            return float(self.goal_amount)
        y = self.horizon_years if years is None else years
        return float(self.goal_amount) / (1 + ASSUMPTIONS.inflation) ** y

    def goal_label(self) -> str:
        if not self.goal_amount:
            return ""
        if self.goal_in_todays_dollars:
            return f"${self.goal_amount:,.0f} (today's dollars)"
        return f"${self.goal_amount:,.0f} in {self.horizon_years} years (about ${self.goal_real():,.0f} in today's dollars)"

    @classmethod
    def from_json(cls, path) -> "InvestorProfile":
        data = json.loads(Path(path).read_text())
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})

    def to_dict(self):
        return asdict(self)


@dataclass
class ProfileParams:
    """Everything the optimiser needs, compiled from the profile."""
    capacity: float
    tolerance: float
    risk_score: float
    target_vol: float
    vol_band: tuple
    equity_range: tuple
    min_defensive: float
    max_real_assets: float
    max_credit: float
    stock_cap: float                 # max share in individual stocks
    max_single_stock: float
    max_company_lookthrough: float   # same company via ETFs + direct holding
    sector_band_up: float            # allowed overweight vs market, as share of equity sleeve
    sector_band_down: float | None   # None = no minimum (allows concentrated portfolios)
    sector_overrides: dict           # sector -> extra upper band (+) or cap (0 = exclude)
    max_holdings: int
    min_position: float
    risk_aversion: float
    max_cvar: float                  # tolerance for a 1-in-20 bad year (expected loss beyond VaR95)
    excluded_tickers: set
    excluded_sectors: set
    aggressiveness: float            # 0..1, loosens concentration limits gradually
    warnings: list
    core_equity_min: float = 0.0     # broad index funds as share of the equity sleeve
    breakdown: dict = field(default_factory=dict)   # how each answer moved the scores (for the UI)


def _debt_penalty(debt, invested):
    """0 with no debt, -0.5 at 10% of the invested amount, -1 at 25%, -2 (the old yes/no penalty) from 50%.
    Measured against at least $10k so a few hundred dollars on a small first investment barely registers."""
    ratio = max(debt, 0.0) / max(invested, 10_000.0)
    return float(np.interp(ratio, [0.0, 0.1, 0.25, 0.5], [0.0, 0.5, 1.0, 2.0]))


def _horizon_score(h):
    return float(np.interp(h, [1, 3, 5, 10, 20, 30], [1, 2.5, 4.5, 6.5, 8.5, 10]))


def compile_profile(p: InvestorProfile) -> ProfileParams:
    warnings = []
    if p.objective not in OBJECTIVES:
        raise ValueError(f"objective must be one of {OBJECTIVES}")
    if p.knowledge not in KNOWLEDGE:
        raise ValueError(f"knowledge must be one of {KNOWLEDGE}")

    # ---- capacity (each component recorded so the app can show WHY the score is what it is)
    cap_parts = {
        f"Horizon {p.horizon_years} years (base)": _horizon_score(p.horizon_years),
        f"Income {p.income_stability}": -{"stable": 0, "variable": 1, "unstable": 2}.get(p.income_stability, 0),
        # numeric answers act gradually (no cliffs at 75% / age 60)
        # Share of savings: up to half, the rest of your savings is at least as big as this portfolio and
        # covers emergencies, so no penalty. Near 100% there is no cash buffer left and everything rides
        # on the market (this replaces the old emergency-fund and share-of-net-worth answers).
        f"Investing {p.share_of_savings:.0%} of your savings": -float(np.interp(p.share_of_savings, [0.5, 0.75, 0.9, 1.0], [0.0, 1.0, 2.0, 2.5])),
        # Debt is scaled to the money invested: $2k on a $100k portfolio barely matters, $20k on $20k does.
        f"High-interest debt ${p.high_interest_debt:,.0f}": -_debt_penalty(p.high_interest_debt, p.initial_investment),
        f"Age {p.age}": -float(np.interp(p.age, [55, 75], [0.0, 1.0])),
    }
    if p.share_of_savings >= 0.9:
        warnings.append("This is almost all of your savings. Keep 3 to 6 months of expenses in cash outside the "
                        "portfolio, otherwise a job loss could force you to sell at the bottom.")
    if p.high_interest_debt > 0:
        warnings.append(f"Paying off ${p.high_interest_debt:,.0f} of high-interest debt (credit cards ~20%+) is a "
                        "guaranteed return no portfolio here can match. Consider doing that first.")
    cap = float(np.clip(sum(cap_parts.values()), 1, 10))

    # ---- tolerance (average of three answers)
    react = {"sell_all": 2, "sell_some": 4, "hold": 7, "buy_more": 9}[p.drawdown_reaction]
    loss = float(np.interp(p.max_acceptable_loss, [0.05, 0.10, 0.20, 0.30, 0.40, 0.50], [1, 3, 5, 7, 9, 10]))
    tol = float(np.clip((react + loss + p.self_rated_risk) / 3, 1, 10))
    tol_parts = {f"Crash reaction: {p.drawdown_reaction.replace('_', ' ')}": react,
                 f"Max acceptable 1-year loss {p.max_acceptable_loss:.0%}": loss,
                 f"Self-rated risk {p.self_rated_risk}/10": float(p.self_rated_risk)}

    score = min(cap, tol)
    implied = {"preserve": 2.5, "income": 4.5, "balanced": 6, "growth": 7.5, "max_growth": 9.5}[p.objective]
    if implied - score >= 2:
        warnings.append(
            f"Your objective ({p.objective.replace('_', ' ')}) implies more risk (~{implied:.0f}/10) than your "
            f"{'capacity' if cap < tol else 'tolerance'} allows ({score:.1f}/10). Options are capped at your "
            "risk score; to reach the objective, extend the horizon or increase contributions.")
    # a cautious objective lowers the score (people may choose less risk than they could take)
    if p.objective in ("preserve", "income"):
        score = min(score, implied + 1)
    if p.horizon_years < 3:  # short horizons are already limited smoothly through the horizon score
        warnings.append("Horizon under 3 years: stocks can stay down longer than that, so equity is limited.")

    # The stated maximum loss is a HARD limit, so it caps the whole risk score (volatility target,
    # equity range, bond minimum, stock allowance), not just volatility. Across these portfolios the
    # expected loss in a 1-in-20 bad year is about 2.0-2.3x volatility (2.25 used, conservative).
    loss_score = (p.max_acceptable_loss / 2.25 - 0.025) / 0.016
    loss_capped = None
    if loss_score < score:
        loss_capped = max(0.5, loss_score)
        warnings.append(f"Your maximum acceptable loss ({p.max_acceptable_loss:.0%}) is stricter than the rest of "
                        f"your answers, so it sets your risk score: {score:.1f} -> {loss_capped:.1f} "
                        f"(volatility about {0.025 + 0.016 * loss_capped:.1%}).")
        score = loss_capped

    accepted = None
    if p.accept_risk_score is not None:
        # explicit choice to take a different risk level: allowed up to (never above) capacity
        accepted = float(np.clip(p.accept_risk_score, 0.5, cap))
        if accepted > score + 1e-9:
            warnings.append(f"You chose to accept risk level {accepted:.1f}/10, above the {score:.1f} your loss "
                            f"tolerance answers support. Expect larger swings than you said you were comfortable with.")
        score = accepted

    s = score
    target_vol = 0.025 + 0.016 * s
    vol_band = (max(0.02, target_vol - 0.02), target_vol + 0.02)
    eq_max = float(np.clip(0.10 * s + 0.05, 0.15, 1.0))
    eq_min = float(np.clip(eq_max - 0.30, 0.0, 1.0))
    min_def = float(np.clip(0.90 - 0.10 * s, 0.0, 0.85))

    # ---- individual stocks: knowledge x objective x risk
    base = {"beginner": 0.0, "intermediate": 0.20, "advanced": 0.40, "expert": 0.65}[p.knowledge]
    mult = {"preserve": 0.0, "income": 0.5, "balanced": 0.75, "growth": 1.0, "max_growth": 1.25}[p.objective]
    risk_mult = float(np.clip((s - 3.5) / 3.5, 0.0, 1.0))       # 0 at score 3.5 -> full at 7, linear
    stock_cap = 0.0 if p.etf_only else float(min(0.85, base * mult * risk_mult))

    # aggressiveness 0..1 loosens concentration limits gradually (was an on/off switch at 7.5)
    obj_w = {"growth": 0.5, "max_growth": 1.0}.get(p.objective, 0.0)
    agg = float(np.clip((s - 6.5) / 2.5, 0.0, 1.0)) * obj_w
    know_w = {"beginner": 0.0, "intermediate": 0.5, "advanced": 1.0, "expert": 1.0}[p.knowledge]
    max_single = 0.05 + 0.05 * agg * know_w
    max_company = 0.08 + 0.07 * agg

    band_up = {"preserve": 0.08, "income": 0.10, "balanced": 0.10, "growth": 0.12, "max_growth": 0.15}[p.objective]
    band_dn = {"preserve": 0.10, "income": 0.15, "balanced": 0.12, "growth": 0.15, "max_growth": None}[p.objective]

    sector_over = {}
    for sec in p.preferred_sectors:
        sector_over[sec] = sector_over.get(sec, 0) + 0.10
    if p.employment_sector:
        sector_over[p.employment_sector] = sector_over.get(p.employment_sector, 0) - 0.07
        warnings.append(
            f"You work in {SECTOR_LABELS.get(p.employment_sector, p.employment_sector)}: your salary already "
            "depends on that sector, so the engine avoids overweighting it (human-capital diversification).")

    excl_t = set(p.exclude_tickers)
    excl_s = set(p.exclude_sectors)
    for tag in p.exclusions:
        rule = EXCLUSION_TAGS.get(tag, {})
        excl_t |= set(rule.get("tickers", []))
        excl_s |= set(rule.get("sectors", []))

    default_holdings = {"beginner": 6, "intermediate": 12, "advanced": 20, "expert": 25}[p.knowledge]
    max_h = p.max_holdings or default_holdings
    min_pos = float(np.interp(max_h, [10, 30], [0.02, 0.015]))
    if not p.fractional_shares:
        amt = p.initial_investment
        practical = int(np.interp(amt, [1_000, 3_000, 10_000, 30_000], [3, 5, 10, 25]))
        if max_h > practical:
            max_h = practical
            min_pos = max(min_pos, float(np.interp(amt, [1_000, 3_000, 10_000, 30_000], [0.12, 0.07, 0.04, 0.02])))
            warnings.append(f"Without fractional shares, ${amt:,.0f} supports about {practical} positions "
                            f"of at least {min_pos:.0%} each, so holdings are limited accordingly.")

    # individual stocks must be physically holdable: limited slots and minimum position sizes
    if stock_cap > 0:
        holdable = max(0, max_h - 2) * max_single
        if min_pos > max_single:
            holdable = 0.0
            warnings.append("Account size without fractional shares is too small for individual stocks at a "
                            "safe position size; the engine uses ETFs only.")
        stock_cap = float(min(stock_cap, holdable))

    return ProfileParams(
        capacity=cap, tolerance=tol, risk_score=s,   # exact; rounded only for display
        target_vol=target_vol, vol_band=vol_band, equity_range=(eq_min, eq_max),
        min_defensive=min_def, max_real_assets=float(np.interp(s, [1, 3, 5], [0.05, 0.10, 0.15])),
        max_credit=float(np.interp(s, [2, 5], [0.04, 0.10])),
        stock_cap=stock_cap, max_single_stock=max_single, max_company_lookthrough=max_company,
        sector_band_up=band_up, sector_band_down=band_dn, sector_overrides=sector_over,
        max_holdings=int(max_h), min_position=min_pos,
        # calibrated so the best trade-off sits at the investor's target volatility:
        # max E[r] - lambda/2 * vol^2  ->  optimal vol = Sharpe / lambda
        risk_aversion=float(ASSUMPTIONS.market_sharpe / target_vol),
        max_cvar=float(max(p.max_acceptable_loss, 0.03) if accepted is None
                       else max(p.max_acceptable_loss, 2.25 * target_vol)),
        excluded_tickers=excl_t, excluded_sectors=excl_s,
        aggressiveness=agg, warnings=warnings,
        breakdown={"capacity": cap_parts, "tolerance": tol_parts, "objective_cap": implied + 1
                   if p.objective in ("preserve", "income") else None, "loss_cap": loss_capped,
                   "accepted": accepted},
        core_equity_min={"preserve": .5, "income": .35, "balanced": .4, "growth": .25, "max_growth": 0.}[p.objective],
    )
