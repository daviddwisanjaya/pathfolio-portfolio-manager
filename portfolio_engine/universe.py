"""Investable universe: curated US-listed ETFs plus a large-cap stock list.

ETF selection rules (what a PM desk would do):
  * one low-cost, liquid fund per exposure (near-duplicates such as VOO/IVV/SPY removed),
  * every major asset class a US investor needs: US/intl/EM equity, Treasuries across the curve,
    TIPS, IG and HY credit, hedged international bonds, T-bills, REITs, gold, commodities,
  * style/factor and sector funds for tilts.
Stock list: ~115 liquid US large caps spanning all 11 sectors; the engine screens them on
quality, momentum, value, growth, income and risk before the optimiser sees them.
"""

SECTORS = [
    "technology", "financial_services", "healthcare", "consumer_cyclical", "consumer_defensive",
    "communication_services", "industrials", "energy", "utilities", "realestate", "basic_materials",
]
SECTOR_LABELS = {
    "technology": "Technology", "financial_services": "Financials", "healthcare": "Healthcare",
    "consumer_cyclical": "Consumer Discretionary", "consumer_defensive": "Consumer Staples",
    "communication_services": "Communication", "industrials": "Industrials", "energy": "Energy",
    "utilities": "Utilities", "realestate": "Real Estate", "basic_materials": "Materials",
}
YAHOO_SECTOR_TO_KEY = {
    "Technology": "technology", "Financial Services": "financial_services", "Healthcare": "healthcare",
    "Consumer Cyclical": "consumer_cyclical", "Consumer Defensive": "consumer_defensive",
    "Communication Services": "communication_services", "Industrials": "industrials",
    "Energy": "energy", "Utilities": "utilities", "Real Estate": "realestate",
    "Basic Materials": "basic_materials",
}

