"""Console report and JSON export."""
from __future__ import annotations

import json
import math
from datetime import date, datetime

import numpy as np
import pandas as pd

W = 104


def _p(x, d=1):
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x * 100:.{d}f}%"


def _d(x):
    return "n/a" if x is None else f"${x:,.0f}"


def hr(ch="="):
    print(ch * W)


def print_recommendation(rec: dict, detail: str = "all"):
    r, prof = rec["risk"], rec["profile"]
    hr()
    print(f" PORTFOLIO RECOMMENDATION - {prof['name']}   (data through {rec['market']['data_through']}, "
          f"3m T-bill {_p(rec['market']['risk_free'], 2)})")
    hr()
    print(f" Objective: {prof['objective'].replace('_', ' ')} | knowledge: {prof['knowledge']} | horizon "
          f"{prof['horizon_years']}y | ${prof['initial_investment']:,.0f} + ${prof['monthly_contribution']:,.0f}/month"
          + (f" | goal ${prof['goal_amount']:,.0f} ("
             + ("today's $" if prof.get("goal_in_todays_dollars", True) else "future $") + ")"
             if prof.get("goal_amount") else ""))
    print(f" Risk capacity {r['capacity']}/10, tolerance {r['tolerance']}/10 -> risk score {r['risk_score']}/10 | "
          f"target volatility {_p(r['target_volatility'])} (band {_p(r['volatility_band'][0])}-"
          f"{_p(r['volatility_band'][1])})")
    print(f" Growth assets {_p(r['equity_range'][0], 0)}-{_p(r['equity_range'][1], 0)} | individual stocks up to "
          f"{_p(r['max_individual_stocks'], 0)} | max holdings {r['max_holdings']} | bad-year loss limit "
          f"{_p(r['max_bad_year_loss'], 0)}")
    for w in rec["warnings"]:
        print(f"  ! {w}")
    print()
    print_menu(rec["options"], prof)
    for o in rec["options"]:
        if detail == "all" or o.get("recommended"):
            print_option(o, prof)
    if rec.get("goal_plan"):
        print_goal_plan(rec["goal_plan"])
    if rec["notes"]:
        print(" Data/model notes:")
        for n in rec["notes"]:
            print(f"   - {n}")
    print(f"\n {rec['disclaimer']}")


def print_menu(options, prof):
    yrs = prof["horizon_years"]
    print(f" {'#':<3}{'Option':<38}{'Limits':>7}{'Match':>6}{'Exp ret':>9}{'Vol':>7}{'Bad yr':>8}{'Stocks':>8}"
          f"{'Hold':>6}{'Fees':>7}  {'Median in ' + str(yrs) + 'y (today $)':>24}{'P(goal)':>9}")
    hr("-")
    for o in options:
        a, m = o["analysis"], o["projection"]
        star = "*" if o.get("recommended") else " "
        lim = "ok" if o.get("within_limits", True) else "over"
        print(f" {o['id']:<2}{star}{o['name'][:37]:<38}{lim:>7}{o['match_score']:>6}{_p(a['expected_return']):>9}"
              f"{_p(a['volatility']):>7}{_p(-a['cvar95_1y'], 0):>8}{_p(a['stock_share'], 0):>8}{a['n_holdings']:>6}"
              f"{_p(a['fee'], 2):>7}  {_d(m['median_end_real']):>24}{_p(m['prob_goal'], 0) if m['prob_goal'] is not None else '-':>9}")
    print("  * = recommended. Limits: ok = within your risk band and loss limit; 'over' = shown for comparison only.")
    print("  Exp ret = expected annual return after fees. Bad yr = average loss in the worst 5% of years.\n")


