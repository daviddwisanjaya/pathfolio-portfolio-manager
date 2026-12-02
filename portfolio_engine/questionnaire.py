"""The investor questionnaire as data, so any UI (web, mobile, CLI) can render it.

Each question maps to one InvestorProfile field. `why` is shown to the user so they
understand what the answer changes.
"""
from .universe import EXCLUSION_TAGS, SECTOR_LABELS

SECTOR_CHOICES = [(k, v) for k, v in SECTOR_LABELS.items()]

QUESTIONS = [
    # ---------------------------------------------------------------- 1. About you & your goal
    {"section": "About you & your goal", "field": "age", "type": "number",
     "text": "How old are you?",
     "why": "From about 55 onward, the risk you can afford is gradually reduced."},
    {"section": "About you & your goal", "field": "horizon_years", "type": "number",
     "text": "In how many years will you need this money?",
     "why": "The biggest driver of how much risk you can afford: stocks need time to recover from crashes."},
    {"section": "About you & your goal", "field": "initial_investment", "type": "money",
     "text": "How much are you investing today?",
     "why": "Sets the dollar amounts and, without fractional shares, how many positions are practical."},
    {"section": "About you & your goal", "field": "monthly_contribution", "type": "money",
     "text": "How much will you add each month?",
     "why": "Used in the growth projection."},
    {"section": "About you & your goal", "field": "goal_amount", "type": "money", "optional": True,
     "text": "Do you have a target amount (in today's dollars)?",
     "why": "Lets the engine estimate your chance of reaching it and what it would take."},
    {"section": "About you & your goal", "field": "goal_in_todays_dollars", "type": "choice", "optional": True,
     "text": "Is that target in today's dollars (buying power) or the amount you want to see in the account?",
     "options": [(True, "Today's dollars (what it can buy now)"), (False, "The number on the account statement")],
     "why": "With 2.5% inflation, $900k in 25 years buys what about $485k buys today, so this changes the answer a lot."},
    {"section": "About you & your goal", "field": "goal_priority", "type": "choice", "optional": True,
     "text": "How important is reaching that exact amount?",
     "options": [("essential", "I must reach it (e.g. retirement minimum, a home deposit)"),
                 ("important", "I'd really like to reach it"),
                 ("aspirational", "It's a nice-to-have target")],
     "why": "Sets how sure the plan must be (85% / 70% / 50%) and whether we adjust your plan or your goal first."},

    # ---------------------------------------------------------------- 2. Risk capacity
    {"section": "Your financial safety net (risk capacity)", "field": "income_stability", "type": "choice",
     "text": "How stable is your income?",
     "options": [("stable", "Stable (salary, pension)"), ("variable", "Variable (commission, freelance)"),
                 ("unstable", "Unstable or currently none")],
     "why": "Unstable income makes it more likely you'll need to sell during a downturn."},
    {"section": "Your financial safety net (risk capacity)", "field": "emergency_fund_months", "type": "number",
     "text": "How many months of expenses do you have in cash savings, outside this investment?",
     "why": "Without a buffer, a job loss can force you to sell at the worst time."},
    {"section": "Your financial safety net (risk capacity)", "field": "share_of_net_worth", "type": "percent",
     "text": "Roughly what share of your total wealth is this investment?",
     "why": "The more of your wealth is at stake, the less risk you can afford."},
    {"section": "Your financial safety net (risk capacity)", "field": "has_high_interest_debt", "type": "yesno",
     "text": "Do you carry high-interest debt (e.g. credit cards)?",
     "why": "Paying off ~20% interest beats any expected investment return."},

    # ---------------------------------------------------------------- 3. Risk tolerance
    {"section": "How you handle losses (risk tolerance)", "field": "drawdown_reaction", "type": "choice",
     "text": "Your portfolio falls 30% in a few months during a market crash. What do you do?",
     "options": [("sell_all", "Sell everything to stop the losses"), ("sell_some", "Sell some to reduce risk"),
                 ("hold", "Hold and wait for recovery"), ("buy_more", "Buy more while prices are low")],
     "why": "What people actually do in crashes matters more than what they expect to earn."},
    {"section": "How you handle losses (risk tolerance)", "field": "max_acceptable_loss", "type": "percent",
     "text": "What is the largest one-year loss you could live with without changing your plan?",
     "why": "Becomes a hard limit on the expected loss in a 1-in-20 bad year."},
    {"section": "How you handle losses (risk tolerance)", "field": "self_rated_risk", "type": "scale",
     "text": "On a scale of 1 (very cautious) to 10 (very adventurous), how would you rate yourself?",
     "why": "Your own sense of comfort, averaged with the two answers above."},

    # ---------------------------------------------------------------- 4. What you want
    {"section": "What you want from the portfolio", "field": "objective", "type": "choice",
     "text": "What matters most to you?",
     "options": [("preserve", "Protect what I have"), ("income", "Regular income (dividends, interest)"),
                 ("balanced", "Balance of growth and safety"), ("growth", "Long-term growth"),
                 ("max_growth", "Maximum growth, I accept big swings")],
     "why": "Decides which portfolio styles you're offered and how stocks are chosen."},
    {"section": "What you want from the portfolio", "field": "knowledge", "type": "choice",
     "text": "How would you describe your investing knowledge?",
     "options": [("beginner", "Beginner: new to investing"), ("intermediate", "Intermediate: I know funds and stocks"),
                 ("advanced", "Advanced: I follow companies and markets"),
                 ("expert", "Expert: I analyse companies myself")],
     "why": "Controls how much can go into individual stocks (beginners: index funds only) and how many holdings."},

    # ---------------------------------------------------------------- 5. Preferences
    {"section": "Your preferences", "field": "exclusions", "type": "multi", "optional": True,
     "text": "Are there industries you don't want to invest in?",
     "options": [(k, k.replace("_", " ").capitalize()) for k in EXCLUSION_TAGS],
     "why": "Removes those companies and sector funds."},
    {"section": "Your preferences", "field": "preferred_sectors", "type": "multi", "optional": True,
     "text": "Are there sectors you'd like to lean toward?",
     "options": SECTOR_CHOICES,
     "why": "Allows a larger-than-market weight in those sectors (still within diversification limits)."},
    {"section": "Your preferences", "field": "employment_sector", "type": "choice", "optional": True,
     "text": "Which sector do you work in?",
     "options": SECTOR_CHOICES,
     "why": "Your salary already depends on that sector, so the portfolio avoids doubling up on it."},
    {"section": "Your preferences", "field": "etf_only", "type": "yesno",
     "text": "Do you want funds (ETFs) only, with no individual stocks?",
     "why": "Removes individual stocks entirely."},
    {"section": "Your preferences", "field": "max_holdings", "type": "number", "optional": True,
     "text": "What's the most holdings you'd want to manage?",
     "why": "Fewer holdings are simpler to manage; the engine respects this limit."},
    {"section": "Your preferences", "field": "fractional_shares", "type": "yesno",
     "text": "Does your broker allow fractional shares?",
     "why": "Without them, small accounts can only hold a few positions."},
]


def format_answer(q: dict, value) -> str:
    if value is None or value == [] or value == "":
        return "(none)"
    t = q["type"]
    opts = dict(q.get("options", []))
    if t == "money":
        return f"${value:,.0f}"
    if t == "percent":
        return f"{value:.0%}"
    if t == "yesno":
        return "Yes" if value else "No"
    if t == "multi":
        return ", ".join(opts.get(v, v) for v in value)
    if t == "choice":
        return opts.get(value, value)
    if t == "scale":
        return f"{value} / 10"
    return f"{value:g}" if isinstance(value, (int, float)) else str(value)