# sleeve: equity | defensive (high-quality bonds & cash) | credit | real_assets
# category: core | style | factor | sector
ETFS = {
    # ticker: (name, asset_class, sleeve, category, fallback expense ratio, role)
    "VTI":  ("Vanguard Total Stock Market", "US Equity", "equity", "core", 0.0003, "Core US equity: the whole US market in one fund"),
    "QQQ":  ("Invesco QQQ (Nasdaq-100)", "US Equity", "equity", "style", 0.0020, "Large-cap growth / innovation tilt"),
    "VUG":  ("Vanguard Growth", "US Equity", "equity", "style", 0.0004, "US large-cap growth tilt"),
    "VTV":  ("Vanguard Value", "US Equity", "equity", "style", 0.0004, "US large-cap value tilt (cheaper companies)"),
    "IJR":  ("iShares Core S&P Small-Cap", "US Equity", "equity", "style", 0.0006, "Small-cap exposure with a profitability screen"),
    "RSP":  ("Invesco S&P 500 Equal Weight", "US Equity", "equity", "style", 0.0020, "S&P 500 without mega-cap concentration"),
    "QUAL": ("iShares MSCI USA Quality Factor", "US Equity", "equity", "factor", 0.0015, "Quality factor: high ROE, stable earnings, low debt"),
    "MTUM": ("iShares MSCI USA Momentum Factor", "US Equity", "equity", "factor", 0.0015, "Momentum factor: recent winners"),
    "USMV": ("iShares MSCI USA Min Vol Factor", "US Equity", "equity", "factor", 0.0015, "Defensive equity: lower-volatility stocks"),
    "SCHD": ("Schwab US Dividend Equity", "US Equity", "equity", "factor", 0.0006, "Dividend income from financially strong companies"),
    "VIG":  ("Vanguard Dividend Appreciation", "US Equity", "equity", "factor", 0.0005, "Companies that grow dividends every year"),
    "VEA":  ("Vanguard FTSE Developed Markets", "Intl Developed Equity", "equity", "core", 0.0003, "International diversification (Europe, Japan, etc.)"),
    "VWO":  ("Vanguard FTSE Emerging Markets", "EM Equity", "equity", "core", 0.0007, "Emerging-market growth and diversification"),
    "XLK":  ("Technology Select Sector SPDR", "US Equity", "equity", "sector", 0.0008, "Sector tilt: technology"),
    "XLV":  ("Health Care Select Sector SPDR", "US Equity", "equity", "sector", 0.0008, "Sector tilt: healthcare (defensive growth)"),
    "XLF":  ("Financial Select Sector SPDR", "US Equity", "equity", "sector", 0.0008, "Sector tilt: financials"),
    "XLE":  ("Energy Select Sector SPDR", "US Equity", "equity", "sector", 0.0008, "Sector tilt: energy (inflation sensitive)"),
    "XLI":  ("Industrial Select Sector SPDR", "US Equity", "equity", "sector", 0.0008, "Sector tilt: industrials"),
    "XLP":  ("Consumer Staples Select Sector SPDR", "US Equity", "equity", "sector", 0.0008, "Sector tilt: consumer staples (defensive)"),
    "XLU":  ("Utilities Select Sector SPDR", "US Equity", "equity", "sector", 0.0008, "Sector tilt: utilities (defensive, income)"),
    "XLY":  ("Consumer Discretionary Select Sector SPDR", "US Equity", "equity", "sector", 0.0008, "Sector tilt: consumer discretionary"),
    "XLB":  ("Materials Select Sector SPDR", "US Equity", "equity", "sector", 0.0008, "Sector tilt: materials"),
    "XLC":  ("Communication Services Select Sector SPDR", "US Equity", "equity", "sector", 0.0008, "Sector tilt: communication services"),
    "BIL":  ("SPDR 1-3 Month T-Bill", "Cash / T-Bills", "defensive", "core", 0.0014, "Cash equivalent: near-zero risk, earns short-term rates"),
    "SHY":  ("iShares 1-3 Year Treasury", "US Treasury", "defensive", "core", 0.0015, "Short Treasuries: stability with low rate risk"),
    "IEF":  ("iShares 7-10 Year Treasury", "US Treasury", "defensive", "core", 0.0015, "Intermediate Treasuries: classic crash hedge"),
    "TLT":  ("iShares 20+ Year Treasury", "US Treasury", "defensive", "core", 0.0015, "Long Treasuries: strongest recession hedge, high rate risk"),
    "BND":  ("Vanguard Total Bond Market", "Aggregate Bond", "defensive", "core", 0.0003, "Core US bonds: Treasuries + mortgages + corporates"),
    "TIP":  ("iShares TIPS Bond", "TIPS", "defensive", "core", 0.0018, "Inflation-protected Treasuries"),
    "VTIP": ("Vanguard Short-Term TIPS", "TIPS", "defensive", "core", 0.0004, "Short inflation-protected bonds: inflation hedge, low rate risk"),
    "VCIT": ("Vanguard Intermediate-Term Corporate", "IG Corporate", "defensive", "core", 0.0004, "Investment-grade corporate bonds: extra yield over Treasuries"),
    "BNDX": ("Vanguard Total Intl Bond (USD hedged)", "Intl Bonds", "defensive", "core", 0.0007, "Hedged international bonds: diversifies US rate risk"),
    "HYG":  ("iShares iBoxx High Yield Corporate", "High Yield", "credit", "core", 0.0049, "High-yield bonds: income, but equity-like in crashes"),
    "VNQ":  ("Vanguard Real Estate", "Real Estate", "real_assets", "core", 0.0013, "Real estate (REITs): income and real-asset exposure"),
    "IAU":  ("iShares Gold Trust", "Gold", "real_assets", "core", 0.0025, "Gold: crisis and inflation hedge, low equity correlation"),
    "DBC":  ("Invesco DB Commodity Index", "Commodities", "real_assets", "core", 0.0085, "Broad commodities: inflation hedge"),
}

# Sector ETFs map 100% to one sector (fallback when live look-through data is unavailable).
SECTOR_ETF = {
    "XLK": "technology", "XLV": "healthcare", "XLF": "financial_services", "XLE": "energy",
    "XLI": "industrials", "XLP": "consumer_defensive", "XLU": "utilities",
    "XLY": "consumer_cyclical", "XLB": "basic_materials", "XLC": "communication_services",
}
# Approximate US total-market sector mix (fallback only; live data from Yahoo is preferred).
BROAD_US_SECTORS_FALLBACK = {
    "technology": 0.33, "financial_services": 0.13, "healthcare": 0.10, "consumer_cyclical": 0.10,
    "communication_services": 0.09, "industrials": 0.09, "consumer_defensive": 0.05, "energy": 0.035,
    "utilities": 0.025, "realestate": 0.025, "basic_materials": 0.02,
}

