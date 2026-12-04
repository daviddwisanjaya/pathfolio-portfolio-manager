"""Sweep test: does the engine behave sensibly for EVERY combination of questionnaire answers?

Part A  Smoothness   - each numeric answer is swept finely; no limit may jump (no hidden cliffs)
Part B  Monotonicity - more tolerance / capacity must never produce LESS risk (20,000 random pairs)
Part C  Engine       - ~1,000 random + edge-case profiles run through the full engine; every
                       option of every menu is checked against every hard rule

Run:  .venv\\Scripts\\python tests\\sweep_test.py [--n 1000] [--workers 10]
Writes out/sweep_report.md and out/sweep_failures.json
"""
from __future__ import annotations

import os

# one math thread per worker process (set before numpy is imported, also in spawned workers)
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_v] = "1"

import argparse
import json
import random
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import replace
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from portfolio_engine.profile import KNOWLEDGE, OBJECTIVES, InvestorProfile, compile_profile  # noqa: E402
from portfolio_engine.universe import EXCLUSION_TAGS, ETFS, SECTORS, etf_cap  # noqa: E402

PARAM_KEYS = ["risk_score", "target_vol", "eq_min", "eq_max", "min_defensive", "stock_cap", "max_single_stock",
              "max_company_lookthrough", "max_real_assets", "max_credit", "max_cvar", "min_position"]


def pvec(p):
    return {"risk_score": p.risk_score, "target_vol": p.target_vol, "eq_min": p.equity_range[0],
            "eq_max": p.equity_range[1], "min_defensive": p.min_defensive, "stock_cap": p.stock_cap,
            "max_single_stock": p.max_single_stock, "max_company_lookthrough": p.max_company_lookthrough,
            "max_real_assets": p.max_real_assets, "max_credit": p.max_credit, "max_cvar": p.max_cvar,
            "min_position": p.min_position}


def random_profile(rng: random.Random, i: int) -> InvestorProfile:
    initial = float(np.exp(rng.uniform(np.log(1_000), np.log(3_000_000))))
    return InvestorProfile(
        name=f"random-{i}", age=rng.randint(18, 85), horizon_years=rng.randint(1, 45),
        initial_investment=round(initial, -2), monthly_contribution=rng.choice([0, 100, 300, 500, 1000, 2500, 5000]),
        goal_amount=None if rng.random() < 0.4 else round(initial * rng.uniform(1, 30), -3),
        income_stability=rng.choice(["stable", "variable", "unstable"]),
        share_of_savings=rng.uniform(0.05, 1.0),
        high_interest_debt=rng.choice([0.0] * 6 + [rng.uniform(0, 60_000)]),
        drawdown_reaction=rng.choice(["sell_all", "sell_some", "hold", "buy_more"]),
        max_acceptable_loss=rng.uniform(0.03, 0.60), self_rated_risk=rng.randint(1, 10),
        objective=rng.choice(OBJECTIVES), knowledge=rng.choice(KNOWLEDGE),
        exclusions=[t for t in EXCLUSION_TAGS if rng.random() < 0.15],
        exclude_tickers=rng.sample(["VTI", "BND", "NVDA", "AAPL", "QQQ", "VWO", "TLT", "IAU"], k=rng.choice([0, 0, 0, 1, 2])),
        preferred_sectors=rng.sample(SECTORS, k=rng.choice([0, 0, 1, 2])),
        employment_sector=rng.choice(SECTORS) if rng.random() < 0.3 else None,
        etf_only=rng.random() < 0.15,
        max_holdings=None if rng.random() < 0.6 else rng.randint(3, 30),
        fractional_shares=rng.random() < 0.8,
    )


