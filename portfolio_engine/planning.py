"""Planning session: recommend -> show the chance -> suggest changes -> apply -> repeat.

How a planner handles "the portfolio can't reach the goal"
-----------------------------------------------------------
A portfolio can't be made to fit a goal; the PLAN around it is what gets adjusted. The
portfolio is chosen for the person's risk (capacity and tolerance). Savings, time and the goal
itself are adjusted to fit the portfolio, and risk is changed last, only within capacity, and
only with explicit consent. This module does that:

1. Goal priority sets the confidence required:
     essential (must reach, e.g. retirement minimum, home deposit)  -> 85%
     important (would really like to reach)                          -> 70%
     aspirational (nice to have)                                     -> 50%
2. assess() returns the goal status in plain words plus suggestion cards:
     * a SUGGESTED PLAN: the mix of small changes (save a bit more, a few more years, optionally a
       moderate risk step) that reaches the target with the least total "pain"
     * single levers: save more / invest longer / lump sum / accept more risk / adjust the goal
     * order depends on priority: essential goals keep the goal fixed and lead with saving and time;
       aspirational goals lead with "what you can count on"
     * on track: "you could take LESS risk" / "you could aim higher" / "you could save less"
3. PlanSession.apply(card id or any answer changes) re-runs only what is needed:
     money, time or goal changes -> same portfolios, new projections (seconds)
     risk or preference changes  -> new portfolios (cached, so going back and forth is instant)
   and records what changed vs the previous round, so the UI can show "before -> after".

Every state is plain data (dicts/lists/numbers), so the UI renders it directly.
"""
from __future__ import annotations

import copy
import json
from dataclasses import replace

import numpy as np

from .profile import InvestorProfile, compile_profile
from .simulation import simulate

from .recommender import GOAL_CONFIDENCE as PRIORITY_TARGET   # noqa: E402  (one table for engine + planner)
SEARCH_PATHS = 1000      # inside searches (fast)
CHECK_PATHS = 3000       # to confirm the chance shown on each card
SEED = 21


def chance_words(p: float | None) -> str:
    if p is None:
        return "no goal set"
    for lim, word in ((0.85, "very likely"), (0.70, "likely"), (0.50, "about even"), (0.25, "unlikely")):
        if p >= lim:
            return word
    return "very unlikely"


def portfolio_key(prof: InvestorProfile) -> str:
    """Everything that changes which portfolios are built (money/goal fields excluded)."""
    p = compile_profile(prof)
    sig = {
        "risk": round(p.risk_score, 4), "vol": round(p.target_vol, 5), "eq": [round(x, 4) for x in p.equity_range],
        "def": round(p.min_defensive, 4), "stock": round(p.stock_cap, 4), "single": round(p.max_single_stock, 4),
        "company": round(p.max_company_lookthrough, 4), "ra": round(p.max_real_assets, 4),
        "credit": round(p.max_credit, 4), "hold": p.max_holdings, "minpos": round(p.min_position, 4),
        "cvar": round(p.max_cvar, 4), "xt": sorted(p.excluded_tickers), "xs": sorted(p.excluded_sectors),
        "sec": sorted((k, round(v, 4)) for k, v in p.sector_overrides.items()), "core": p.core_equity_min,
        "agg": round(p.aggressiveness, 4), "band": [p.sector_band_up, p.sector_band_down],
        "obj": prof.objective, "know": prof.knowledge, "react": prof.drawdown_reaction,
        "loss": round(prof.max_acceptable_loss, 4),
    }
    return json.dumps(sig, sort_keys=True)