STOCKS = {
    "technology": ["AAPL", "MSFT", "NVDA", "AVGO", "ORCL", "CRM", "AMD", "ADBE", "CSCO", "ACN", "IBM",
                   "QCOM", "TXN", "INTU", "NOW", "AMAT", "MU", "PANW", "ANET", "KLAC"],
    "communication_services": ["GOOGL", "META", "NFLX", "TMUS", "DIS", "VZ", "T", "CMCSA"],
    "consumer_cyclical": ["AMZN", "TSLA", "HD", "MCD", "LOW", "BKNG", "TJX", "NKE", "SBUX", "CMG", "ORLY"],
    "consumer_defensive": ["WMT", "COST", "PG", "KO", "PEP", "PM", "MDLZ", "CL", "MO"],
    "healthcare": ["LLY", "UNH", "JNJ", "ABBV", "MRK", "TMO", "ABT", "ISRG", "AMGN", "DHR", "PFE",
                   "VRTX", "BSX", "SYK", "GILD"],
    "financial_services": ["BRK-B", "JPM", "V", "MA", "BAC", "WFC", "GS", "MS", "SPGI", "AXP", "BLK",
                           "SCHW", "C", "PGR", "CB"],
    "industrials": ["GE", "CAT", "RTX", "UNP", "HON", "ETN", "DE", "LMT", "UPS", "ADP", "WM", "GD"],
    "energy": ["XOM", "CVX", "COP", "EOG", "SLB", "PSX"],
    "utilities": ["NEE", "SO", "DUK", "CEG", "AEP"],
    "realestate": ["PLD", "AMT", "EQIX", "WELL", "O", "SPG"],
    "basic_materials": ["LIN", "SHW", "APD", "ECL", "FCX", "NEM"],
}
STOCK_SECTOR = {t: s for s, ts in STOCKS.items() for t in ts}

# Values-based exclusion tags -> tickers / sectors they remove.
EXCLUSION_TAGS = {
    "fossil_fuels": {"sectors": ["energy"], "tickers": ["XLE", "DBC"]},
    "tobacco": {"sectors": [], "tickers": ["PM", "MO"]},
    "weapons": {"sectors": [], "tickers": ["LMT", "RTX", "GD"]},
    "gambling_alcohol": {"sectors": [], "tickers": []},
}

# Per-ETF caps by category/asset class (share of total portfolio).
ETF_CAPS = {
    "core_equity": 0.70, "core_bond": 0.60, "style": 0.25, "factor": 0.25, "sector": 0.10,
    "High Yield": 0.10, "Real Estate": 0.10, "Gold": 0.10, "Commodities": 0.07, "TLT": 0.20,
    "Cash / T-Bills": 0.60,
}


TOTAL_MARKET_CAPS = {"VTI": 0.85, "BND": 0.80}


def etf_cap(ticker: str, aggressiveness: float = 0.0) -> float:
    name, aclass, sleeve, cat, _, _ = ETFS[ticker]
    if ticker == "TLT":
        return ETF_CAPS["TLT"]
    if ticker in TOTAL_MARKET_CAPS:          # thousands of holdings each: concentration is not the risk
        return TOTAL_MARKET_CAPS[ticker]
    if aclass in ETF_CAPS:
        return ETF_CAPS[aclass]
    if cat == "sector":
        return ETF_CAPS["sector"] + 0.05 * aggressiveness
    if cat in ("style", "factor"):
        return ETF_CAPS[cat] + 0.10 * aggressiveness
    return ETF_CAPS["core_equity"] if sleeve == "equity" else ETF_CAPS["core_bond"]


def all_tickers() -> list:
    return list(ETFS) + list(STOCK_SECTOR)
