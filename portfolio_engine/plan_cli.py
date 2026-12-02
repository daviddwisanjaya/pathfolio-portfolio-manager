"""Text version of the planning loop (stand-in for the future UI).

Choosing and editing the portfolio:
  options                 show the 3 recommended options side by side
  choose <n>              work with option n
  weight T=x [T=y ...]    set a holding's weight in % (adds the stock/ETF if new); the rest rescale
  remove T [T ...]        drop holdings
  holdings                full holdings of the selected portfolio
  details                 risk breakdown, sectors, stress tests, limit checks

Changing the plan:
  <number>                apply a suggestion card (asks for confirmation if it adds risk)
  set field=value         e.g. set monthly=1500   set years=30   set goal=600000   set risk=7
  what field=value        instant estimate, nothing saved (what a slider would show)

History:
  history                 every version so far
  revert <version>        go back to any version (kept as a new version, nothing is lost)
  undo                    back to the previous version
  quit
"""
from __future__ import annotations

import sys

from .planning import PlanSession
from .profile import InvestorProfile
from .report import hr, save_json

ALIASES = {"monthly": "monthly_contribution", "years": "horizon_years", "goal": "goal_amount",
           "initial": "initial_investment", "risk": "accept_risk_score", "priority": "goal_priority",
           "loss": "max_acceptable_loss"}


def _parse(arg: str) -> dict:
    out = {}
    for part in arg.replace(",", " ").split():
        k, v = part.split("=")
        k = ALIASES.get(k.strip(), k.strip())
        if k not in InvestorProfile.__dataclass_fields__:
            raise ValueError(f"unknown field '{k}'")
        v = v.strip()
        if v.lower() in ("none", "null"):
            out[k] = None
        elif v.lower() in ("true", "false"):
            out[k] = v.lower() == "true"
        else:
            try:
                out[k] = int(v) if k in ("horizon_years", "age", "self_rated_risk", "max_holdings") else float(v)
            except ValueError:
                out[k] = v
    return out


def _pct(x):
    return "-" if x is None else f"{x:.0%}"


def show_options(st):
    print(f"\n {'#':<3}{'Option':<40}{'Return':>8}{'Risk':>7}{'Bad year':>10}{'Fees':>7}{'Goal':>7}  ")
    for o in st["options"]:
        mark = ">" if o["selected"] else " "
        tag = " (recommended)" if o["recommended"] else ("" if o["within_limits"] else " (over your limits)")
        print(f" {mark}{o['id']:<2}{(o['name'] + tag)[:39]:<40}{o['expected_return']:>8.1%}{o['volatility']:>7.1%}"
              f"{-o['bad_year_loss']:>10.0%}{o['fees']:>7.2%}{_pct(o['chance']):>7}")


def show(st: dict):
    hr()
    print(f" VERSION {st['version']}: {st['reason']}")
    hr()
    if st["version"] == 0:
        print(" Your 3 options:")
        show_options(st)
        print()
    s = st["selected"]
    mix = ", ".join(f"{k} {v:.0%}" for k, v in sorted(s["asset_mix"].items(), key=lambda x: -x[1]))
    print(f" Selected: {s['label']}  ({s['n_holdings']} holdings, fees {s['fees']:.2%})"
          + ("" if s["fits_your_limits"] else "   !! breaks one of your limits (see 'details')"))
    print(f"   Mix: {mix}")
    print(f"   Expected return {s['expected_return']:.1%}/yr | volatility {s['volatility']:.1%} | "
          f"bad year (1-in-20) about -${s['bad_year_loss_dollars']:,.0f} | worst fall since 2007 "
          f"{s['worst_drawdown_since_2007']:.0%}")
    pj, inp = st["projection"], st["inputs"]
    print(f" Plan: ${inp['initial_investment']:,.0f} now + ${inp['monthly_contribution']:,.0f}/month for "
          f"{inp['horizon_years']} years -> typical ${pj['median_end_today']:,.0f} "
          f"(bad case ${pj['pessimistic_end_today']:,.0f}, good case ${pj['optimistic_end_today']:,.0f}) today's $")
    g = st["goal"]
    if g:
        status = "ON TRACK" if g["on_track"] else "NOT ON TRACK"
        bar = "#" * int(round(g["chance"] * 20)) + "." * (20 - int(round(g["chance"] * 20)))
        print(f"\n GOAL {g['label']}  [{bar}] {g['chance']:.0%} - {g['chance_words']}  ({status}; "
              f"needs {g['target_chance']:.0%}, {g['priority']})")
    ch = st.get("changes_from_previous")
    if ch:
        bits = []
        for k, v in ch.items():
            if k in ("portfolio_changed", "holdings_changed"):
                continue
            b, a = v["before"], v["after"]
            if not isinstance(b, (int, float)) or not isinstance(a, (int, float)):
                continue
            if k == "chance":
                bits.append(f"chance {b:.0%} -> {a:.0%}")
            elif k in ("expected_return", "volatility"):
                bits.append(f"{k.replace('_', ' ')} {b:.1%} -> {a:.1%}")
            else:
                bits.append(f"{k.replace('_', ' ')} {b:,.0f} -> {a:,.0f}")
        moved = ch.get("holdings_changed") or {}
        if moved:
            bits.append("holdings: " + ", ".join(f"{t} {v['before']:.0%}->{v['after']:.0%}" for t, v in list(moved.items())[:6]))
        print(" Since last version: " + (" | ".join(bits) if bits else "no change"))
    fails = [c for c in s["checks"] if c["level"] in ("fail", "warn")]
    for c in fails[:4]:
        print(f"  ! {c['check']}: {c['detail']}")
    if st["suggestions"]:
        print("\n " + ("What you could change:" if g and not g["on_track"] else "Room to adjust:"))
        for i, c in enumerate(st["suggestions"], 1):
            star = "   << suggested" if c.get("recommended") else ""
            chance = f"  ->  {c['chance_after']:.0%} chance" if c.get("chance_after") is not None else ""
            print(f"  [{i}] {c['title']}{star}\n      {c['detail']}{chance}")
            if c.get("extra_risk"):
                print(f"      extra risk: {c['extra_risk']}")
    print("\n Commands: options | choose n | weight T=% | remove T | holdings | details | <card #> | set ... | "
          "what ... | history | revert n | undo | quit")