# =============================================================================== assessment
class Assessor:
    def __init__(self, engine, cache: dict | None = None):
        self.engine = engine
        self.cache = cache if cache is not None else {}

    # ---------------------------------------------------------------- portfolios (cached)
    def recommend(self, prof: InvestorProfile, paths: int | None = None, menu: bool = True) -> dict:
        """menu=False: only the best portfolio at the profile's level is needed (risk cards); such a
        'lite' result is cached but never served when the full 3-option menu is asked for."""
        key = portfolio_key(prof)
        if key in self.cache:
            rec = self.cache[key]
            if not (menu and rec.get("lite")):
                return rec if rec["profile"] == prof.to_dict() else self.reproject(rec, prof, paths)
        rec = self.engine.recommend(prof, paths=paths, plan=False, menu=menu)
        self.cache[key] = rec
        return rec

    def reproject(self, rec: dict, prof: InvestorProfile, paths: int | None = None) -> dict:
        """Same portfolios, new money/time/goal: recompute projections and explanations only."""
        out = copy.copy(rec)
        out["profile"] = prof.to_dict()
        params = compile_profile(prof)
        opts = []
        old = rec["profile"]
        resize = (old["initial_investment"], old["fractional_shares"]) != (prof.initial_investment, prof.fractional_shares)
        for o in rec["options"]:
            o2 = dict(o)
            if resize:      # dollar amounts per holding depend on the amount invested
                from .analytics import analyze
                o2["analysis"] = analyze(o["analysis"]["weights"], self.engine.est, prof.initial_investment,
                                         prof.fractional_shares)
            o2["projection"] = simulate(o["analysis"]["weights"], self.engine.est, prof.initial_investment,
                                        prof.monthly_contribution, prof.horizon_years, prof.goal_real(), paths=paths)
            if o.get("benchmark"):
                from .recommender import benchmark_summary
                o2["benchmark"] = benchmark_summary(o["benchmark"]["weights"], self.engine.est, prof, paths)
            opts.append(o2)
        for o in opts:
            o["why_for_you"] = self.engine._why(o, prof, params)
        out["options"] = opts
        return out

    # ---------------------------------------------------------------- goal status
    def goal_status(self, prof: InvestorProfile, sel: dict) -> dict | None:
        """sel = the selected portfolio (an option or an edited version): needs 'projection'."""
        if not prof.goal_amount:
            return None
        mc = sel["projection"]
        target = PRIORITY_TARGET.get(prof.goal_priority, 0.70)
        p = mc["prob_goal"]
        count_on = mc["end_real_percentiles"][int(round((1 - target) * 100)) - 1]
        return {
            "label": prof.goal_label(), "priority": prof.goal_priority, "target_chance": target,
            "chance": p, "chance_words": chance_words(p), "on_track": p >= target,
            "gap_today_dollars": max(0.0, prof.goal_real() - count_on),
            "median_end_today": mc["median_end_real"], "pessimistic_end_today": mc["p10_end_real"],
            "optimistic_end_today": mc["p90_end_real"],
            "can_count_on_today": count_on,      # amount reached with the target confidence
        }

    # ---------------------------------------------------------------- suggestion cards
    def assess(self, prof: InvestorProfile, rec: dict, sel: dict | None = None) -> dict:
        """Goal status + suggestion cards for the SELECTED portfolio (default: the recommended option)."""
        sel = sel or rec["options"][0]
        goal = self.goal_status(prof, sel)
        if goal is None:
            return {"goal": None, "suggestions": []}
        cards = self._on_track(prof, sel, goal) if goal["on_track"] else self._off_track(prof, sel, goal)
        return {"goal": goal, "suggestions": cards}

    def _chance(self, prof, weights, paths=SEARCH_PATHS, **kw):
        q = replace(prof, **kw) if kw else prof
        return simulate(weights, self.engine.est, q.initial_investment, q.monthly_contribution, q.horizon_years,
                        q.goal_real(), paths=paths, seed=SEED)["prob_goal"]

    def _off_track(self, prof, best, goal) -> list:
        target = goal["target_chance"]
        w = best["analysis"]["weights"]
        params = compile_profile(prof)
        H, mon, init = prof.horizon_years, prof.monthly_contribution, prof.initial_investment
        max_years = int(min(60, max(H + 1, 95 - prof.age)))
        amt = init
        cards = []

        # --- single no-risk levers
        m_need = _search(lambda m: self._chance(prof, w, monthly_contribution=m), mon, max(mon * 2, 500), 250_000, target)
        if m_need is not None:
            cards.append(_card("save_more", "no_risk", "Save more each month",
                               f"${m_need:,.0f}/month instead of ${mon:,.0f} (+${m_need - mon:,.0f})",
                               {"monthly_contribution": m_need},
                               self._chance(prof, w, CHECK_PATHS, monthly_contribution=m_need)))
        y_need = _search_int(lambda y: self._chance(prof, w, horizon_years=y), H + 1, max_years, target)
        if y_need is not None:
            cards.append(_card("invest_longer", "no_risk", "Invest for longer",
                               f"{y_need} years instead of {H} (+{y_need - H})", {"horizon_years": y_need},
                               self._chance(prof, w, CHECK_PATHS, horizon_years=y_need)))
        l_need = _search(lambda x: self._chance(prof, w, initial_investment=init + x), 0, max(init, 10_000),
                         50_000_000, target)
        if l_need is not None:
            cards.append(_card("lump_sum", "no_risk", "Add a one-time amount",
                               f"+${l_need:,.0f} now (${init + l_need:,.0f} in total)",
                               {"initial_investment": init + l_need},
                               self._chance(prof, w, CHECK_PATHS, initial_investment=init + l_need)))

        # --- adjust the goal to what can be counted on
        count_on = goal["can_count_on_today"]
        if prof.goal_in_todays_dollars:
            new_goal, txt = count_on, f"${count_on:,.0f} in today's dollars instead of ${prof.goal_amount:,.0f}"
        else:
            new_goal = count_on * prof.goal_amount / prof.goal_real()
            txt = f"${new_goal:,.0f} on the statement instead of ${prof.goal_amount:,.0f}"
        new_goal = float(np.floor(new_goal / 1000) * 1000)
        goal_card = _card("adjust_goal", "goal", "Adjust the goal to what you can count on", txt,
                          {"goal_amount": new_goal}, target)

        # --- risk, only up to capacity
        risk_cards, moderate = self._more_risk(prof, params, best, amt)

        # --- suggested plan: least total "pain" mix
        plan = self._balanced(prof, w, moderate, m_need, y_need, max_years, target)

        if prof.goal_priority == "aspirational":
            order = [goal_card] + ([plan] if plan else []) + cards + risk_cards
        else:
            order = ([plan] if plan else []) + cards + risk_cards + [goal_card]
        if order:
            order[0]["recommended"] = True
        return order

    def _more_risk(self, prof, params, best, amt):
        # start from the chosen option's own level (the "Growth" option may already be above the allowed level)
        cap, s = params.capacity, max(params.risk_score, best.get("risk_level") or 0.0)
        if cap <= s + 0.25:
            why = ("Not available: your financial situation (risk capacity "
                   f"{cap:.1f}/10) is already the limit. More risk could force you to sell in a downturn.")
            return [_card("more_risk", "info", "Accept more risk", why, {}, None)], None
        cards, moderate = [], None
        base_loss = best["analysis"]["cvar95_1y"]
        down = lambda x: float(np.floor(x * 100) / 100)      # round DOWN: never show more than capacity
        for i, score in enumerate(sorted({down(min(cap, s + 1.5)), down(cap)})):
            alt = replace(prof, accept_risk_score=score)
            r = self.recommend(alt, paths=CHECK_PATHS, menu=False)
            o = r["options"][0]
            loss = o["analysis"]["cvar95_1y"]
            c = _card(f"more_risk_{i + 1}", "risk", f"Accept more risk (level {s:.1f} -> {score:.1f})",
                      f"{o['name']}: {o['analysis']['equity_share']:.0%} growth assets, volatility "
                      f"{o['analysis']['volatility']:.1%}", {"accept_risk_score": score}, o["projection"]["prob_goal"])
            c["extra_risk"] = (f"A 1-in-20 bad year would cost about ${loss * amt:,.0f} ({loss:.0%}) instead of "
                               f"${base_loss * amt:,.0f} ({base_loss:.0%}).")
            c["confirm"] = f"I understand a bad year could cost about ${loss * amt:,.0f}."
            if params.tolerance < cap:
                c["detail"] += (f". Your finances can handle this (capacity {cap:.1f}), but it is more than you said "
                                f"you're comfortable with ({min(params.tolerance, s):.1f}).")
            cards.append(c)
            if i == 0:
                moderate = (score, o["analysis"]["weights"], c["extra_risk"], c["confirm"])
        return cards, moderate

    def _balanced(self, prof, w, moderate, m_need, y_need, max_years, target):
        """Mix of small changes with the least total effort (squared, so balanced mixes win)."""
        H, mon = prof.horizon_years, prof.monthly_contribution
        m_scale = max((m_need or 10 * max(mon, 500)) - mon, 100.0)
        y_scale = max((y_need or max_years) - H, 1)
        risk_opts = [(None, w, 0.0)]
        if moderate:
            risk_opts.append((moderate[0], moderate[1], 0.5 if prof.goal_priority == "essential" else 0.3))
        best = None
        for e in sorted({0, 2, 5, 10}):
            if H + e > max_years:
                continue
            for score, wts, rpain in risk_opts:
                q = replace(prof, horizon_years=H + e)
                m = _search(lambda m: self._chance(q, wts, monthly_contribution=m), mon, max(mon * 1.5, 300),
                            250_000, target) if self._chance(q, wts) < target else mon
                if m is None:
                    continue
                pain = ((m - mon) / m_scale) ** 2 + (e / y_scale) ** 2 + rpain
                if best is None or pain < best[0]:
                    best = (pain, e, m, score, wts)
        if best is None:
            return None
        _, e, m, score, wts = best
        changes, parts = {}, []
        if m > mon:
            changes["monthly_contribution"] = m
            parts.append(f"save ${m - mon:,.0f} more per month (${m:,.0f})")
        if e:
            changes["horizon_years"] = H + e
            parts.append(f"invest {e} more years ({H + e} in total)")
        if score is not None:
            changes["accept_risk_score"] = score
            parts.append(f"accept a moderate risk step (level {score:.1f})")
        if len(changes) < 2:      # a single lever is already shown on its own card
            return None
        q = replace(prof, horizon_years=H + e)
        c = _card("suggested_plan", "plan", "Suggested plan: a few smaller changes together",
                  "; ".join(parts).capitalize(), changes,
                  self._chance(q, wts, CHECK_PATHS, monthly_contribution=m))
        if score is not None:
            c["extra_risk"], c["confirm"] = moderate[2], moderate[3]
        return c

    def _on_track(self, prof, best, goal) -> list:
        target = goal["target_chance"]
        w = best["analysis"]["weights"]
        params = compile_profile(prof)
        mon, amt = prof.monthly_contribution, prof.initial_investment
        cards = []
        # less risk, same goal (a PM flags unnecessary risk too)
        s_now = best.get("risk_level") or params.risk_score     # the goal search may already have lowered it
        if goal["chance"] >= min(0.95, target + 0.12) and s_now > 1.5:
            found = None
            for score in (s_now - 1, s_now - 2, s_now - 3):
                if score < 1:
                    break
                r = self.recommend(replace(prof, accept_risk_score=score), paths=CHECK_PATHS, menu=False)
                o = r["options"][0]
                if (o["projection"]["prob_goal"] or 0) < target:
                    break
                found = (score, o)
            if found:
                score, o = found
                saving = (best["analysis"]["cvar95_1y"] - o["analysis"]["cvar95_1y"]) * amt
                c = _card("less_risk", "risk_down", "Take less risk",
                          f"At risk level {score:.1f} ({o['name']}) the chance is still "
                          f"{o['projection']['prob_goal']:.0%}, and a bad year would cost about ${saving:,.0f} less.",
                          {"accept_risk_score": round(score, 2)}, o["projection"]["prob_goal"])
                c["recommended"] = True
                cards.append(c)
        # save less
        if mon > 0:
            lo = _search_down(lambda m: self._chance(prof, w, monthly_contribution=m), 0, mon, target)
            if lo is not None and lo < mon * 0.85:
                cards.append(_card("save_less", "no_risk", "You could save less",
                                   f"${lo:,.0f}/month would still give a {target:.0%}+ chance (now ${mon:,.0f})",
                                   {"monthly_contribution": lo},
                                   self._chance(prof, w, CHECK_PATHS, monthly_contribution=lo)))
        # aim higher
        count_on = goal["can_count_on_today"]
        if count_on > prof.goal_real() * 1.1:
            g = count_on if prof.goal_in_todays_dollars else count_on * prof.goal_amount / prof.goal_real()
            g = float(np.floor(g / 1000) * 1000)
            cards.append(_card("raise_goal", "goal", "You could aim higher",
                               f"About ${g:,.0f} is reachable with the same {target:.0%} confidence",
                               {"goal_amount": g}, target))
        return cards