def edge_profiles() -> list:
    b = InvestorProfile
    return [
        b(name="edge: 1y horizon, max growth expert", horizon_years=1, objective="max_growth", knowledge="expert",
          drawdown_reaction="buy_more", max_acceptable_loss=0.6, self_rated_risk=10),
        b(name="edge: 45y, everything maxed", age=18, horizon_years=45, objective="max_growth", knowledge="expert",
          drawdown_reaction="buy_more", max_acceptable_loss=0.6, self_rated_risk=10, share_of_savings=0.05),
        b(name="edge: everything minimum", age=85, horizon_years=1, income_stability="unstable",
          share_of_savings=1.0, high_interest_debt=1_000_000, drawdown_reaction="sell_all",
          max_acceptable_loss=0.03, self_rated_risk=1, objective="preserve"),
        b(name="edge: ETF-only + all exclusions + 3 holdings", etf_only=True, exclusions=list(EXCLUSION_TAGS),
          max_holdings=3, objective="balanced"),
        b(name="edge: expert, 3 holdings, max growth", knowledge="expert", objective="max_growth", max_holdings=3,
          horizon_years=30, drawdown_reaction="buy_more", max_acceptable_loss=0.5, self_rated_risk=10),
        b(name="edge: $1,000 no fractional shares", initial_investment=1000, fractional_shares=False,
          knowledge="expert", objective="growth"),
        b(name="edge: excludes core funds", exclude_tickers=["VTI", "BND", "VEA", "VWO", "BIL", "SHY"],
          objective="balanced"),
        b(name="edge: tiny loss tolerance, long horizon", horizon_years=40, max_acceptable_loss=0.03,
          drawdown_reaction="sell_all", self_rated_risk=1, objective="max_growth", knowledge="expert"),
        b(name="edge: works in tech, prefers tech", employment_sector="technology", preferred_sectors=["technology"],
          objective="growth", knowledge="advanced", horizon_years=25),
        b(name="edge: income, $3M, no goal", initial_investment=3_000_000, objective="income", knowledge="advanced",
          horizon_years=15, monthly_contribution=0),
        b(name="edge: 30 holdings expert balanced", max_holdings=30, knowledge="expert", objective="balanced"),
        b(name="edge: impossible goal", initial_investment=1000, monthly_contribution=0, goal_amount=10_000_000),
    ]


# ------------------------------------------------------------------------------- Part A
def part_a():
    base_rng = random.Random(1)
    sweeps = {
        "horizon_years": np.arange(1, 45.01, 0.25), "age": np.arange(18, 85.01, 0.25),
        "share_of_savings": np.arange(0.05, 1.0001, 0.005), "high_interest_debt": np.arange(0, 60_001, 100.0),
        "max_acceptable_loss": np.arange(0.03, 0.6001, 0.0025),
    }
    # A real cliff (discontinuity) does NOT shrink when the step is made 10x smaller; a steep
    # but smooth slope does. So every sweep is run at two resolutions and compared.
    def max_jumps(base, field, grid):
        out, prev = {}, None
        for v in grid:
            vec = pvec(compile_profile(replace(base, **{field: float(v)})))
            if prev is not None:
                for k in PARAM_KEYS:
                    d = abs(vec[k] - prev[k])
                    if d > out.get(k, (0, 0))[0]:
                        out[k] = (d, float(v))
            prev = vec
        return out

    worst = {k: (0.0, None) for k in PARAM_KEYS}
    cliffs = []
    for _ in range(150):
        base = random_profile(base_rng, 0)
        for field, grid in sweeps.items():
            coarse = max_jumps(base, field, grid)
            step = grid[1] - grid[0]
            for k, (d, at) in coarse.items():
                if d > worst[k][0]:
                    worst[k] = (d, f"{field} (step {step:.4g}) near {at:.3g}")
                if d > 0.002:   # zoom in 10x around the biggest jump
                    fine = max_jumps(base, field, np.linspace(at - step, at, 11))
                    if fine.get(k, (0, 0))[0] > 0.5 * d:
                        cliffs.append(f"{k} jumps {d:.3f} at {field}={at:.3g} (does not shrink with finer steps)")
    return worst, sorted(set(cliffs))