def print_option(o, prof):
    a, m = o["analysis"], o["projection"]
    hr()
    tag = "  [RECOMMENDED]" if o.get("recommended") else ""
    print(f" OPTION {o['id']}: {o['name']}{tag}   match {o['match_score']}/100")
    print(f" {o['description']}")
    hr("-")
    print(f" Expected return {_p(a['expected_return'])}/yr (compound {_p(a['expected_return_compound'])}) | "
          f"volatility {_p(a['volatility'])} | Sharpe {a['sharpe']:.2f} | fees {_p(a['fee'], 2)} | yield {_p(a['yield'])}")
    print(f" Bad year (1-in-20): {_p(-a['cvar95_1y'])} (~{_d(a['cvar95_1y'] * prof['initial_investment'])}) | "
          f"chance of a losing year {_p(m['prob_loss_1y'], 0)} | typical worst drawdown over horizon "
          f"{_p(m['median_max_drawdown'], 0)}, severe {_p(m['severe_max_drawdown'], 0)}")
    print(f" {a['n_holdings']} holdings | effective bets {a['effective_bets']:.1f} | diversification ratio "
          f"{a['diversification_ratio']:.2f}")

    if o.get("why_for_you"):
        print("\n Why this fits you:")
        for line in o["why_for_you"]:
            print(f"   - {line}")

    print("\n Holdings")
    print(f"   {'Ticker':<7}{'Name':<34}{'Weight':>7}{'Amount':>10}{'Shares':>9}{'E[r]':>7}{'Vol':>7}{'Risk%':>7}  Role / why")
    for t, h in a["holdings"].iterrows():
        sh = f"{h['shares']:.2f}" if h["shares"] < 1000 else f"{h['shares']:,.0f}"
        print(f"   {t:<7}{str(h['name'])[:33]:<34}{_p(h['weight']):>7}{_d(h['amount']):>10}{sh:>9}"
              f"{_p(h['exp_return']):>7}{_p(h['volatility'], 0):>7}{_p(max(h['risk_share'], 0), 0):>7}  {str(h['why'])[:70]}")

    ac = a["asset_classes"]
    print("\n Asset classes (weight -> share of risk): " + " | ".join(
        f"{k} {_p(r['weight'], 0)}->{_p(max(r['risk'], 0), 0)}" for k, r in ac.iterrows()))
    sec = a["sectors"]
    sec = sec[sec["portfolio"] > 0.005]
    print(" Equity sectors, look-through (portfolio / of equity / market): " + " | ".join(
        f"{k} {_p(r['portfolio'], 0)}/{_p(r['of_equity'], 0)}/{_p(r['market'], 0)}" for k, r in sec.iterrows()))
    if len(a["top_companies"]):
        print(" Largest company exposures across all holdings: " + ", ".join(
            f"{k} {_p(v)}" for k, v in a["top_companies"].head(6).items()))

    bt = a["backtest"]
    print(f"\n History of today's weights ({bt['start'][:4]}-{bt['end'][:4]}): {_p(bt['cagr'])}/yr, vol {_p(bt['volatility'])},"
          f" max drawdown {_p(bt['max_drawdown'])} ({bt['drawdown_peak']} -> {bt['drawdown_trough']}, recovered in "
          f"{bt['recovery_months'] if bt['recovery_months'] is not None else 'not yet'} months), "
          f"worst 12m {_p(bt['worst_12m'])}, best 12m {_p(bt['best_12m'])}")
    print(" Crisis replay: " + " | ".join(f"{k} {_p(v, 0)}" for k, v in a["stress_historical"].items()))
    print(" Hypothetical: " + " | ".join(f"{k} {_p(v, 0)}" for k, v in a["stress_hypothetical"].items()))

    real = m["real"]
    yrs = m["years"]
    marks = sorted({y for y in [1, 3, 5, 10, 15, 20, 25, 30, 40] if y <= yrs} | {yrs})
    print(f"\n Projection, today's dollars ({len(marks)} checkpoints, {ASSUMED_PATHS} simulated paths):")
    print(f"   {'Year':>5}{'Contributed':>13}{'Pessimistic(10%)':>18}{'Median':>12}{'Optimistic(90%)':>17}")
    for y in marks:
        r = real.loc[y]
        print(f"   {y:>5}{_d(r['contributed']):>13}{_d(r['p10']):>18}{_d(r['p50']):>12}{_d(r['p90']):>17}")
    print(f"   Median compound return {_p(m['median_annual_return'])}/yr (10th-90th pct: {_p(m['p10_annual_return'])} "
          f"to {_p(m['p90_annual_return'])}); chance of ending below what you put in: {_p(m['prob_below_contributed'], 0)}")
    if m.get("prob_goal") is not None:
        req = m.get("required_return")
        print(f"   Goal ${m['goal_real']:,.0f} (today's $): {_p(m['prob_goal'], 0)} chance"
              + (f"; required return {_p(req)}/yr" if req is not None else "; not reachable with these contributions"))

    print("\n Suitability check:")
    for c in o["suitability"]:
        mark = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL", "info": "INFO"}[c["level"]]
        print(f"   [{mark}] {c['check']}: {c['detail']}")
    print()