# =============================================================================== session
class PlanSession:
    """One investor's planning conversation. Every method returns a UI-ready state dict.

    Flow: 3 options are shown, option 1 (recommended) is selected by default.
      choose(option_id)            switch the selected portfolio to another option
      edit(set=..., remove=...)    change weights / add any stock or ETF -> full re-analysis
      apply(card id or answers)    change risk, goal, money or time -> re-plan
      what_if(...)                 instant estimate for sliders (nothing saved)
      revert(version) / undo()     go back to any earlier version (history is never deleted)
    """

    def __init__(self, engine, profile: InvestorProfile, paths: int | None = None):
        self.engine, self.paths = engine, paths
        self.assessor = Assessor(engine)
        self.history: list[dict] = []
        rec = self.assessor.recommend(profile, paths)
        self._push(profile, rec, self._from_option(rec, 1), "Initial recommendation from your answers")

    # ------------------------------------------------------------------ accessors
    @property
    def state(self) -> dict:
        return self.history[-1]["state"]

    @property
    def profile(self) -> InvestorProfile:
        return self.history[-1]["profile"]

    @property
    def recommendation(self) -> dict:
        return self.history[-1]["rec"]

    @property
    def selected(self) -> dict:
        return self.history[-1]["sel"]

    # ------------------------------------------------------------------ actions
    def choose(self, option_id: int) -> dict:
        """Select one of the recommended options as the portfolio to work with."""
        sel = self._from_option(self.recommendation, option_id)
        return self._push(self.profile, self.recommendation, sel, f"Chose {sel['label']}")

    def edit(self, set: dict | None = None, remove: list | None = None, weights: dict | None = None,
             note: str | None = None) -> dict:
        """Edit the selected portfolio.
        set     = {ticker: weight}  pin weights (new tickers are added); others scale to fill the rest
        remove  = [tickers]         drop holdings; the rest scale up
        weights = {ticker: weight}  replace the whole allocation (normalised to 100%)
        Weights may be given in % (e.g. 10) or decimals (0.10)."""
        from .recommender import apply_overrides, normalize_weights
        cur = self.selected["weights"]
        missing = [t.upper() for t in (remove or []) if t.upper() not in cur.index]
        if missing:
            raise ValueError(f"Not in the portfolio: {', '.join(missing)}")
        if weights:
            new = normalize_weights(_as_fraction(weights))
        else:
            pins = {k.upper(): v for k, v in _as_fraction(set or {}).items()}
            new = apply_overrides(cur, pins, [t.upper() for t in (remove or [])])
        if new.empty:
            raise ValueError("The portfolio would be empty")
        self.engine.ensure_tickers(list(new.index))
        bits = []
        if weights:
            bits.append("new allocation")
        if set:
            bits.append(", ".join(f"{k.upper()} {v:.0%}" for k, v in _as_fraction(set).items()))
        if remove:
            bits.append("removed " + ", ".join(t.upper() for t in remove))
        base_label = self.selected["base"]
        sel = self._evaluate(new, f"Edited {base_label}", base=base_label, edited=True)
        return self._push(self.profile, self.recommendation, sel, note or "Edited portfolio: " + "; ".join(bits))

    def apply(self, change) -> dict:
        """change = a suggestion id (e.g. 'save_more') or a dict of answer changes."""
        if isinstance(change, str):
            card = next((c for c in self.state["suggestions"] if c["id"] == change), None)
            if card is None or not card["changes"]:
                raise ValueError(f"No applicable suggestion '{change}'")
            changes, reason = card["changes"], f"Applied: {card['title']}"
        else:
            changes = dict(change)
            reason = "Changed: " + ", ".join(f"{k} = {v}" for k, v in changes.items())
        if changes.get("__fix_limits"):
            return self.fix_limits()
        unknown = [k for k in changes if k not in InvestorProfile.__dataclass_fields__]
        if unknown:
            raise ValueError(f"Unknown answer fields: {unknown}")
        new = replace(self.profile, **changes)
        if portfolio_key(new) == portfolio_key(self.profile):
            # money, time or goal only: keep the selected portfolio (even if edited), new projections
            rec = self.assessor.reproject(self.recommendation, new, self.paths)
            sel = self._reevaluate(self.selected, new, rec)
        else:
            # risk or preferences changed: new recommendations; earlier versions stay in history
            rec = self.assessor.recommend(new, self.paths)
            sel = self._from_option(rec, 1)
            if self.selected["edited"]:
                reason += " (new recommendations for the new risk level; your edited portfolio is in the history)"
        return self._push(new, rec, sel, reason)

    def fix_limits(self) -> dict:
        """Closest portfolio to the edited one that respects every limit (keeps the user's picks
        where possible; broad core funds may be added to absorb what had to be trimmed)."""
        from .optimizer import FALLBACK_CORE, OptSpec, PortfolioProblem
        cur = self.selected["weights"]
        params = compile_profile(self.profile)
        meta = self.engine.est.meta
        ok = lambda t: t not in params.excluded_tickers and meta.at[t, "sector"] not in params.excluded_sectors
        allowed = [t for t in list(cur.index) + [t for t in FALLBACK_CORE if t not in cur.index] if ok(t)]
        prob = PortfolioProblem(self.engine.est, params, allowed)
        spec = OptSpec(objective="tracking", benchmark=cur.reindex(allowed).fillna(0),
                       vol_target=params.vol_band[1], cvar_limit=params.max_cvar)
        w = prob.solve_practical(spec, allowed)          # also enforces holdings count / min position
        if w is None:
            w = prob.solve(spec, allowed)
        if w is None:
            raise ValueError("No portfolio close to yours fits all your limits; try one of the 3 options instead.")
        w = w[w > 0.004]
        sel = self._evaluate(w / w.sum(), f"Edited {self.selected['base']} (within limits)",
                             base=self.selected["base"], edited=True)
        return self._push(self.profile, self.recommendation, sel, "Brought the edited portfolio back within your limits")

    def revert(self, version: int) -> dict:
        """Go back to any earlier version. Adds a new version, so nothing is ever lost."""
        if not 0 <= version < len(self.history):
            raise ValueError(f"No version {version}")
        h = self.history[version]
        return self._push(h["profile"], h["rec"], h["sel"],
                          f"Reverted to version {version} ({h['state']['reason']})", reuse=h)

    def undo(self) -> dict:
        """Back to the version before the current one (as a new version)."""
        return self.revert(max(0, len(self.history) - 2))

    def what_if(self, **changes) -> dict:
        """Instant estimate for sliders (monthly, years, goal, lump sum) on the SELECTED portfolio."""
        q = replace(self.profile, **changes)
        mc = simulate(self.selected["weights"], self.engine.est, q.initial_investment, q.monthly_contribution,
                      q.horizon_years, q.goal_real(), paths=SEARCH_PATHS, seed=SEED)
        portfolio_may_change = portfolio_key(q) != portfolio_key(self.profile)
        return {"chance": mc["prob_goal"], "chance_words": chance_words(mc["prob_goal"]),
                "median_end_today": mc["median_end_real"], "pessimistic_end_today": mc["p10_end_real"],
                "note": "Estimate with your current portfolio; applying may also adjust the portfolio."
                if portfolio_may_change else None}

    def history_table(self) -> list:
        """Compact list of every version, for a 'history' panel."""
        return [h["state"]["summary"] for h in self.history]

    # ------------------------------------------------------------------ internals
    def _from_option(self, rec, option_id) -> dict:
        o = next((o for o in rec["options"] if o["id"] == option_id), None)
        if o is None:
            raise ValueError(f"No option {option_id}")
        label = f"Option {option_id}: {o['name']}"
        return {"label": label, "base": label, "edited": False, "option_id": option_id,
                "weights": o["analysis"]["weights"], "analysis": o["analysis"], "projection": o["projection"],
                "suitability": o["suitability"], "name": o["name"], "description": o["description"],
                "why_for_you": o.get("why_for_you", []), "risk_level": o.get("risk_level"),
                "role": o.get("role")}

    def _evaluate(self, weights, label, base, edited, prof=None) -> dict:
        from .analytics import analyze
        from .recommender import suitability
        prof = prof or self.profile
        est = self.engine.est
        a = analyze(weights, est, prof.initial_investment, prof.fractional_shares)
        mc = simulate(a["weights"], est, prof.initial_investment, prof.monthly_contribution, prof.horizon_years,
                      prof.goal_real(), paths=self.paths)
        return {"label": label, "base": base, "edited": edited, "option_id": None, "weights": a["weights"],
                "analysis": a, "projection": mc, "suitability": suitability(a, compile_profile(prof), est),
                "name": label, "description": "Your edited version, fully re-analysed.", "why_for_you": []}

    def _reevaluate(self, sel, prof, rec) -> dict:
        if not sel["edited"]:
            return self._from_option(rec, sel["option_id"])
        return self._evaluate(sel["weights"], sel["label"], sel["base"], True, prof)

    def _push(self, prof, rec, sel, reason, reuse=None) -> dict:
        a = reuse["assessment"] if reuse else self.assessor.assess(prof, rec, sel)
        if sel["edited"] and any(c["level"] in ("fail", "warn") for c in sel["suitability"]) and not reuse:
            broken = [c["check"] for c in sel["suitability"] if c["level"] in ("fail", "warn")]
            fix = _card("fix_limits", "portfolio", "Bring your edited portfolio back within your limits",
                        "Your changes break: " + ", ".join(broken) + ". This finds the closest portfolio that keeps "
                        "your picks but respects your limits.", {"__fix_limits": True}, None)
            a = {**a, "suggestions": [fix] + a["suggestions"]}
        prev = self.history[-1]["state"] if self.history else None
        st = build_state(len(self.history), reason, prof, rec, a, sel)
        st["changes_from_previous"] = compare_states(prev, st) if prev else None
        self.history.append({"profile": prof, "rec": rec, "sel": sel, "assessment": a, "state": st})
        st["history"] = self.history_table()
        return st