# ------------------------------------------------------------------------------- Part B
def part_b(n=20_000):
    rng = random.Random(2)
    bumps = {
        "self_rated_risk +1": lambda p: replace(p, self_rated_risk=min(10, p.self_rated_risk + 1)),
        "max loss +5pp": lambda p: replace(p, max_acceptable_loss=p.max_acceptable_loss + 0.05),
        "horizon +5y": lambda p: replace(p, horizon_years=p.horizon_years + 5),
        "smaller share of savings": lambda p: replace(p, share_of_savings=max(0.05, p.share_of_savings - 0.2)),
        "debt paid off": lambda p: replace(p, high_interest_debt=0.0),
        "knowledge +1 level": lambda p: replace(p, knowledge=KNOWLEDGE[min(3, KNOWLEDGE.index(p.knowledge) + 1)]),
    }
    check = ["risk_score", "target_vol", "eq_max", "stock_cap", "max_cvar"]
    viol = Counter()
    examples = []
    for _ in range(n):
        p = random_profile(rng, 0)
        a = pvec(compile_profile(p))
        for name, f in bumps.items():
            b = pvec(compile_profile(f(p)))
            for k in check:
                if b[k] < a[k] - 1e-9:
                    viol[(name, k)] += 1
                    if len(examples) < 10:
                        examples.append({"change": name, "param": k, "before": a[k], "after": b[k]})
            if b["min_defensive"] > a["min_defensive"] + 1e-9:
                viol[(name, "min_defensive")] += 1
    return n, viol, examples


# ------------------------------------------------------------------------------- Part C
_ENGINE = None


def _init():
    global _ENGINE
    from portfolio_engine.config import ASSUMPTIONS
    from portfolio_engine.recommender import Engine
    ASSUMPTIONS.resamples = 8          # faster sweep; production uses 20
    _ENGINE = Engine(verbose=False)


def check_profile(prof: InvestorProfile) -> dict:
    t0 = time.time()
    out = {"name": prof.name, "profile": prof.to_dict(), "violations": [], "rec_fails": [], "templates": []}
    try:
        rec = _ENGINE.recommend(prof, paths=1000, screen_paths=500, plan=False)
    except Exception as exc:
        import traceback
        out["crash"] = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-1500:]}"
        out["secs"] = time.time() - t0
        return out
    p = compile_profile(prof)
    est = _ENGINE.est
    m = est.meta
    opts = rec["options"]
    v = out["violations"]
    add = lambda o, rule, detail: v.append({"option": o["name"], "template": o["template"], "rule": rule, "detail": detail})
    if len(opts) < 3:
        v.append({"option": "-", "template": "-", "rule": "menu size", "detail": f"only {len(opts)} options"})
    if sum(o["recommended"] for o in opts) != 1:
        v.append({"option": "-", "template": "-", "rule": "recommended count", "detail": "not exactly one"})
    if not all(o.get("benchmark") for o in opts):
        v.append({"option": "-", "template": "-", "rule": "benchmark", "detail": "index benchmark line missing"})
    out["templates"] = [o["template"] for o in opts]
    base_p = p
    for o in opts:
        # side options (safer / growth) are built at their own risk level: check them against it
        lvl = o.get("risk_level")
        same = lvl is None or abs(lvl - base_p.risk_score) < 1e-9
        p = base_p if same else compile_profile(replace(prof, accept_risk_score=float(lvl)))
        a = o["analysis"]
        w = a["weights"]
        if abs(w.sum() - 1) > 1e-6 or (w < -1e-9).any():
            add(o, "weights", f"sum {w.sum():.6f}")
        if len(w) > p.max_holdings:
            add(o, "max holdings", f"{len(w)} > {p.max_holdings}")
        if w.min() < p.min_position - 0.003:
            add(o, "min position", f"{w.idxmin()} {w.min():.3%} < {p.min_position:.1%}")
        if a["stock_share"] > p.stock_cap + 0.005:
            add(o, "stock cap", f"{a['stock_share']:.1%} > {p.stock_cap:.1%}")
        bad = [t for t in w.index if t in p.excluded_tickers]
        if bad:
            add(o, "excluded ticker", ",".join(bad))
        for t, x in w.items():
            if m.at[t, "kind"] == "stock":
                if m.at[t, "sector"] in p.excluded_sectors:
                    add(o, "excluded sector", t)
                if x > p.max_single_stock + 0.005:
                    add(o, "single stock cap", f"{t} {x:.1%}")
            elif t in ETFS and x > etf_cap(t, p.aggressiveness) + 0.005:
                add(o, "fund cap", f"{t} {x:.1%} > {etf_cap(t, p.aggressiveness):.0%}")
        lo, hi = p.equity_range
        if not (lo - 0.02 <= a["equity_share"] <= hi + 0.02):
            add(o, "equity range", f"{a['equity_share']:.1%} not in {lo:.0%}-{hi:.0%}")
        if a["defensive_share"] < min(p.min_defensive, 1 - lo) - 0.02:
            add(o, "min defensive", f"{a['defensive_share']:.1%} < {p.min_defensive:.0%}")
        sl = m.loc[w.index, "sleeve"]
        if w[sl == "real_assets"].sum() > p.max_real_assets + 0.005:
            add(o, "real assets cap", f"{w[sl == 'real_assets'].sum():.1%}")
        if w[sl == "credit"].sum() > p.max_credit + 0.005:
            add(o, "credit cap", f"{w[sl == 'credit'].sum():.1%}")
        for c in o["suitability"]:
            if c["check"] in ("Sector concentration", "Hidden overlap") and c["level"] in ("warn", "fail") \
                    and o["template"] != "index_core":
                add(o, c["check"].lower(), c["detail"])
        if o["recommended"]:
            out["rec_fails"] = [f"{c['check']}: {c['detail']}" for c in o["suitability"] if c["level"] == "fail"]
            out["rec_warns"] = [c["check"] for c in o["suitability"] if c["level"] == "warn"]
            out["rec"] = {"template": o["template"], "vol": a["volatility"], "equity": a["equity_share"],
                          "stocks": a["stock_share"], "cvar": a["cvar95_1y"]}
    out["risk_score"] = base_p.risk_score
    out["secs"] = time.time() - t0
    return out


