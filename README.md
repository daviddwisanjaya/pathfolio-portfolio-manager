# Pathfolio Portfolio Manager

A web app that turns a 19-question questionnaire into three stock and ETF portfolios built for one investor's goal. Simple enough for beginners, with the engine a portfolio manager would build underneath: Black-Litterman returns, constrained optimization, stress tests and Monte Carlo projections. No LLM anywhere in the engine.

## Demo

**Live:** https://pathfolio-portfolio-manager.vercel.app/#/

---

## What It Does

- **Questionnaire** — 19 plain-English questions about goal, timeline, finances and risk comfort
- **Goal-seeking risk level** — finds the lowest risk that still reaches the goal; if the goal is out of reach, the More growth option takes the risk needed to reach it (or gets as close as the investor can afford), with their OK
- **Three options** — Safer, Recommended and More growth, each with its chance of reaching the goal
- **Index benchmark** — compares every option with simple low-cost index funds
- **Planning loop** — change savings, time or goal and see the impact instantly
- **Safety rule** — the recommended portfolio always stays below the risk the investor can afford
- **Values** — excludes industries or companies the investor doesn't want to own

---

## Architecture

```
Questionnaire answers
    │
    ▼
profile.py          ← risk score = min(capacity, tolerance), capped by the stated max loss
    │
    ▼
estimates.py        ← weekly returns since 2007, shrunk + crisis-blended covariance, Black-Litterman views
    │
    ▼
recommender.py      ← goal seek: 3-loop bisection, down for the lowest level that reaches the goal, or up to capacity if it can't
    │
    ├─ strategies.py → optimizer.py   (9 templates, cvxpy with sector / region / fund / company caps)
    ├─ safer option        (−1.5 levels)
    ├─ recommended option  (goal-seeking level)
    └─ growth option       (+1.5 levels, or the level the goal needs; never above capacity)
    │
    ▼
analytics.py / simulation.py   ← stress tests, block-bootstrap Monte Carlo
    │
    ▼
planning.py         ← goal check, suggestions, what-if
    │
    ▼
webapp/             ← stateless JSON API + vanilla JS UI (Vercel serverless)
```

The browser keeps the plan in localStorage (a versioned token with answers, chosen option and weights) and sends it with every request; the server validates it and recomputes every number. No sessions, no database. On Vercel the engine reads frozen market data from `snapshot/`.

**Why 3 goal-seek loops:** each loop halves the search window (2.0 → 0.24 risk levels after 3). In `out/loop_convergence.md` the gap to the target chance shrinks from +1.5 pts (1 loop) to +1.0 (3 loops) and flattens at +0.7 from 5 loops, while each loop costs ~5.6 s.

Full method and assumptions: [docs/METHODOLOGY.md](docs/METHODOLOGY.md)

---

## Investment Universe

~500 names for a US investor in USD, one fund per exposure so options never hold two funds tracking the same index.

| Group | Count | Examples |
|---|---|---|
| ETFs | 71 | VTI, BND, country funds (EWC, EWJ, INDA), factors (AVUV, QUAL), credit (EMB, BKLN), real assets (VNQI, IGF, DBMF) |
| US stocks | 316 | Large caps across all 11 sectors |
| Canada | 40 | NYSE-listed (RY, SHOP, CNQ) |
| International developed | 46 | ADRs (ASML, NVO, TM) |
| Emerging markets | 25 | ADRs (TSM, HDB, MELI) |

Canada and international names are US-listed only (no TSX-only shares: PFIC and FX issues for a US investor).

---

## Tech Stack

| Layer | Technology |
|---|---|
| Optimization | cvxpy (SCS / Clarabel) |
| Statistics | numpy, pandas, scikit-learn (Ledoit-Wolf) |
| Market data | Yahoo Finance via yfinance (local only), frozen snapshot in production |
| API | Python standard library (`webapp/server.py`), no framework |
| Frontend | Vanilla JavaScript, no build step |
| Hosting | Vercel (Python serverless) |

---

## Test Profiles

| Profile | Expected behavior |
|---|---|
| `profiles/demo_sample.json` | Balanced investor: Safer / Recommended / Growth menu, goal check with suggestions |
| `profiles/cautious_retiree.json` | Lowest risk level (0.5, ~8% equity): no room for a safer side, so an alternative strategy fills that slot; growth option needs confirmation |
| `profiles/aggressive_expert.json` | Risk ~9.2 (~89% equity): safer option at ~7.7, growth option at 10 needs confirmation |

```bash
.venv/Scripts/python -m portfolio_engine recommend --profile profiles/demo_sample.json
.venv/Scripts/python tests/test_web_api.py                                  # web API end to end
.venv/Scripts/python tests/sweep_test.py --n 300 --workers 6 --plan-n 24    # ~14 min, writes out/sweep_report.md
```

Latest sweep (432 profiles, 1,296 portfolios, 24 planning sessions): 0 crashes, 0 cliffs, 0 monotonicity violations, 0 recommended options breaking a limit.

---

## Project Structure

```
pathfolio-portfolio-manager/
├── portfolio_engine/
│   ├── config.py            # Every debatable assumption in one place
│   ├── universe.py          # ~500 tickers, sectors, regions, fund caps
│   ├── data.py              # Yahoo download + cache, fundamentals, ETF look-through
│   ├── estimates.py         # Covariance, Black-Litterman returns, stock scores
│   ├── profile.py           # Questionnaire answers -> risk score and limits
│   ├── questionnaire.py     # Questions as data
│   ├── strategies.py        # 9 portfolio templates
│   ├── optimizer.py         # cvxpy constraints
│   ├── recommender.py       # Goal seek + risk-graded menu + benchmark
│   ├── analytics.py         # Metrics, stress tests
│   ├── simulation.py        # Monte Carlo
│   ├── planning.py          # Planning session, suggestions, version history
│   └── snapshot.py          # Freeze market data for deployment
├── webapp/
│   ├── server.py            # API dispatch + local server (127.0.0.1:8765)
│   ├── stateless.py         # Token validation and recompute
│   └── static/              # index.html, app.js, quiz.js, dashboard.js, landing.js, charts.js, styles.css
├── api/index.py             # Vercel entry point
├── snapshot/                # Frozen market data used by the live site
├── profiles/                # Sample investor profiles
├── tests/                   # Web API test, sweep test, loop-convergence experiment
├── docs/                    # Methodology and deploy steps
└── vercel.json
```

---

## Run Locally

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt
.venv/Scripts/python -m webapp        # http://127.0.0.1:8765
```

---

## Disclaimer

Educational personal project, not financial advice. Projections are estimates based on historical data and assumptions, and real returns will differ.
