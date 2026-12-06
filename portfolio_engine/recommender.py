"""Orchestration: profile -> candidate portfolios -> analysis -> a menu of distinct options.

Engine.recommend(profile)
  1. compile the profile into constraints (risk score, sleeves, stock cap, sector bands ...)
  2. goal seek (only with a goal and no explicitly accepted risk level): bisection over the risk
     level, between "allowed - 2" and "allowed", for the LOWEST level whose best portfolio still
     reaches the goal with the priority's confidence (a PM does not take risk the goal does not
     need). 3 loops (config.goal_seek_loops; evidence in out/loop_convergence.md).
  3. at the chosen level, build candidates from every eligible template and score fit:
       utility = E[r] - risk_aversion/2 * vol^2 + objective affinity + goal probability
                 - penalties for breaking the risk band / loss tolerance / complexity
  4. a risk-graded menu, the way advisers present choices:
       recommended  best candidate at the chosen level (must respect the investor's limits)
       safer        same strategy ~1.5 levels lower
       growth       same strategy ~1.5 levels higher, never above capacity; above the level the
                    answers support it is flagged and needs the user's confirmation
     A side with no room (e.g. capacity already reached) becomes a different strategy at the
     same level. Every option carries the passive index core AT ITS OWN LEVEL as its benchmark.
  5. full analysis + Monte Carlo for each option

Engine.analyze_custom(profile, weights)
  Re-runs the complete analysis for any user-edited portfolio (any US ticker, fetched on
  demand), checks it against the profile, and compares it with the option it came from.
"""
from __future__ import annotations

from dataclasses import replace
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