ASSUMED_PATHS = "10,000"


def print_goal_plan(plan: dict):
    """plan = {"goal": status, "suggestions": [cards]} from planning.Assessor.assess"""
    g = plan.get("goal")
    if not g:
        return
    hr()
    print(f" GOAL: {g['label']}   priority: {g['priority']} (needs {g['target_chance']:.0%} confidence)")
    hr()
    mark = "ON TRACK" if g["on_track"] else "NOT ON TRACK"
    print(f" {mark}: {g['chance']:.0%} chance ({g['chance_words']}).  Typical outcome ${g['median_end_today']:,.0f}; "
          f"what you can count on with {g['target_chance']:.0%} confidence: ${g['can_count_on_today']:,.0f} "
          "(today's dollars)")
    if not plan["suggestions"]:
        print()
        return
    print()
    print(" " + ("Things you could change:" if not g["on_track"] else "You have room to adjust:"))
    for i, c in enumerate(plan["suggestions"], 1):
        star = "  << suggested" if c.get("recommended") else ""
        ch = f"{c['chance_after']:.0%} chance" if c.get("chance_after") is not None else ""
        print(f"  [{i}] {c['title']}{star}")
        print(f"      {c['detail']}" + (f"  ->  {ch}" if ch else ""))
        if c.get("extra_risk"):
            print(f"      extra risk: {c['extra_risk']}")
    print()


def print_custom(res: dict, prof: dict):
    o = {"id": "-", "name": res["name"], "description": "User-defined portfolio, fully re-analysed.",
         "match_score": 0, "analysis": res["analysis"], "projection": res["projection"],
         "suitability": res["suitability"], "why_for_you": []}
    hr()
    print(f" OVERRIDE ANALYSIS - verdict: {res['verdict'].upper()}")
    print_option(o, prof)
    if "comparison" in res:
        print(" Change vs the original option:")
        print(f"   {'Metric':<34}{'Yours':>14}{'Original':>14}{'Change':>14}")
        for k, v in res["comparison"].items():
            money = "value" in k
            ratio = k in ("Sharpe", "Effective bets")
            f = (lambda x: _d(x)) if money else (lambda x: f"{x:.2f}" if ratio else _p(x, 2))
            ch = (f"{v['change']:+,.0f}" if money else
                  (f"{v['change']:+.2f}" if ratio else f"{v['change'] * 100:+.2f}pp"))
            print(f"   {k:<34}{f(v['yours']):>14}{f(v['original']):>14}{ch:>14}")
    print(f"\n {res['disclaimer']}")


# ---------------------------------------------------------------- JSON
def to_jsonable(x):
    if isinstance(x, dict):
        return {str(k): to_jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [to_jsonable(v) for v in x]
    if isinstance(x, pd.DataFrame):
        return {str(i): to_jsonable(r.to_dict()) for i, r in x.iterrows()}
    if isinstance(x, pd.Series):
        return {str(k): to_jsonable(v) for k, v in x.items()}
    if isinstance(x, (np.floating, float)):
        return None if math.isnan(float(x)) else round(float(x), 6)
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (set,)):
        return sorted(x)
    if isinstance(x, (datetime, date, pd.Timestamp)):
        return str(x)
    return x


def save_json(obj, path):
    with open(path, "w") as f:
        json.dump(to_jsonable(obj), f, indent=1)