def part_c(n, workers):
    rng = random.Random(3)
    profiles = edge_profiles() + [random_profile(rng, i) for i in range(n)]
    # monotonicity at portfolio level: pairs that differ only in tolerance
    pair_base = [random_profile(rng, 10_000 + i) for i in range(60)]
    pairs = []
    for b in pair_base:
        b = replace(b, name=f"pair-lo-{b.name}", self_rated_risk=3, max_acceptable_loss=0.15, drawdown_reaction="sell_some")
        hi = replace(b, name=b.name.replace("pair-lo", "pair-hi"), self_rated_risk=8, max_acceptable_loss=0.40,
                     drawdown_reaction="buy_more")
        pairs += [b, hi]
    with Pool(workers, initializer=_init) as pool:
        results = []
        for i, r in enumerate(pool.imap_unordered(check_profile, profiles + pairs, chunksize=4), 1):
            results.append(r)
            if i % 100 == 0:
                print(f"  {i}/{len(profiles) + len(pairs)} profiles checked", flush=True)
    return results


# ------------------------------------------------------------------------------- Part D
def check_plan(prof: InvestorProfile) -> dict:
    """Goal planner: no crash; no-risk levers really reach the target; risk never above capacity."""
    from portfolio_engine.planning import PlanSession
    out = {"name": prof.name, "issues": []}
    try:
        s = PlanSession(_ENGINE, prof, paths=1000)
        st = s.state
        g = st["goal"]
        cap = compile_profile(prof).capacity
        out["status"] = "on_track" if g["on_track"] else "off_track"
        target = g["target_chance"]
        for c in st["suggestions"]:
            ch = c.get("chance_after")
            if c["kind"] in ("no_risk", "plan") and ch is not None and ch < target - 0.05:
                out["issues"].append(f"{c['id']} promises only {ch:.0%} (target {target:.0%})")
            r = c["changes"].get("accept_risk_score")
            if r is not None and r > cap + 1e-6:
                out["issues"].append(f"{c['id']} risk {r} exceeds capacity {cap:.2f}")
            if c["kind"] == "risk" and not c.get("confirm"):
                out["issues"].append(f"{c['id']} adds risk without a confirmation text")
        # iterate: apply the suggested card, check the promise roughly holds, then undo
        first = next((c for c in st["suggestions"] if c.get("recommended") and c["changes"]), None)
        if first:
            after = s.apply(first["id"])
            got = after["goal"]["chance"]
            if first.get("chance_after") is not None and got < first["chance_after"] - 0.10:
                out["issues"].append(f"applied {first['id']}: promised {first['chance_after']:.0%}, got {got:.0%}")
            back = s.undo()
            if abs((back["goal"]["chance"] or 0) - (st["goal"]["chance"] or 0)) > 1e-9:
                out["issues"].append("undo did not restore the first state")
        # editing loop: choose option 2, overweight a fund + add a stock, fix limits, revert to start
        s.choose(2 if len(s.state["options"]) > 1 else 1)
        e = s.edit(set={"QQQ": 25, "AAPL": 8})
        if not e["selected"]["edited"] or "QQQ" not in [h["ticker"] for h in e["selected"]["holdings"]]:
            out["issues"].append("edit did not apply")
        if any(c["id"] == "fix_limits" for c in e["suggestions"]):
            f = s.fix_limits()
            if not f["selected"]["fits_your_limits"]:
                out["issues"].append("fix_limits result still breaks a hard limit")
        r = s.revert(0)
        if r["selected"]["label"] != st["selected"]["label"] or len(r["history"]) != len(s.history):
            out["issues"].append("revert to version 0 failed")
    except Exception as exc:
        import traceback
        out["crash"] = f"{type(exc).__name__}: {exc} | {traceback.format_exc()[-600:]}"
    return out