MAX_OPTIONS = 3        # recommended + safer + growth (or a different strategy where a side has no room)
GOAL_CONFIDENCE = {"essential": 0.85, "important": 0.70, "aspirational": 0.50}
ROLE_TEXT = {
    "recommended": "Recommended",
    "safer": "Safer",
    "growth": "More growth",
    "alternative": "Different approach",
}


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
                  plan: bool = True, menu: bool = True) -> dict:
        """menu=False: only the chosen level is built (no safer/growth builds). Used by the goal
        planner's risk cards, which only need the best portfolio at a given level."""
        params = compile_profile(prof)
        self.log(f"risk score {params.risk_score:.2f}/10 (capacity {params.capacity:.2f}, tolerance {params.tolerance:.2f})")
        allowed = params.risk_score
        seek, main, growth_lv = None, None, None
        if menu and prof.goal_amount and prof.accept_risk_score is None:
            seek, main, growth_lv = self._goal_seek(prof, params, screen_paths)
            self.log(f"goal seek: level {seek['level']:.2f} ({seek['status']}, {seek['loops']} loops)"
                     + (f", growth {seek['growth_level']:.2f} ({seek['growth_status']})" if growth_lv else ""))
        level = seek["level"] if seek else allowed
        main = main or self._level(prof, params, level, screen_paths)
        if not main["scored"]:
            raise ValueError("No portfolio satisfies all of this profile's limits (check exclusions and holdings limit).")
        top = self._best(main)
        picks = [("recommended", top, main)]
        if menu:
            step = ASSUMPTIONS.menu_risk_step
            sides = (("safer", max(0.5, level - step)), ("growth", min(params.capacity, level + step)))
            for role, lv in sides:
                if role == "growth" and growth_lv is not None:
                    # goal not reachable at the investor's level: growth is the level the goal needs
                    # (or capacity, the closest they can afford), found by the upward search
                    s = self._best(growth_lv)
                    if s is not None:
                        picks.append((role, s, growth_lv))
                    continue
                if abs(lv - level) < 0.5:
                    continue          # no room on this side (floor or capacity reached)
                side = self._level(prof, params, lv, screen_paths, only={top["cand"].template, "index_core"})
                s = self._pick_side(side, top, role)
                if s is not None:
                    picks.append((role, s, side))
        for s in self._alternatives(main, [p[1] for p in picks], MAX_OPTIONS - len(picks)):
            picks.append(("alternative", s, main))
        sb_notes = main["notes"]
        self.log(f"menu: " + ", ".join(f"{r} {s['cand'].name} @ {lv['level']:.2f}" for r, s, lv in picks))

        # the recommended option must respect the investor's limits; the growth option may go above the
        # level the answers support (never above capacity) and is then flagged for confirmation
        lo, hi = params.vol_band
        ok = lambda s: s["m"]["volatility"] <= hi + 0.005 and s["m"]["cvar95_1y"] <= params.max_cvar + 0.005
        if not ok(top):
            params.warnings.append("No option fully meets your loss limit and risk band; the closest one is "
                                   "recommended. Consider a cash/T-bill savings account for this money.")
        base_u = {id(s): self._utility(s["cand"], s["m"], s["mc"], prof, params)[0] for _, s, _ in picks}
        best_u = max(base_u.values())
        options = []
        for i, (role, s, lv) in enumerate(picks, 1):
            o = self._build_option(i, s["cand"], prof, params, paths, base_u[id(s)], best_u)
            o["within_limits"] = bool(ok(s))
            if not o["within_limits"]:
                o["match_score"] = min(o["match_score"], 99)
            o["role"] = role
            o["risk_level"] = round(lv["level"], 2)
            o["needs_confirmation"] = bool(lv["level"] > allowed + 0.01)
            bench = lv["index"]
            o["benchmark"] = (benchmark_summary(bench["cand"].weights, self.est, prof, paths)
                              if bench is not None else None)
            options.append(o)
        options[0]["recommended"] = True
        for o in options:
            o["why_for_you"] = self._why(o, prof, params)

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
            "notes": self.est.notes + sb_notes,
            "disclaimer": DISCLAIMER,
            "goal_seek": seek,
            "lite": not menu,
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

    # ------------------------------------------------------------------ building blocks
    def _level(self, prof, params, level, screen_paths, only=None, resamples=None, mc_paths=None) -> dict:
        """Candidates built and scored at one risk level. The investor's own level uses the profile
        as is; any other level is the same profile with that level accepted explicitly."""
        lp = prof if abs(level - params.risk_score) < 1e-9 else replace(prof, accept_risk_score=float(level))
        lparams = params if lp is prof else compile_profile(lp)
        sb = StrategyBuilder(self.est, lp, lparams, resamples=resamples)
        scored = []
        for c in sb.build(only=only):
            m = core_metrics(c.weights, self.est)
            mc = simulate(c.weights, self.est, prof.initial_investment, prof.monthly_contribution,
                          prof.horizon_years, prof.goal_real(), paths=mc_paths or screen_paths, seed=11)
            u, flags = self._utility(c, m, mc, lp, lparams)
            lo, hi = lparams.vol_band
            ok = m["volatility"] <= hi + 0.005 and m["cvar95_1y"] <= lparams.max_cvar + 0.005
            scored.append({"cand": c, "m": m, "mc": mc, "u": u, "flags": flags, "ok": ok})
        index = next((s for s in scored if s["cand"].template == "index_core"), None)
        return {"level": float(level), "prof": lp, "params": lparams, "scored": scored, "index": index,
                "notes": sb.notes}

    @staticmethod
    def _best(lv):
        """Highest fit among candidates within this level's limits (closest one if none is)."""
        pool = [s for s in lv["scored"] if s["ok"]] or lv["scored"]
        return max(pool, key=lambda s: s["u"]) if pool else None

    @staticmethod
    def _pick_side(lv, top, role):
        """Another level's portfolio, aimed at the recommended option's ACTUAL volatility +/- the menu
        step (1.6% volatility per risk level), so the three options are evenly spaced even when the
        recommended one sits below its own band. It must be within that level's limits and really on
        its side; the same strategy is preferred (0.01 of volatility is worth switching strategy)."""
        v0 = top["m"]["volatility"]
        step = 0.016 * ASSUMPTIONS.menu_risk_step
        aim = v0 - step if role == "safer" else v0 + step
        right_side = (lambda s: s["m"]["volatility"] <= v0 - 0.005) if role == "safer" else \
                     (lambda s: s["m"]["volatility"] >= v0 + 0.005)
        pool = [s for s in lv["scored"] if s["ok"] and right_side(s)]
        if not pool:
            return None
        same = top["cand"].template
        return min(pool, key=lambda s: (abs(s["m"]["volatility"] - aim) + (0 if s["cand"].template == same else 0.01),
                                        -s["m"]["expected_return"]))

    @staticmethod
    def _alternatives(lv, chosen, n):
        """Different strategies at the same level, for sides that have no room."""
        out = []
        if n <= 0:
            return out
        pool = sorted([s for s in lv["scored"] if s["ok"]] or lv["scored"], key=lambda s: -s["u"])
        umax = pool[0]["u"] if pool else 0
        umin = min((s["u"] for s in pool), default=0)
        span = max(umax - umin, 1e-6)
        while len(out) < n:
            taken = chosen + out
            used = {s["cand"].template for s in taken}
            best, best_sc = None, -9
            for s in pool:
                if s["cand"].template in used:
                    continue
                ov = max(overlap(s["cand"].weights, c["cand"].weights) for c in taken)
                if ov > 0.75:
                    continue
                sc = (s["u"] - umin) / span - 0.6 * ov - (0.3 if s["cand"].template == "index_core" else 0)
                if sc > best_sc:
                    best, best_sc = s, sc
            if best is None:
                break
            out.append(best)
        return out

    def _goal_seek(self, prof, params, screen_paths):
        """Goal-aware risk levels, by bisection (each step is a full build at that level, same settings as
        the final one, with a smaller Monte Carlo).

        * Goal reachable at the allowed level: the LOWEST level in [allowed - range, allowed] that still
          reaches it with the priority's confidence becomes the recommended level.
        * Goal NOT reachable at the allowed level: the recommended option stays at the allowed level, and
          the search goes UP, between the allowed level and capacity, for the lowest level that does reach
          it. That level becomes the growth option (needs the investor's OK). If even capacity falls short,
          the growth option sits at capacity: the closest the investor can afford to get.

        Returns (summary, recommended-level build, growth-level build or None)."""
        A = ASSUMPTIONS
        target = GOAL_CONFIDENCE.get(prof.goal_priority, 0.70)
        hi = params.risk_score
        lo = max(0.5, hi - A.goal_seek_range)
        cap = params.capacity
        evals, levels = {}, {}

        def chance(s):
            s = hi if abs(s - hi) < 1e-9 else round(float(s), 4)
            key = round(s, 4)
            if key not in evals:
                lv = self._level(prof, params, s, screen_paths, mc_paths=A.search_paths)
                b = self._best(lv)
                evals[key], levels[key] = ((b["mc"]["prob_goal"] or 0.0) if b else 0.0), lv
            return evals[key]

        def bisect(a, b):
            """a misses the target, b meets it: narrow down and return the lowest level seen to meet it.
            Chance is not always monotone in risk (the winning strategy can switch), hence 'lowest seen'."""
            start = a
            for _ in range(A.goal_seek_loops):
                m = (a + b) / 2
                if chance(m) >= target:
                    b = m
                else:
                    a = m
                out["loops"] += 1
            return min(s for s, c in evals.items() if c >= target and s > start + 1e-9)

        out = {"target": target, "allowed": round(hi, 4), "range": [round(lo, 4), round(hi, 4)], "loops": 0,
               "growth_level": None, "growth_status": None}
        growth = None
        if chance(hi) >= target:
            if hi - lo < 0.25:
                status, level = "no_room", hi
            elif chance(lo) >= target:
                status, level = "met_at_floor", lo
            else:
                level, status = bisect(lo, hi), "met"
        else:
            status, level = "not_reachable", hi          # recommended stays within the investor's own level
            if cap - hi >= 0.25:
                out["range_up"] = [round(hi, 4), round(cap, 4)]
                if chance(cap) < target:
                    growth, out["growth_status"] = cap, "closest"
                else:
                    growth, out["growth_status"] = bisect(hi, cap), "reaches_goal"
                out["growth_level"] = round(growth, 4)

        # the search used a smaller Monte Carlo: re-score the chosen builds with the usual one
        picked = [levels[round(level, 4)]]
        if growth is not None:
            picked.append(levels[round(growth, 4)])
        for lv in picked:
            for sc in lv["scored"]:
                sc["mc"] = simulate(sc["cand"].weights, self.est, prof.initial_investment, prof.monthly_contribution,
                                    prof.horizon_years, prof.goal_real(), paths=screen_paths, seed=11)
                sc["u"], sc["flags"] = self._utility(sc["cand"], sc["m"], sc["mc"], lv["prof"], lv["params"])
        return ({**out, "level": float(picked[0]["level"]), "status": status,
                 "evaluated": [[s, round(c, 4)] for s, c in sorted(evals.items())]},
                picked[0], picked[1] if growth is not None else None)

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

    def _why(self, o, prof, p: ProfileParams, idx=None):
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
        b = o.get("benchmark") or (idx and idx["analysis"])
        if b and o["template"] != "index_core":
            lines.append(f"vs simple index funds at the same risk level: {a['expected_return'] - b['expected_return']:+.2%} "
                         f"expected return/yr, {a['volatility'] - b['volatility']:+.1%} volatility, "
                         f"{a['cvar95_1y'] - b['cvar95_1y']:+.1%} bad-year loss, fees {a['fee']:.2%} vs {b['fee']:.2%}.")
        if o.get("needs_confirmation"):
            lines.append(f"Risk level {o['risk_level']:.1f} is above the {p.risk_score:.1f} your answers support "
                         f"(still within what your finances can handle, {p.capacity:.1f}). Choosing it needs your OK.")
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


def benchmark_summary(w: pd.Series, est: Estimates, prof, paths: int | None = None) -> dict:
    """The passive index core at an option's own risk level: what the option is compared with."""
    m = core_metrics(w, est)
    mc = simulate(w, est, prof.initial_investment, prof.monthly_contribution, prof.horizon_years,
                  prof.goal_real(), paths=paths)
    return {"weights": w, "expected_return": m["expected_return"], "volatility": m["volatility"],
            "cvar95_1y": m["cvar95_1y"], "fee": m["fee"], "equity_share": m["equity_share"],
            "prob_goal": mc["prob_goal"], "median_end_real": mc["median_end_real"]}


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
