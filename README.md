# Pathfolio Portfolio Manager

A web app that turns a 19-question questionnaire into three stock and ETF portfolios built for one investor's goal. Built with the engine a portfolio manager would build underneath: market-based return estimates (Black-Litterman), rule-based portfolio building (constrained optimization), stress tests and thousands of simulated futures (Monte Carlo).

## Demo

**Live:** https://pathfolio-portfolio-manager.vercel.app/#/

---

## What It Does

- **Questionnaire** — 19 plain-English questions about goal, timeline, finances and risk comfort
- **Goal-based risk** — takes only as much risk as your goal needs. If your goal needs more risk than you're comfortable with, the *More growth* option shows it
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
profile.py          ← your risk limit: the lower of "what you can afford" and "what you're comfortable with"
    │
    ▼
estimates.py        ← market history since 2007 -> how risky each investment is, and its expected return
    │
    ▼
recommender.py      ← goal seek: finds the lowest risk level that still reaches your goal (3 search rounds)
    │
    ├─ strategies.py → optimizer.py   (9 portfolio styles, built within sector / region / fund / company caps)
    ├─ safer option        (1.5 risk levels lower)
    ├─ recommended option  (the level that reaches your goal with the least risk)
    └─ growth option       (1.5 levels higher, or the level the goal needs but never above what you can afford)
    │
    ▼
analytics.py / simulation.py   ← stress tests and 10,000 simulated futures
    │
    ▼
planning.py         ← goal check and suggestions
    │
    ▼
webapp/             ← web API + plain JavaScript UI (Vercel serverless)
```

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

## Disclaimer

Educational personal project, not financial advice. Projections are estimates based on historical data and assumptions, and real returns will differ.
