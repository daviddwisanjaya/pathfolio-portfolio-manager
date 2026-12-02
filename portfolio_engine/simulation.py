"""Monte Carlo projection of how the money grows.

Method (deliberately not a normal-distribution toy):
  * the portfolio's own weekly history since 2007 is standardised and re-scaled to the
    FORWARD-looking expected return and volatility (so the 2009-2021 bull market is not
    assumed to repeat, but the shape of crashes and recoveries is kept),
  * paths are built by block bootstrap (26-week blocks): crashes cluster like in reality,
  * monthly contributions are added, results reported nominal and in today's dollars.
Outputs: fan chart percentiles per year, probability of reaching the goal, chance of ending
below what you put in, bad-year loss, typical and severe drawdowns, required return (risk need).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import ASSUMPTIONS, PERIODS_PER_YEAR
from .estimates import Estimates

N = PERIODS_PER_YEAR
PCTS = [5, 10, 25, 50, 75, 90, 95]


def simulate(w: pd.Series, est: Estimates, initial: float, monthly: float, years: int,
             goal_real: float | None = None, paths: int | None = None, seed: int | None = None) -> dict:
    A = ASSUMPTIONS
    paths = paths or A.mc_paths
    rng = np.random.default_rng(A.seed if seed is None else seed)
    t = list(w.index)
    hist = (est.weekly[t] @ w).values
    fee = float(w @ est.meta.loc[t, "expense"].astype(float))
    mu_a = float(w @ est.mu[t]) - fee
    vol_a = float(np.sqrt(w @ est.cov.loc[t, t] @ w))
    z = (hist - hist.mean()) / hist.std()
    r_hist = mu_a / N + vol_a / np.sqrt(N) * z            # forward-looking weekly returns, real crash shapes

    weeks = int(years * N)
    blk = A.mc_block_weeks
    nb = int(np.ceil(weeks / blk))
    contrib = monthly * 12 / N
    infl_w = (1 + A.inflation) ** (1 / N) - 1

    year_marks = [y * N for y in range(1, years + 1)]
    snaps = np.zeros((paths, years))
    ret_index_end = np.zeros(paths)
    first_year = np.zeros(paths)
    max_dd = np.zeros(paths)
    chunk = 2500
    for s in range(0, paths, chunk):
        n = min(chunk, paths - s)
        starts = rng.integers(0, len(r_hist) - blk, size=(n, nb))
        idx = (starts[:, :, None] + np.arange(blk)).reshape(n, -1)[:, :weeks]
        R = r_hist[idx].astype(np.float64)
        V = np.full(n, float(initial))
        I = np.ones(n)
        peak = np.ones(n)
        dd = np.zeros(n)
        yi = 0
        for k in range(weeks):
            r = R[:, k]
            V = V * (1 + r) + contrib
            I = I * (1 + r)
            peak = np.maximum(peak, I)
            dd = np.minimum(dd, I / peak - 1)
            if k + 1 == N:
                first_year[s:s + n] = I - 1
            if yi < years and k + 1 == year_marks[yi]:
                snaps[s:s + n, yi] = V
                yi += 1
        ret_index_end[s:s + n] = I
        max_dd[s:s + n] = dd

    yrs = np.arange(1, years + 1)
    deflator = (1 + A.inflation) ** yrs
    contributed = initial + monthly * 12 * yrs
    nominal = pd.DataFrame({f"p{p}": np.percentile(snaps, p, axis=0) for p in PCTS}, index=yrs)
    real = nominal.div(deflator, axis=0)
    nominal["contributed"] = contributed
    real["contributed"] = contributed / deflator

    end_real = snaps[:, -1] / deflator[-1]
    ann = ret_index_end ** (1 / years) - 1
    out = {
        "years": years,
        "nominal": nominal, "real": real,
        "median_end_nominal": float(np.median(snaps[:, -1])),
        "median_end_real": float(np.median(end_real)),
        "p10_end_real": float(np.percentile(end_real, 10)),
        "end_real_percentiles": [float(x) for x in np.percentile(end_real, np.arange(1, 100))],
        "p90_end_real": float(np.percentile(end_real, 90)),
        "total_contributed": float(contributed[-1]),
        "prob_below_contributed": float((snaps[:, -1] < contributed[-1]).mean()),
        "median_annual_return": float(np.median(ann)),
        "p10_annual_return": float(np.percentile(ann, 10)),
        "p30_annual_return": float(np.percentile(ann, 30)),
        "p90_annual_return": float(np.percentile(ann, 90)),
        "prob_loss_1y": float((first_year < 0).mean()),
        "bad_year_1in20": float(-np.percentile(first_year, 5)),
        "median_max_drawdown": float(np.median(max_dd)),
        "severe_max_drawdown": float(np.percentile(max_dd, 5)),
        "goal_real": goal_real,
        "prob_goal": float((end_real >= goal_real).mean()) if goal_real else None,
    }
    if goal_real:
        out["required_return"] = required_return(initial, monthly, years, goal_real * deflator[-1])
    return out


def required_contribution(initial, years, annual_return, target_nominal) -> float:
    """Monthly contribution needed to reach the target at a given annual return."""
    g = (1 + annual_return) ** (1 / 12) - 1
    n = years * 12
    grown = initial * (1 + g) ** n
    factor = ((1 + g) ** n - 1) / g if g else n
    return max(0.0, (target_nominal - grown) / factor)


def required_return(initial, monthly, years, target_nominal) -> float | None:
    """Annual return needed to reach the target (the investor's risk NEED)."""
    def fv(r):
        g = (1 + r) ** (1 / 12) - 1
        n = years * 12
        return initial * (1 + g) ** n + (monthly * (((1 + g) ** n - 1) / g) if g else monthly * n)
    lo, hi = -0.5, 0.5
    if fv(hi) < target_nominal:
        return None
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if fv(mid) < target_nominal else (lo, mid)
    return (lo + hi) / 2