def _as_fraction(d: dict) -> dict:
    d = {k: float(v) for k, v in d.items()}
    return {k: v / 100 for k, v in d.items()} if any(v > 1 for v in d.values()) else d


def build_state(version, reason, prof, rec, assessment, sel) -> dict:
    a, mc = sel["analysis"], sel["projection"]
    g = assessment["goal"]
    summary = {"version": version, "reason": reason, "portfolio": sel["label"],
               "expected_return": a["expected_return"], "volatility": a["volatility"],
               "bad_year_loss_dollars": a["cvar95_1y"] * prof.initial_investment,
               "chance": g["chance"] if g else None, "median_end_today": mc["median_end_real"],
               "monthly_contribution": prof.monthly_contribution, "horizon_years": prof.horizon_years,
               "goal_amount": prof.goal_amount}
    return {
        "version": version,
        "iteration": version,
        "reason": reason,
        "summary": summary,
        "risk": rec["risk"],
        "warnings": rec["warnings"],
        "options": [{"id": o["id"], "name": o["name"], "description": o["description"],
                     "recommended": o.get("recommended", False), "within_limits": o.get("within_limits", True),
                     "selected": (not sel["edited"] and sel["option_id"] == o["id"]),
                     "expected_return": o["analysis"]["expected_return"], "volatility": o["analysis"]["volatility"],
                     "bad_year_loss": o["analysis"]["cvar95_1y"], "fees": o["analysis"]["fee"],
                     "n_holdings": o["analysis"]["n_holdings"], "chance": o["projection"]["prob_goal"],
                     "median_end_today": o["projection"]["median_end_real"],
                     "role": o.get("role"), "risk_level": o.get("risk_level"),
                     "needs_confirmation": bool(o.get("needs_confirmation")),
                     "benchmark": _bench_view(o.get("benchmark"))} for o in rec["options"]],
        "goal_seek": {k: v for k, v in (rec.get("goal_seek") or {}).items() if k != "evaluated"} or None,
        "selected": portfolio_view(sel, prof),
        "goal": g,
        "projection": {"median_end_today": mc["median_end_real"], "pessimistic_end_today": mc["p10_end_real"],
                       "optimistic_end_today": mc["p90_end_real"], "total_contributed": mc["total_contributed"],
                       "by_year_today": {int(y): {"bad": float(r["p10"]), "typical": float(r["p50"]),
                                                  "good": float(r["p90"])} for y, r in mc["real"].iterrows()}},
        "suggestions": assessment["suggestions"],
        "inputs": {k: getattr(prof, k) for k in ("initial_investment", "monthly_contribution", "horizon_years",
                                                 "goal_amount", "goal_in_todays_dollars", "goal_priority",
                                                 "accept_risk_score")},
    }


