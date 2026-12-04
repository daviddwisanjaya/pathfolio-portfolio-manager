"""How many goal-seeking loops are enough? Evidence for the loop count.

The planned goal-seeking step searches the risk level (between "allowed - 2" and "allowed") for the
LOWEST level whose recommended portfolio still reaches the goal with the priority's confidence.
It uses bisection: each loop halves the remaining range.

For every sample profile and two goal positions this script
  1. sets a goal that is reachable inside the range (so the search has work to do),
  2. runs bisection for 1..MAX_LOOPS loops with the real engine (full re-optimisation each loop),
  3. measures after each loop: the risk level found, how far it still is from the final answer,
     the chance of the goal at that level, and the time spent,
  4. measures the noise floor: how much the chance moves with only the Monte Carlo seed changed,
     and how much the chance moves per 0.25 risk level (the slope),
  5. checks whether chance rises steadily with risk (bisection assumes it does).

Run:  .venv/Scripts/python tests/loop_convergence.py      (about 15-25 minutes)
Writes out/loop_convergence.md
"""
from __future__ import annotations

import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from portfolio_engine.planning import PRIORITY_TARGET          # noqa: E402
from portfolio_engine.profile import InvestorProfile, compile_profile  # noqa: E402
from portfolio_engine.recommender import Engine                # noqa: E402
from portfolio_engine.simulation import simulate               # noqa: E402

MAX_LOOPS = 8
PATHS = 3000            # Monte Carlo paths per evaluation (the planner's CHECK_PATHS)
SCREEN = 1000
GOAL_POSITIONS = (1 / 3, 2 / 3)   # where in the range the answer should land
NOISE_SEEDS = 8


def main():
    t0 = time.time()
    eng = Engine(verbose=False)
    print(f"engine loaded in {time.time() - t0:.0f}s")
    rows, noise_rows, mono_rows = [], [], []

    for f in sorted((ROOT / "profiles").glob("*.json")):
        base = InvestorProfile.from_json(f)
        if not base.goal_amount:
            base = replace(base, goal_priority="important")
        base = replace(base, goal_in_todays_dollars=True)
        s0 = compile_profile(base).risk_score
        lo = max(0.5, s0 - 2.0)
        if s0 - lo < 0.75:
            print(f"{f.stem}: skipped (allowed level {s0:.2f} leaves no room to search)")
            continue
        target = PRIORITY_TARGET.get(base.goal_priority, 0.70)

        for pos in GOAL_POSITIONS:
            s_goal = lo + pos * (s0 - lo)
            seed_rec = eng.recommend(replace(base, accept_risk_score=s_goal, goal_amount=None),
                                     plan=False, paths=PATHS, screen_paths=SCREEN)
            pct = seed_rec["options"][0]["projection"]["end_real_percentiles"]
            goal = float(pct[int(round((1 - target) * 100)) - 1])
            prof = replace(base, goal_amount=goal)
            cache = {}

            def ev(s):
                s = round(s, 6)
                if s not in cache:
                    t = time.time()
                    r = eng.recommend(replace(prof, accept_risk_score=s), plan=False, paths=PATHS,
                                      screen_paths=SCREEN)
                    o = r["options"][0]
                    cache[s] = {"chance": o["projection"]["prob_goal"], "w": o["analysis"]["weights"],
                                "name": o["name"], "secs": time.time() - t}
                return cache[s]

            a, b = lo, s0
            spent = ev(b)["secs"] + ev(a)["secs"]
            trace = []
            if ev(a)["chance"] >= target:
                print(f"{f.stem} pos={pos:.2f}: goal already met at the bottom of the range")
                continue
            if ev(b)["chance"] < target:
                print(f"{f.stem} pos={pos:.2f}: goal not reachable in range")
                continue
            for k in range(1, MAX_LOOPS + 1):
                m = (a + b) / 2
                spent += ev(m)["secs"]
                if ev(m)["chance"] >= target:
                    b = m
                else:
                    a = m
                trace.append({"k": k, "answer": b, "width": b - a, "chance": ev(b)["chance"], "secs": spent})
            final = trace[-1]["answer"]
            for t in trace:
                rows.append({"profile": f.stem, "pos": pos, "target": target, **t,
                             "err": t["answer"] - final})

            # noise floor at the answer: only the Monte Carlo seed changes
            w = ev(final)["w"]
            ch = [simulate(w, eng.est, prof.initial_investment, prof.monthly_contribution, prof.horizon_years,
                           prof.goal_real(), paths=PATHS, seed=100 + i)["prob_goal"] for i in range(NOISE_SEEDS)]
            # slope: chance change per 0.25 risk level around the answer (on the grid)
            grid = np.round(np.arange(lo, s0 + 1e-9, 0.25), 6)
            gch = [ev(s)["chance"] for s in grid]
            near = int(np.argmin(np.abs(grid - final)))
            i0, i1 = max(0, near - 1), min(len(grid) - 1, near + 1)
            slope = (gch[i1] - gch[i0]) / max(1, i1 - i0)
            drops = [(grid[i], grid[i + 1], gch[i] - gch[i + 1]) for i in range(len(grid) - 1) if gch[i + 1] < gch[i] - 0.005]
            noise_rows.append({"profile": f.stem, "pos": pos, "answer": final, "noise_sd": float(np.std(ch, ddof=1)),
                               "slope": slope, "evals": len(cache)})
            mono_rows.append({"profile": f.stem, "pos": pos, "grid": list(zip(grid, gch)), "drops": drops})
            print(f"{f.stem} pos={pos:.2f}: answer {final:.3f} (range {lo:.2f}-{s0:.2f}), "
                  f"noise sd {np.std(ch, ddof=1):.3f}, slope/0.25 {slope:.3f}, {len(cache)} evals, "
                  f"{time.time() - t0:.0f}s total")

    write_report(rows, noise_rows, mono_rows, time.time() - t0)