def part_d(n, workers):
    rng = random.Random(4)
    profs = []
    while len(profs) < n:
        p = random_profile(rng, 20_000 + len(profs))
        if p.goal_amount:
            profs.append(replace(p, goal_in_todays_dollars=rng.random() < 0.5,
                                 goal_priority=rng.choice(["essential", "important", "aspirational"])))
    with Pool(workers, initializer=_init) as pool:
        return list(pool.imap_unordered(check_plan, profs))


# ------------------------------------------------------------------------------- report
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--plan-n", type=int, default=60)
    ap.add_argument("--only-plan", action="store_true", help="run only Part D (planning sessions)")
    args = ap.parse_args()
    t0 = time.time()
    if args.only_plan:
        d = part_d(args.plan_n, args.workers)
        bad = [x for x in d if x.get("crash") or x.get("issues")]
        print(f"{len(d)} planning sessions in {time.time() - t0:.0f}s | crashes "
              f"{sum('crash' in x for x in d)} | with issues {len(bad)}")
        for x in bad:
            print(" ", x["name"], x.get("crash", "")[:400], x.get("issues"))
        return
    lines = ["# Sweep test report", ""]

    print("Part A: smoothness ...", flush=True)
    worst, cliffs = part_a()
    lines += ["## A. Smoothness (largest change in any limit for one tiny step of an answer)", "",
              "| Limit | Largest single-step change | Where |", "|---|---|---|"]
    for k, (d, where) in worst.items():
        lines.append(f"| {k} | {d:.4f} | {where or '-'} |")
    lines += ["", f"**True cliffs (jump that stays the same size at 10x finer steps): {len(cliffs)}**", ""]
    lines += [f"* {c}" for c in cliffs[:15]] + [""]

    print("Part B: monotonicity ...", flush=True)
    n, viol, ex = part_b()
    lines += ["## B. Monotonicity (more tolerance/capacity must never mean less risk)", "",
              f"{n:,} random profiles x 6 one-answer changes = {n * 6:,} comparisons.", ""]
    if viol:
        lines += ["| Change | Limit that moved the wrong way | Count |", "|---|---|---|"]
        lines += [f"| {c} | {k} | {v} |" for (c, k), v in viol.most_common()]
        lines += ["", "Examples: " + json.dumps(ex[:5], default=float)]
    else:
        lines.append("**No violations.**")
    lines.append("")

    print(f"Part C: full engine on {args.n} random + edge profiles ({args.workers} workers) ...", flush=True)
    res = part_c(args.n, args.workers)
    main_res = res   # every run (random, edge and monotonicity pairs) is checked against the hard rules
    crashes = [r for r in main_res if "crash" in r]
    with_v = [r for r in main_res if r.get("violations")]
    rules = Counter(x["rule"] for r in main_res for x in r.get("violations", []))
    rule_tpl = Counter((x["rule"], x["template"]) for r in main_res for x in r.get("violations", []))
    rec_fail = [r for r in main_res if r.get("rec_fails")]
    secs = [r["secs"] for r in main_res]
    n_opts = sum(len(r.get("templates", [])) for r in main_res)
    tpl_count = Counter(t for r in main_res for t in r.get("templates", []))
    rec_tpl = Counter(r["rec"]["template"] for r in main_res if "rec" in r)

    lines += ["## C. Full engine", "",
              f"* Profiles: {len(main_res)} ({len(edge_profiles())} edge cases + {args.n} random + 120 tolerance pairs)",
              f"* Portfolios checked: {n_opts}",
              f"* Crashes: **{len(crashes)}**",
              f"* Profiles with any hard-rule violation: **{len(with_v)}** ({sum(rules.values())} violations)",
              f"* Recommended option failing a suitability limit: **{len(rec_fail)}**",
              f"* Time per profile: median {np.median(secs):.1f}s, max {max(secs):.1f}s (sweep settings)", ""]
    if rules:
        lines += ["| Rule | Template | Count |", "|---|---|---|"]
        lines += [f"| {r} | {t} | {c} |" for (r, t), c in rule_tpl.most_common()]
        lines.append("")
    lines += ["How often each strategy appears in menus: " + ", ".join(f"{k} {v}" for k, v in tpl_count.most_common()),
              "", "How often each strategy is recommended: " + ", ".join(f"{k} {v}" for k, v in rec_tpl.most_common()), ""]

    # recommended stock share & volatility by risk score bucket
    lines += ["### Recommended portfolio by risk score (should rise smoothly)", "",
              "| Risk score | Profiles | Avg volatility | Avg equity | Avg individual stocks |", "|---|---|---|---|---|"]
    for lo in range(1, 10):
        grp = [r for r in main_res if "rec" in r and lo <= r["risk_score"] < lo + 1]
        if grp:
            lines.append(f"| {lo}-{lo + 1} | {len(grp)} | {np.mean([g['rec']['vol'] for g in grp]):.1%} | "
                         f"{np.mean([g['rec']['equity'] for g in grp]):.0%} | {np.mean([g['rec']['stocks'] for g in grp]):.0%} |")
    lines.append("")

    # pair monotonicity at portfolio level
    byname = {r["name"]: r for r in res if r["name"].startswith("pair-")}
    worse = []
    for name, lo in byname.items():
        if not name.startswith("pair-lo") or "rec" not in lo:
            continue
        hi = byname.get(name.replace("pair-lo", "pair-hi"))
        if hi and "rec" in hi and hi["rec"]["vol"] < lo["rec"]["vol"] - 0.01:
            worse.append((name, lo["rec"]["vol"], hi["rec"]["vol"]))
    npairs = sum(1 for k in byname if k.startswith("pair-lo"))
    lines += ["### Portfolio-level monotonicity", "",
              f"{npairs} pairs identical except low vs high tolerance. Pairs where the HIGH-tolerance investor's "
              f"recommended portfolio was more than 1pp LESS volatile: **{len(worse)}**", ""]

    if crashes:
        lines += ["### Crashes", ""] + [f"* {r['name']}: `{r['crash'].splitlines()[0]}`" for r in crashes[:10]] + [""]
    if rec_fail:
        lines += ["### Recommended options failing a limit (first 10)", ""]
        lines += [f"* {r['name']} (score {r['risk_score']}): {'; '.join(r['rec_fails'])}" for r in rec_fail[:10]] + [""]
    print(f"Part D: goal planner on {args.plan_n} profiles with goals ...", flush=True)
    d = part_d(args.plan_n, args.workers)
    d_crash = [x for x in d if "crash" in x]
    d_issue = [x for x in d if x.get("issues")]
    lines += ["## D. Goal planner", "",
              f"* Profiles with a goal: {len(d)} (on track: {sum(x.get('status') == 'on_track' for x in d)}, "
              f"off track: {sum(x.get('status') == 'off_track' for x in d)})",
              f"* Crashes: **{len(d_crash)}**",
              f"* No-risk levers that miss the target, or risk suggestions above capacity: **{len(d_issue)}**", ""]
    lines += [f"* {x['name']}: {x.get('crash') or '; '.join(x['issues'])}" for x in (d_crash + d_issue)[:10]]
    lines.append("")
    lines.append(f"_Total runtime {time.time() - t0:.0f}s_")

    (ROOT / "out").mkdir(exist_ok=True)
    (ROOT / "out" / "sweep_report.md").write_text("\n".join(lines), encoding="utf-8")
    fails = [r for r in res if r.get("violations") or "crash" in r or r.get("rec_fails")]
    (ROOT / "out" / "sweep_failures.json").write_text(json.dumps(fails, indent=1, default=str))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