def _bench_view(b) -> dict | None:
    if not b:
        return None
    return {k: b[k] for k in ("expected_return", "volatility", "cvar95_1y", "fee", "equity_share",
                              "prob_goal", "median_end_real")}


def portfolio_view(sel, prof) -> dict:
    """Everything the investor needs to know about the selected portfolio."""
    a = sel["analysis"]
    checks = sel["suitability"]
    return {
        "label": sel["label"], "edited": sel["edited"], "based_on": sel["base"],
        "description": sel["description"], "why_for_you": sel["why_for_you"],
        "expected_return": a["expected_return"], "expected_return_compound": a["expected_return_compound"],
        "volatility": a["volatility"], "sharpe": a["sharpe"],
        "bad_year_loss": a["cvar95_1y"], "bad_year_loss_dollars": a["cvar95_1y"] * prof.initial_investment,
        "fees": a["fee"], "yield": a["yield"], "n_holdings": a["n_holdings"],
        "effective_bets": a["effective_bets"], "stock_share": a["stock_share"],
        "asset_mix": {k: float(v) for k, v in a["asset_classes"]["weight"].items()},
        "risk_by_asset_class": {k: float(v) for k, v in a["asset_classes"]["risk"].items()},
        "sectors": {k: float(r["portfolio"]) for k, r in a["sectors"].iterrows() if r["portfolio"] > 0.005},
        "holdings": [{"ticker": t, "name": h["name"], "type": h["type"], "weight": float(h["weight"]),
                      "amount": float(h["amount"]), "expected_return": float(h["exp_return"]),
                      "volatility": float(h["volatility"]), "risk_share": float(h["risk_share"]),
                      "why": h["why"]} for t, h in a["holdings"].iterrows()],
        "stress_tests": {**a["stress_historical"], **a["stress_hypothetical"]},
        "worst_drawdown_since_2007": a["backtest"]["max_drawdown"],
        "fits_your_limits": not any(c["level"] == "fail" for c in checks),
        "checks": checks,
    }


