"""Capital-market and engine assumptions.

Everything a portfolio manager would want to argue about lives here, so it can be
reviewed and changed without touching the maths. Values are annual, decimal.
"""
from dataclasses import dataclass, field
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data_cache"
SNAPSHOT_DIR = ROOT / "snapshot"      # frozen market data shipped with a deployment (see snapshot.py)
# On Vercel (or with PORTFOLIO_SNAPSHOT=1) the engine reads the snapshot: no downloads, no disk writes.
USE_SNAPSHOT = bool(os.environ.get("VERCEL") or os.environ.get("PORTFOLIO_SNAPSHOT"))

# History window: starts before the 2008 crisis so every risk estimate "remembers" a real crash.
HISTORY_START = "2007-01-01"
ESTIMATION_START = "2007-08-03"      # first week every factor proxy below has data
PERIODS_PER_YEAR = 52                # engine works on weekly returns

# Long-history proxies used to (a) backfill young ETFs/stocks and (b) run factor stress tests.
FACTOR_PROXIES = ["VTI", "VEA", "VWO", "IEF", "HYG", "IAU", "DBC", "VNQ"]

TREASURY_TICKERS = {"3m": "^IRX", "5y": "^FVX", "10y": "^TNX", "30y": "^TYX"}

# Reference "market portfolio" a US investor could hold passively. Black-Litterman reverse-optimises
# this mix to get equilibrium (consensus) expected returns for every asset in the universe.
REFERENCE_PORTFOLIO = {
    "VTI": 0.45, "VEA": 0.12, "VWO": 0.05,
    "BND": 0.25, "BNDX": 0.05,
    "VNQ": 0.03, "IAU": 0.03, "DBC": 0.02,
}


@dataclass
class Assumptions:
    # --- Black-Litterman -------------------------------------------------------------------
    market_sharpe: float = 0.30          # risk premium per unit of risk of the reference portfolio
    tau: float = 0.05                    # uncertainty scale of the equilibrium prior
    # Bond ETFs: expected return = live distribution yield minus expected credit losses.
    credit_loss: dict = field(default_factory=lambda: {
        "IG Corporate": 0.002, "High Yield": 0.015, "Aggregate Bond": 0.0005,
    })
    bond_view_confidence: float = 0.80   # yields are the best known predictor of bond returns
    # Valuation views (relative, per year). Most large asset managers' 10-year capital market
    # assumptions in 2024-26 put non-US equity above US equity because of US valuations (CAPE).
    # Set confidence to 0 to switch a view off.
    valuation_views: list = field(default_factory=lambda: [
        # (long, short, expected outperformance, confidence)
        ("VEA", "VTI", 0.010, 0.35),
        ("VWO", "VTI", 0.015, 0.25),
    ])
    # Stock selection alpha (Grinold): alpha = IC * residual vol * composite z-score.
    information_coefficient: float = 0.05
    stock_view_confidence: float = 0.30

    # --- Risk model --------------------------------------------------------------------------
    ewma_halflife_weeks: int = 156       # 3-year half-life: recent regime matters more
    stress_blend: float = 0.25           # weight of crisis-period correlations in the covariance
    stress_quantile: float = 0.90        # weeks with market vol above this quantile = "stress"

    # --- Simulation --------------------------------------------------------------------------
    inflation: float = 0.025
    mc_paths: int = 10_000
    mc_block_weeks: int = 26             # block bootstrap keeps crash clustering / fat tails
    seed: int = 7

    # --- Optimiser -----------------------------------------------------------------------------
    resamples: int = 20                  # Michaud resampling for mean-variance templates
    l2_diversification: float = 0.02     # small ridge penalty pushes toward more even weights
    stock_candidates: int = 40           # stocks passed to the optimiser after screening
    max_stocks_per_sector_candidates: int = 7

    # --- Goal-seeking menu --------------------------------------------------------------------
    # The recommended option uses the LOWEST risk level (between allowed - range and allowed) that
    # still reaches the goal with the priority's confidence, found by bisection. 3 loops leave a
    # 0.24-level window; see tests/loop_convergence.py and out/loop_convergence.md for the evidence.
    goal_seek_loops: int = 3
    goal_seek_range: float = 2.0         # risk levels searched below the allowed level
    # Search steps use the SAME optimiser settings as the final build (fewer resamples gave riskier
    # portfolios than the final one, so the search overstated the chance: 70% found vs 60% delivered).
    # The level found is reused as the final build, so only the Monte Carlo is cheaper in the search.
    search_paths: int = 1000             # Monte Carlo paths per search step
    menu_risk_step: float = 1.5          # "Safer" / "Growth" options sit this many levels away


ASSUMPTIONS = Assumptions()

# Hypothetical factor shocks for forward-looking stress tests (returns of the factor proxies).
HYPOTHETICAL_SCENARIOS = {
    "Equity bear market (-35%)": {"VTI": -0.35, "VEA": -0.35, "VWO": -0.40, "IEF": 0.05,
                                   "HYG": -0.15, "IAU": 0.05, "DBC": -0.20, "VNQ": -0.35},
    "Inflation + rate shock (2022-style)": {"VTI": -0.20, "VEA": -0.20, "VWO": -0.22, "IEF": -0.15,
                                            "HYG": -0.12, "IAU": 0.00, "DBC": 0.20, "VNQ": -0.28},
    "Stagflation": {"VTI": -0.25, "VEA": -0.25, "VWO": -0.28, "IEF": -0.08,
                    "HYG": -0.15, "IAU": 0.15, "DBC": 0.25, "VNQ": -0.25},
    "Deflationary recession": {"VTI": -0.25, "VEA": -0.27, "VWO": -0.30, "IEF": 0.10,
                               "HYG": -0.10, "IAU": 0.05, "DBC": -0.30, "VNQ": -0.25},
}

# Realised stress windows (peak-to-trough of US equities).
HISTORICAL_SCENARIOS = {
    "2008 Global Financial Crisis": ("2007-10-09", "2009-03-09"),
    "2011 Euro debt crisis": ("2011-04-29", "2011-10-03"),
    "2018 Q4 selloff": ("2018-09-20", "2018-12-24"),
    "2020 COVID crash": ("2020-02-19", "2020-03-23"),
    "2022 inflation & rate shock": ("2022-01-03", "2022-10-12"),
    "2025 tariff shock": ("2025-02-19", "2025-04-08"),
}
