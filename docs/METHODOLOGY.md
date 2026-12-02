# Portfolio Recommendation Engine (US markets)

A rules-and-optimization engine (no LLM) that turns an investor profile into a menu of 4–6
genuinely different portfolios. Each one comes with expected return, risk, bad-year loss, stress
tests, a 10,000-path projection of how the money grows, and a suitability check. Any portfolio
the user edits is fully re-analysed.

Live data comes from Yahoo Finance (prices since 2007, fundamentals, ETF holdings/sectors/fees,
Treasury yields), cached in `data_cache/` so it also works offline.

## Quick start

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt

# recommendation (prints the menu + every option, saves JSON for an app/UI)
.venv\Scripts\python -m portfolio_engine recommend --profile profiles/balanced_beginner.json --json out/bal.json

# only the recommended option in detail
.venv\Scripts\python -m portfolio_engine recommend --profile profiles/aggressive_expert.json --detail top

# override: start from option 1, pin NVDA at 8%, drop XLE -> full re-analysis + comparison
.venv\Scripts\python -m portfolio_engine analyze --profile profiles/aggressive_expert.json --from out/aggr.json --option 1 --set NVDA=8 --remove XLE

# fully custom portfolio, any US ticker (fetched on demand)
.venv\Scripts\python -m portfolio_engine analyze --profile profiles/balanced_beginner.json --weights "VOO=50,PLTR=10,BND=30,GLD=10"

# interactive planning loop: recommend -> chance -> suggestions -> apply / what-if / undo
.venv\Scripts\python -m portfolio_engine plan --profile profiles/demo_sample.json

# force fresh data
.venv\Scripts\python -m portfolio_engine refresh
```

Example profiles are in `profiles/`, and example outputs (text + JSON) are in `out/`.

## How it works

```
profile.json ─► profile.py ──────────────► constraints (risk score, sleeves, stock cap, sector bands, ...)
                                                    │
Yahoo Finance ─► data.py ─► estimates.py ─► μ, Σ, scenarios, stock scores, look-through
                                                    │
                            strategies.py ─► 9 construction templates ─► optimizer.py (cvxpy)
                                                    │
                            recommender.py ─► fit score + diversity selection ─► 4–6 options
                                                    │
                            analytics.py + simulation.py ─► metrics, stress, Monte Carlo
                                                    │
                            report.py ─► console report / JSON