def compare_states(prev: dict, cur: dict) -> dict:
    def g(s, *path):
        for p in path:
            s = None if s is None else s.get(p)
        return s
    rows = {
        "chance": (g(prev, "goal", "chance"), g(cur, "goal", "chance")),
        "median_end_today": (g(prev, "projection", "median_end_today"), g(cur, "projection", "median_end_today")),
        "expected_return": (g(prev, "selected", "expected_return"), g(cur, "selected", "expected_return")),
        "volatility": (g(prev, "selected", "volatility"), g(cur, "selected", "volatility")),
        "bad_year_loss_dollars": (g(prev, "selected", "bad_year_loss_dollars"),
                                  g(cur, "selected", "bad_year_loss_dollars")),
        "monthly_contribution": (g(prev, "inputs", "monthly_contribution"), g(cur, "inputs", "monthly_contribution")),
        "horizon_years": (g(prev, "inputs", "horizon_years"), g(cur, "inputs", "horizon_years")),
        "goal_amount": (g(prev, "inputs", "goal_amount"), g(cur, "inputs", "goal_amount")),
    }
    out = {k: {"before": a, "after": b} for k, (a, b) in rows.items() if a != b}
    prev_h = {h["ticker"]: h["weight"] for h in prev["selected"]["holdings"]}
    cur_h = {h["ticker"]: h["weight"] for h in cur["selected"]["holdings"]}
    moved = {t: {"before": prev_h.get(t, 0.0), "after": cur_h.get(t, 0.0)}
             for t in sorted(set(prev_h) | set(cur_h), key=lambda t: -abs(prev_h.get(t, 0) - cur_h.get(t, 0)))
             if abs(prev_h.get(t, 0) - cur_h.get(t, 0)) > 0.005}
    out["portfolio_changed"] = bool(moved) or prev["selected"]["label"] != cur["selected"]["label"]
    out["holdings_changed"] = moved
    return out