def show_details(st):
    s = st["selected"]
    print(f"   Sharpe {s['sharpe']:.2f} | yield {s['yield']:.1%} | effective independent bets {s['effective_bets']:.1f} | "
          f"individual stocks {s['stock_share']:.0%}")
    print("   Risk comes from: " + ", ".join(f"{k} {max(v, 0):.0%}" for k, v in
                                           sorted(s["risk_by_asset_class"].items(), key=lambda x: -x[1])))
    print("   Sectors: " + ", ".join(f"{k} {v:.0%}" for k, v in sorted(s["sectors"].items(), key=lambda x: -x[1])))
    print("   Stress tests: " + " | ".join(f"{k} {v:.0%}" for k, v in s["stress_tests"].items()))
    for c in s["checks"]:
        print(f"   [{c['level'].upper():4}] {c['check']}: {c['detail']}")


def show_history(st):
    print(f"   {'v':<3}{'What changed':<58}{'Return':>7}{'Risk':>7}{'Goal':>6}{'Typical end':>13}")
    for h in st["history"]:
        print(f"   {h['version']:<3}{h['reason'][:57]:<58}{h['expected_return']:>7.1%}{h['volatility']:>7.1%}"
              f"{_pct(h['chance']):>6}{h['median_end_today']:>13,.0f}")


def run_plan(prof: InvestorProfile, save: str | None = None, inp=None):
    from .recommender import Engine
    inp = inp or sys.stdin
    print(" Building your recommendation (live data) ...")
    s = PlanSession(Engine(verbose=False), prof)
    show(s.state)
    while True:
        print("> ", end="", flush=True)
        line = inp.readline()
        if not line:
            break
        cmd = line.strip()
        print(cmd)
        parts = cmd.split()
        try:
            if not parts:
                continue
            head = parts[0].lower()
            if head in ("q", "quit", "exit"):
                break
            elif head == "undo":
                show(s.undo())
            elif head == "options":
                show_options(s.state)
            elif head == "choose":
                show(s.choose(int(parts[1])))
            elif head == "weight":
                pins = {k.upper(): float(v) for k, v in (p.split("=") for p in parts[1:])}
                print("   Re-analysing ...")
                show(s.edit(set=pins))
            elif head == "remove":
                show(s.edit(remove=parts[1:]))
            elif head == "holdings":
                for h in s.state["selected"]["holdings"]:
                    print(f"   {h['ticker']:<6} {h['weight']:6.1%}  ${h['amount']:>10,.0f}  {h['why'][:70]}")
            elif head == "details":
                show_details(s.state)
            elif head == "history":
                show_history(s.state)
            elif head == "revert":
                show(s.revert(int(parts[1])))
            elif cmd.isdigit():
                c = s.state["suggestions"][int(cmd) - 1]
                if c["id"] == "fix_limits":
                    print("   Re-optimising ...")
                    show(s.fix_limits())
                    continue
                if not c["changes"]:
                    print("   This one is information only.")
                    continue
                if c.get("confirm"):
                    print(f"   Confirm: \"{c['confirm']}\"  (yes/no) ", end="", flush=True)
                    ans = inp.readline().strip().lower()
                    print(ans)
                    if ans not in ("y", "yes"):
                        print("   Not applied.")
                        continue
                print("   Re-running ...")
                show(s.apply(c["id"]))
            elif head == "set":
                print("   Re-running ...")
                show(s.apply(_parse(cmd[4:])))
            elif head == "what":
                r = s.what_if(**_parse(cmd[5:]))
                print(f"   -> {r['chance']:.0%} chance ({r['chance_words']}), typical ${r['median_end_today']:,.0f}"
                      + (f"  [{r['note']}]" if r["note"] else ""))
            else:
                print("   Unknown command.")
        except Exception as exc:
            print(f"   Error: {exc}")
    if save:
        save_json(s.state, save)
        print(f" Saved {save}")
    return s
