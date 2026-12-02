"""Command line interface.

  python -m portfolio_engine recommend --profile profiles/aggressive_growth.json --json out/aggr.json
  python -m portfolio_engine analyze   --profile profiles/balanced.json --weights "VTI=50,BND=30,NVDA=10,GLD=10"
  python -m portfolio_engine analyze   --profile profiles/balanced.json --from out/bal.json --option 1 \
                                       --set NVDA=8 --remove XLE
  python -m portfolio_engine refresh   (force a fresh download of prices and fundamentals)
"""
from __future__ import annotations

import argparse
import json
import sys

from .config import CACHE_DIR
from .profile import InvestorProfile


def parse_weights(s: str) -> dict:
    out = {}
    for part in s.replace(";", ",").split(","):
        if part.strip():
            k, v = part.split("=")
            out[k.strip().upper()] = float(v)
    if any(v > 1 for v in out.values()):  # given in percent
        out = {k: v / 100 for k, v in out.items()}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="portfolio_engine")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("recommend")
    r.add_argument("--profile", required=True)
    r.add_argument("--json")
    r.add_argument("--paths", type=int)
    r.add_argument("--detail", choices=["all", "top", "none"], default="all")
    a = sub.add_parser("analyze")
    a.add_argument("--profile", required=True)
    a.add_argument("--weights")
    a.add_argument("--from", dest="from_json", help="recommendation JSON to start from")
    a.add_argument("--option", type=int, default=1)
    a.add_argument("--set", help='pin weights, e.g. "NVDA=8,BND=20" (percent or decimals)')
    a.add_argument("--remove", help="comma-separated tickers to drop")
    a.add_argument("--json")
    sub.add_parser("refresh")
    d = sub.add_parser("demo")
    d.add_argument("--profile", default="profiles/demo_sample.json")
    d.add_argument("--options", type=int, default=3)
    pl = sub.add_parser("plan", help="interactive planning loop: recommend, see the chance, adjust, repeat")
    pl.add_argument("--profile", default="profiles/demo_sample.json")
    pl.add_argument("--save", help="write the final state as JSON")
    args = ap.parse_args(argv)

    if args.cmd == "plan":
        from .plan_cli import run_plan
        run_plan(InvestorProfile.from_json(args.profile), save=args.save)
        return

    if args.cmd == "refresh":
        for f in ("prices.pkl", "fundamentals.json", "etf_info.json"):
            (CACHE_DIR / f).unlink(missing_ok=True)
        from .estimates import build_estimates
        build_estimates()
        print("Data refreshed.")
        return

    if args.cmd == "demo":
        from .demo import run_demo
        run_demo(InvestorProfile.from_json(args.profile), detail_options=args.options)
        return

    from .recommender import Engine, apply_overrides
    from .report import print_custom, print_recommendation, save_json
    prof = InvestorProfile.from_json(args.profile)

    if args.cmd == "recommend":
        eng = Engine()
        rec = eng.recommend(prof, paths=args.paths)
        if args.detail != "none":
            print_recommendation(rec, detail=args.detail)
        if args.json:
            save_json(rec, args.json)
            print(f"\nSaved {args.json}")
        return

    # analyze / override
    base = None
    if args.from_json:
        rec = json.load(open(args.from_json))
        opt = next(o for o in rec["options"] if o["id"] == args.option)
        base = opt["analysis"]["weights"]
        label = f"Edited option {args.option} ({opt['name']})"
    if args.weights:
        weights = parse_weights(args.weights)
        label = "Your portfolio"
    elif base is not None:
        pins = parse_weights(args.set) if args.set else {}
        weights = apply_overrides(base, pins, [t.strip() for t in (args.remove or "").split(",") if t.strip()]).to_dict()
    else:
        sys.exit("Give --weights or --from")
    eng = Engine(extra=[t for t in weights])
    res = eng.analyze_custom(prof, weights, compare_to=base, label=label)
    print_custom(res, prof.to_dict())
    if args.json:
        save_json(res, args.json)
        print(f"\nSaved {args.json}")


if __name__ == "__main__":
    main()
