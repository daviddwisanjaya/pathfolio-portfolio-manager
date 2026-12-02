"""Walk-through of the whole engine for one investor: questions -> scoring -> limits -> menu."""
from __future__ import annotations

from .profile import InvestorProfile, compile_profile
from .questionnaire import QUESTIONS, format_answer
from .report import hr, print_goal_plan, print_menu, print_option
from .universe import EXCLUSION_TAGS, SECTOR_LABELS


def run_demo(prof: InvestorProfile, detail_options: int = 3, paths: int | None = None):
    from .recommender import Engine

    hr()
    print(f" STEP 1 - QUESTIONNAIRE  (sample answers for: {prof.name})")
    hr()
    section = None
    for i, q in enumerate(QUESTIONS, 1):
        if q["section"] != section:
            section = q["section"]
            print(f"\n [{section}]")
        ans = format_answer(q, getattr(prof, q["field"]))
        print(f"  Q{i:<2} {q['text']}")
        print(f"       -> {ans}")
        print(f"          why we ask: {q['why']}")

    p = compile_profile(prof)
    b = p.breakdown
    print()
    hr()
    print(" STEP 2 - HOW THE ANSWERS WERE SCORED")
    hr()
    print(" Risk capacity: can you AFFORD losses?")
    for k, v in b["capacity"].items():
        print(f"   {k:<46}{v:+6.1f}")
    print(f"   {'= capacity (capped 1-10)':<46}{p.capacity:6.2f}")
    print("\n Risk tolerance: can you STOMACH losses? (average of three answers)")
    for k, v in b["tolerance"].items():
        print(f"   {k:<46}{v:6.1f}")
    print(f"   {'= tolerance':<46}{p.tolerance:6.2f}")
    limiting = "tolerance" if p.tolerance < p.capacity else "capacity"
    print(f"\n FINAL RISK SCORE = lower of the two = {p.risk_score:.2f} / 10   (limited by your {limiting})")
    if b.get("objective_cap") is not None and b["objective_cap"] < min(p.capacity, p.tolerance):
        print(f"   (lowered to {b['objective_cap']} because your objective is {prof.objective})")
    if b.get("loss_cap") is not None:
        print(f"   (lowered to {b['loss_cap']:.2f} by your maximum acceptable loss of {prof.max_acceptable_loss:.0%})")

    print("\n What this score and your preferences mean for the portfolio:")
    lo, hi = p.vol_band
    print(f"   Target volatility          {p.target_vol:.1%} (acceptable range {lo:.1%}-{hi:.1%})")
    print(f"   Growth assets (stocks)     {p.equity_range[0]:.0%}-{p.equity_range[1]:.0%}")
    print(f"   High-quality bonds & cash  at least {p.min_defensive:.0%}")
    print(f"   Individual stocks          up to {p.stock_cap:.0%}  (knowledge '{prof.knowledge}' x objective "
          f"'{prof.objective}' x risk score)")
    print(f"   Largest single stock       {p.max_single_stock:.1%}   | same company across all funds: "
          f"{p.max_company_lookthrough:.1%}")
    print(f"   Holdings                   at most {p.max_holdings}, each at least {p.min_position:.1%}")
    print(f"   Bad-year loss limit        {p.max_cvar:.0%} (expected loss in a 1-in-20 bad year)")
    for sec, adj in p.sector_overrides.items():
        print(f"   Sector {SECTOR_LABELS.get(sec, sec):<20}{'allowed above market by +' if adj > 0 else 'held below the normal limit by '}"
              f"{abs(adj):.0%}")
    for tag in prof.exclusions:
        what = EXCLUSION_TAGS.get(tag, {})
        print(f"   Excluded: {tag.replace('_', ' ')} -> {', '.join(what.get('tickers', []) + what.get('sectors', []))}")
    for w in p.warnings:
        print(f"   ! {w}")

    print()
    hr()
    print(" STEP 3 - BUILDING THE PORTFOLIOS (live market data)")
    hr()
    eng = Engine(verbose=True)
    rec = eng.recommend(prof, paths=paths)
    print(f"\n Market today: 3-month T-bill {rec['market']['risk_free']:.2%}, 10-year Treasury "
          f"{rec['market']['treasury_yields'].get('10y', 0):.2%}; data through {rec['market']['data_through']}")
    for w in rec["warnings"][len(p.warnings):]:
        print(f"   ! {w}")
    print()
    print_menu(rec["options"], rec["profile"])

    if rec.get("goal_plan"):
        hr()
        print(" STEP 4 - GOAL CHECK: can this plan reach the goal, and what would?")
        print_goal_plan(rec["goal_plan"])

    hr()
    print(f" STEP 5 - THE TOP {detail_options} OPTIONS IN DETAIL")
    for o in rec["options"][:detail_options]:
        print_option(o, rec["profile"])
    print(f" {rec['disclaimer']}")
    return rec