```

### 1. Profile → risk score → constraints (`profile.py`)
* **Capacity** (horizon, income stability, emergency fund, share of net worth, debt, age) and
  **tolerance** (reaction to a crash, maximum acceptable 1-year loss, self-rating) are scored
  1–10. **Risk score = min(capacity, tolerance)**. An aggressive objective never overrides a low
  capacity; the conflict is explained instead.
* **Risk need** is checked after simulation. If the goal is unlikely, the engine says how much
  more to contribute rather than adding risk.
* The score sets the target volatility, the growth-asset range, the minimum in high-quality
  bonds and cash, and the bad-year loss limit.
* **Knowledge × objective × risk** sets how much can go into individual stocks:
  * a beginner, or anyone with risk below 4, gets 0% (ETFs only);
  * an expert with `max_growth` gets up to ~80%.
* Preferences:
  * values exclusions (fossil fuels, tobacco, weapons) and excluded tickers;
  * preferred sectors;
  * **employment sector** (human capital: a tech worker is underweighted in tech);
  * ETF-only;
  * max holdings and fractional shares.

### 2. Capital market assumptions (`estimates.py`)
* Weekly total returns since 2007 cover the 2008 crisis. Young funds and stocks are
  **backfilled** from long-history factor proxies, so every asset "lives through" 2008.
* **Risk model:** exponentially weighted (3-year half-life) Ledoit-Wolf shrunk correlations,
  **blended 25% with crisis-period correlations** (diversification shrinks in crashes).
* **Expected returns — Black-Litterman,** never historical averages:
  * equilibrium returns implied by a global reference portfolio,
  * \+ bond views from **live yields** (Treasuries from the live curve, credit from fund yields
    minus expected default losses),
  * \+ valuation views (non-US vs US equity; configurable),
  * \+ stock-selection alphas (Grinold: IC × residual vol × score).
* **Stock scores**, cross-sectional z-scores (value and quality are sector-neutral):
  * **quality**: ROE, margins, leverage;
  * **momentum**: 12-1 month, risk-adjusted;
  * **value**: forward earnings yield;
  * **growth**: revenue and earnings;
  * **income**: dividend yield;
  * **low risk**: volatility and beta.

### 3. Construction templates (`strategies.py`) and optimizer (`optimizer.py`)

| Template | Idea | Offered to |
|---|---|---|
| Simple Index Core | VTI/VEA/VWO + bond core at your risk level: the benchmark | everyone |
| Optimized Multi-Asset | BL max-return at target vol, Michaud-resampled | everyone |
| Hierarchical Diversified | Hierarchical Risk Parity (no return forecasts) | everyone |
| All-Weather Risk Budget | risk budgets across growth / rates / inflation assets | non-max-growth |
| Tail-Risk Managed | max return with bad-year loss 25% below the index core | cautious / loss-averse |
| Defensive Low-Volatility | minimum variance for the required equity share | score ≤ 6, preserve/income |
| Income Focus | yield-tilted, dividend ETFs + dividend stocks | income/balanced/preserve |
| Core + Quality Stocks | index core + minority sleeve of top-ranked stocks | stock cap ≥ 10% |
| High-Conviction Growth | 60–80% momentum + growth + quality leaders + growth ETFs | growth/max-growth, score ≥ 6.5 |

Constraints enforced on every portfolio:
* long-only, fully invested;
* per-fund and per-stock caps;
* equity / defensive / credit / real-asset sleeves;
* broad-core anchor for non-aggressive profiles;
* EM ≤ 15%, non-US ≤ 45% of equity, ≥ 10% international;
* sector ETFs ≤ 20%;
* **look-through sector bands vs the market**: the sectors held inside ETFs are counted, so
  QQQ + XLK + NVDA is seen as one tech bet;
* **look-through single-company caps** (ETF top-10 holdings + direct stocks);
* max holdings and minimum position size: greedy elimination that always keeps a feasible
  portfolio and swaps in broad core funds when dropping a small tilt would break a constraint.

### 4. Choosing the menu (`recommender.py`)
Fit = expected return − (risk aversion ÷ 2) × variance + objective affinity + goal probability −
penalties (outside the risk band, above the loss limit, too complex for a beginner). Options are
picked greedily for fit **and** low overlap with each other. The index core is always included
as the benchmark, and the best fit is marked recommended.

### 5. Analytics and projection (`analytics.py`, `simulation.py`)
* **Forward metrics:** expected return (arithmetic and compound), volatility, Sharpe,
  CVaR95 / VaR95, fees, yield.
* **Risk decomposition:** risk contribution by holding and asset class, effective bets,
  diversification ratio.
* **Look-through:** sector exposure and largest company exposures.
* **History:** backtest of today's weights (with a hindsight-bias warning for stock picks).
* **Stress tests:** 6 real crises plus 4 hypothetical factor scenarios.
* **Monte Carlo:** 10,000 paths built by block bootstrap of the portfolio's own history,
  re-centred on forward expectations, with monthly contributions and inflation. Reports
  percentiles per year (nominal and in today's dollars), P(goal), P(ending below contributions),
  bad-year loss and drawdown distribution.

### 6. Planning session (`planning.py`, try it with `plan_cli.py`)
The portfolio is chosen for the person's risk; the plan around it (saving, time, goal) is what
gets adjusted to reach a goal. Risk is adjusted last, only up to the investor's risk capacity, and
only with explicit consent.

**Goal priority** (a questionnaire answer) sets the confidence required and what is suggested first:

| Priority | Confidence needed | If off track, lead with |
|---|---|---|
| Essential (must reach) | 85% | suggested plan (saving + time, risk discouraged), single levers; goal change last |
| Important | 70% | suggested plan (may include a moderate risk step), single levers; goal change last |
| Aspirational | 50% | "what you can count on" (adjust the goal), then the plan and levers |

**Suggestion cards** (each is applicable with one click and shows the chance afterwards):

| Card | When | Extra risk |
|---|---|---|
| Suggested plan: the mix of smaller changes with the least total effort | off track | none, or a moderate step (with confirmation) |
| Save more each month / invest longer / add a lump sum | off track | none |
| Accept more risk (two steps, never above capacity) | off track, capacity allows | bad-year loss in $, needs confirmation |
| "Not available" explanation | off track, capacity is the limit | n/a |
| Adjust the goal to what you can count on | off track | none |
| Take less risk / save less / aim higher | comfortably on track | lower or none |

**The loop:** `PlanSession` provides the following calls:

| Call | What it does |
|---|---|
| `PlanSession(engine, profile)` | 3 options (recommended + alternative + index benchmark); option 1 selected |
| `choose(n)` | Work with option n |
| `edit(set={T: %}, remove=[T], weights={...})` | Change weights or add any US stock/ETF (fetched on demand); full re-analysis: risk, return, chance, limit checks |
| `fix_limits()` | Closest portfolio to the user's edit that respects every limit (offered as a card when edits break limits) |
| `apply(card_id or {answer: value})` | Change risk, goal, money or time. Money/time/goal keep the selected (even edited) portfolio; risk/preference changes produce new options |
| `what_if(...)` | Instant estimate, about 0.05s, for sliders |
| `revert(version)` / `undo()` | Back to any earlier version. Added as a new version, so history is never lost |
| `state["history"]` | Every version with its return, risk, chance and typical outcome |

What `apply` re-runs depends on what changed:
* Money, time or goal changes reuse the same portfolios and recompute projections (seconds).
* Risk or preference changes rebuild the portfolios, and the results are cached.

Every round returns a JSON-ready state: recommended portfolio, alternatives, goal status in words,
projection, suggestion cards and a before/after comparison with the previous round.

```powershell
.venv\Scripts\python -m portfolio_engine plan --profile profiles/demo_sample.json
```

The goal can be stated in today's dollars (buying power) or as the amount on the statement
(`goal_in_todays_dollars`). Simulations always compare in today's dollars.

## Assumptions worth reviewing
Everything debatable is in `portfolio_engine/config.py`: market Sharpe ratio, valuation views
(international > US by 1.0–1.5%/yr), credit losses, stress blend, inflation 2.5%, resample count.
The universe (36 ETFs, ~115 large caps) is in `universe.py`.

## Known limitations
* Yahoo Finance is unofficial, so expect occasional rate limits. The cache plus retry logic
  covers short outages. For a product, swap `data.py` for a paid feed (Tiingo, EODHD, Polygon)
  and a survivorship-bias-free history.
* Stocks are today's large caps (survivorship bias in backtests). The engine labels backtests
  accordingly and relies on forward estimates for ranking.
* ETF look-through for single companies uses top-10 holdings, so it is a lower bound.
* No taxes, account types (taxable vs IRA/401k) or existing holdings yet.

*Model output for personal research, not investment advice.*