def assess_goal(engine, prof, rec) -> dict | None:
    """One-shot assessment used by Engine.recommend(plan=True)."""
    if not prof.goal_amount:
        return None
    return Assessor(engine).assess(prof, rec)


# =============================================================================== helpers
def _card(cid, kind, title, detail, changes, chance):
    return {"id": cid, "kind": kind, "title": title, "detail": detail, "changes": changes,
            "chance_after": chance, "chance_words": chance_words(chance) if chance is not None else None,
            "extra_risk": None, "confirm": None, "recommended": False}


def _search(f, lo, hi, limit, target, iters=12):
    """Smallest x in [lo, limit] with f(x) >= target (f increasing in x); rounded up to $50."""
    while f(hi) < target:
        lo, hi = hi, hi * 2
        if hi > limit:
            return None
    for _ in range(iters):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) < target else (lo, mid)
    return float(np.ceil(hi / 50) * 50)


def _search_down(f, lo, hi, target, iters=10):
    """Smallest x in [lo, hi] with f(x) >= target, given f(hi) >= target."""
    if f(lo) >= target:
        return float(lo)
    for _ in range(iters):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) < target else (lo, mid)
    return float(np.ceil(hi / 50) * 50)


def _search_int(f, lo, hi, target):
    if lo > hi or f(hi) < target:
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        lo, hi = (mid + 1, hi) if f(mid) < target else (lo, mid)
    return lo
