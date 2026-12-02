# Portfolio Recommendation Engine

A web app that turns a short questionnaire into three US stock/ETF portfolios you can compare, pick, and fine-tune. It is built for beginners, and the engine underneath is what a portfolio manager would use: optimization, stress tests and Monte Carlo projections.

---

## Demo

**Live:** https://pathfolio-portfolio-manager.vercel.app/#/

---

## What It Does

- **Questionnaire:** 20 plain-English questions in 7 steps (goal, time, money, risk, exclusions).
- **Three options:** each shows chance of reaching your goal, expected return, a bad-year loss and the asset mix.
- **Planning loop:** change risk, goal, monthly savings or time, and every number is recomputed.
- **Suggestions:** if the goal is out of reach, it shows which lever helps most (save more, wait longer, adjust the goal).
- **Safety rule:** it never recommends more risk than you can afford to lose, even if you say you can stomach it.

---

## Architecture

```
Questionnaire answers
        |
   profile.py        # risk score = min(capacity, tolerance) -> limits
        |
   estimates.py      # returns since 2007, shrunk covariance, Black-Litterman views
        |
   strategies.py  -> optimizer.py     # 9 templates, cvxpy with sector/region/fund caps
        |
   recommender.py    # menu of 3+ options, recommended one within limits
        |
   analytics.py / simulation.py       # stress tests, 10,000-path Monte Carlo
        |
   planning.py       # goal check, suggestions, what-if
        |
   webapp/           # stateless JSON API + vanilla JS UI (Vercel serverless)
```

The browser keeps the plan in localStorage and sends it with every request. The server recomputes everything from it, so there are no sessions or database. On Vercel the engine reads frozen market data from `snapshot/`.

Full method and assumptions: [docs/METHODOLOGY.md](docs/METHODOLOGY.md)

---

## Tech Stack

| Layer | Technology |
|---|---|
| Optimization | cvxpy |
| Statistics | numpy, scikit-learn |
| Market data | Yahoo Finance (yfinance, local use only) |
| API | Python standard library (`webapp/server.py`) |
| Frontend | Vanilla JavaScript, no build step |
| Hosting | Vercel (Python serverless) |

---

## Project Structure

```
portfolio_engine/   # Recommendation engine (profile, estimates, optimizer, planning)
webapp/             # Web API (server.py, stateless.py) and static UI
  static/           # HTML, CSS, JS, logos
api/index.py        # Vercel entry point
snapshot/           # Frozen market data used by the live site
profiles/           # Sample investor profiles
tests/              # API test and large sweep test
docs/               # Methodology and deploy steps
vercel.json         # Vercel config
```

---

## Disclaimer

Educational personal project, not financial advice. Projections are estimates based on historical data and assumptions, and real returns will differ.