def write_report(rows, noise_rows, mono_rows, secs):
    out = ROOT / "out" / "loop_convergence.md"
    out.parent.mkdir(exist_ok=True)
    L = ["# Goal-seeking loop count: convergence experiment", "",
         f"Cases: {len(noise_rows)} (sample profiles x goal positions). Range searched: 2 risk levels. "
         f"Monte Carlo {PATHS} paths per evaluation. Run time {secs / 60:.1f} min.", "",
         "## Per loop (averaged over cases)", "",
         "| Loops | Range left (levels) | Mean distance to final answer | Worst distance | Cases already at final answer | Mean chance minus target | Mean time (s) |",
         "|---|---|---|---|---|---|---|"]
    for k in range(1, MAX_LOOPS + 1):
        r = [x for x in rows if x["k"] == k]
        if not r:
            continue
        err = np.array([abs(x["err"]) for x in r])
        L.append(f"| {k} | {np.mean([x['width'] for x in r]):.3f} | {err.mean():.3f} | {err.max():.3f} | "
                 f"{(err < 1e-9).mean():.0%} | {np.mean([x['chance'] - x['target'] for x in r]):+.3f} | "
                 f"{np.mean([x['secs'] for x in r]):.1f} |")
    L += ["", "## Noise floor at the answer", "",
          "| Profile | Goal position | Answer (level) | Chance SD from seed alone | Chance change per 0.25 level | Engine runs |",
          "|---|---|---|---|---|---|"]
    for n in noise_rows:
        L.append(f"| {n['profile']} | {n['pos']:.2f} | {n['answer']:.3f} | {n['noise_sd']:.3f} | {n['slope']:+.3f} | {n['evals']} |")
    if noise_rows:
        sd = np.mean([n["noise_sd"] for n in noise_rows])
        sl = np.mean([abs(n["slope"]) for n in noise_rows])
        L += ["", f"Mean seed noise: {sd:.3f}. Mean chance change per 0.25 level: {sl:.3f}. "
              f"A step of 0.25 level moves the chance by about {sl / sd if sd else float('nan'):.1f}x the noise."]
    L += ["", "## Does chance rise steadily with risk? (bisection assumes it does)", ""]
    for m in mono_rows:
        d = "; ".join(f"{a:.2f}->{b:.2f}: -{x:.3f}" for a, b, x in m["drops"]) or "yes, no drops"
        L.append(f"- {m['profile']} (goal position {m['pos']:.2f}): {d}")
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
