"""Investable universe for a US investor (USD): ~70 curated US-listed ETFs plus ~425 stocks.

ETF selection rules (what a PM desk would do):
  * one low-cost, liquid fund per exposure: no second fund on the same index (no VOO/IVV/SPY next to
    VTI, no JNK next to HYG, no GLD next to IAU, no VYM next to SCHD, no IWM next to IJR ...),
  * every major asset class a US investor needs: US/intl/EM equity, Treasuries across the curve,
    TIPS, IG and HY credit, hedged international bonds, T-bills, REITs, gold, commodities,
  * tilts: style/factor, sector and industry, thematic, single-country (Canada, Japan, UK, Germany,
    Switzerland, Australia; India, China, Taiwan, Korea, Brazil), plus diversifiers a desk would
    use (munis, MBS, EM bonds, bank loans, floating rate, preferreds, convertibles, intl REITs,
    global infrastructure, managed futures).
Stock list (all trade in USD on US exchanges, so no currency conversion and no PFIC tax issue):
  * ~310 liquid US large caps across all 11 sectors,
  * ~40 Canadian companies with NYSE listings (TSX-only names are left out on purpose),
  * ~70 international companies through US-listed ADRs (developed and emerging markets).
The engine screens stocks on quality, momentum, value, growth, income and risk before the
optimiser sees them (top 40), so a longer list widens the choice without slowing the optimiser.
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

    # ---- added 2026-12: one fund per exposure, none tracking an index already covered above
    # US size / style / factor
    "IJH":  ("iShares Core S&P Mid-Cap", "US Equity", "equity", "style", 0.0005, "Mid-size US companies"),
    "AVUV": ("Avantis US Small Cap Value", "US Equity", "equity", "style", 0.0025, "Small, cheap, profitable US companies"),
    "COWZ": ("Pacer US Cash Cows 100", "US Equity", "equity", "factor", 0.0049, "Companies with high free cash flow for their price"),
    # US industries and themes
    "SMH":  ("VanEck Semiconductor", "US Equity", "equity", "sector", 0.0035, "Industry tilt: semiconductors"),
    "IBB":  ("iShares Biotechnology", "US Equity", "equity", "sector", 0.0045, "Industry tilt: biotechnology"),
    # ICLN: most holdings are outside the US, so it counts as international
    "ICLN": ("iShares Global Clean Energy", "Intl Developed Equity", "equity", "thematic", 0.0041, "Theme: clean energy producers and equipment"),
    "PAVE": ("Global X US Infrastructure Development", "US Equity", "equity", "thematic", 0.0047, "Theme: US infrastructure building"),
    # international developed: style / factor
    "SCZ":  ("iShares MSCI EAFE Small-Cap", "Intl Developed Equity", "equity", "style", 0.0040, "Smaller companies outside the US"),
    "EFV":  ("iShares MSCI EAFE Value", "Intl Developed Equity", "equity", "style", 0.0033, "Cheaper companies outside the US"),
    "IQLT": ("iShares MSCI Intl Quality Factor", "Intl Developed Equity", "equity", "factor", 0.0030, "High-quality companies outside the US"),
    "EFAV": ("iShares MSCI EAFE Min Vol Factor", "Intl Developed Equity", "equity", "factor", 0.0020, "Lower-volatility stocks outside the US"),
    # single countries (developed)
    "EWC":  ("iShares MSCI Canada", "Intl Developed Equity", "equity", "country", 0.0050, "Country tilt: Canada (banks, energy, materials)"),
    "EWJ":  ("iShares MSCI Japan", "Intl Developed Equity", "equity", "country", 0.0050, "Country tilt: Japan"),
    "EWU":  ("iShares MSCI United Kingdom", "Intl Developed Equity", "equity", "country", 0.0050, "Country tilt: United Kingdom"),
    "EWG":  ("iShares MSCI Germany", "Intl Developed Equity", "equity", "country", 0.0050, "Country tilt: Germany"),
    "EWL":  ("iShares MSCI Switzerland", "Intl Developed Equity", "equity", "country", 0.0050, "Country tilt: Switzerland (defensive multinationals)"),
    "EWA":  ("iShares MSCI Australia", "Intl Developed Equity", "equity", "country", 0.0050, "Country tilt: Australia"),
    # emerging markets
    "EMXC": ("iShares MSCI EM ex China", "EM Equity", "equity", "core", 0.0025, "Emerging markets without China"),
    "INDA": ("iShares MSCI India", "EM Equity", "equity", "country", 0.0064, "Country tilt: India"),
    "MCHI": ("iShares MSCI China", "EM Equity", "equity", "country", 0.0059, "Country tilt: China"),
    "EWT":  ("iShares MSCI Taiwan", "EM Equity", "equity", "country", 0.0059, "Country tilt: Taiwan"),
    "EWY":  ("iShares MSCI South Korea", "EM Equity", "equity", "country", 0.0059, "Country tilt: South Korea"),
    "EWZ":  ("iShares MSCI Brazil", "EM Equity", "equity", "country", 0.0059, "Country tilt: Brazil"),
    # bonds and cash-like
    "VCSH": ("Vanguard Short-Term Corporate Bond", "IG Corporate", "defensive", "core", 0.0004, "Short corporate bonds: some extra yield, little rate risk"),
    "MBB":  ("iShares MBS", "Mortgage Bonds", "defensive", "core", 0.0004, "Government-backed mortgage bonds"),
    "MUB":  ("iShares National Muni Bond", "Municipal Bonds", "defensive", "core", 0.0005, "Municipal bonds: interest free of federal tax"),
    "FLOT": ("iShares Floating Rate Bond", "Floating Rate Bonds", "defensive", "core", 0.0015, "Floating-rate corporate bonds: income that rises with rates"),
    "BWX":  ("SPDR Bloomberg Intl Treasury (unhedged)", "Intl Bonds", "defensive", "core", 0.0035, "Foreign government bonds with currency exposure"),
    "EMB":  ("iShares JPM USD Emerging Markets Bond", "EM Bonds (credit)", "credit", "core", 0.0039, "Emerging-market government bonds in dollars"),
    "BKLN": ("Invesco Senior Loan", "Bank Loans (credit)", "credit", "core", 0.0065, "Floating-rate bank loans: income, credit risk"),
    "PFF":  ("iShares Preferred and Income Securities", "Preferred Securities (credit)", "credit", "core", 0.0046, "Preferred securities: high income, bank-heavy"),
    "CWB":  ("SPDR Bloomberg Convertible Securities", "Convertible Bonds (credit)", "credit", "core", 0.0040, "Convertible bonds: bond income with some stock upside"),
    # real assets and diversifiers
    "VNQI": ("Vanguard Global ex-US Real Estate", "Real Estate", "real_assets", "core", 0.0012, "Real estate outside the US"),
    "IGF":  ("iShares Global Infrastructure", "Infrastructure", "real_assets", "core", 0.0041, "Toll roads, airports, pipelines, utilities worldwide"),
    "DBMF": ("iMGP DBi Managed Futures Strategy", "Managed Futures", "real_assets", "core", 0.0085, "Trend-following futures: has helped in long sell-offs"),
}

# Sector ETFs map 100% to one sector (fallback when live look-through data is unavailable).
SECTOR_ETF = {
    "XLK": "technology", "XLV": "healthcare", "XLF": "financial_services", "XLE": "energy",
    "XLI": "industrials", "XLP": "consumer_defensive", "XLU": "utilities",
    "XLY": "consumer_cyclical", "XLB": "basic_materials", "XLC": "communication_services",
    "SMH": "technology", "IBB": "healthcare",
}
# Tilt funds (sector, industry, theme, single country) share one combined limit in the optimiser.
TILT_CATEGORIES = ("sector", "country", "thematic")
# Approximate US total-market sector mix (fallback only; live data from Yahoo is preferred).
BROAD_US_SECTORS_FALLBACK = {
    "technology": 0.33, "financial_services": 0.13, "healthcare": 0.10, "consumer_cyclical": 0.10,
    "communication_services": 0.09, "industrials": 0.09, "consumer_defensive": 0.05, "energy": 0.035,
    "utilities": 0.025, "realestate": 0.025, "basic_materials": 0.02,
}

STOCKS = {   # US companies (one share class each: GOOGL not GOOG, BRK-B not BRK-A)
    "technology": ["AAPL", "MSFT", "NVDA", "AVGO", "ORCL", "CRM", "AMD", "ADBE", "CSCO", "ACN", "IBM",
                   "QCOM", "TXN", "INTU", "NOW", "AMAT", "MU", "PANW", "ANET", "KLAC",
                   "ADI", "LRCX", "SNPS", "CDNS", "MRVL", "FTNT", "CRWD", "ADSK", "WDAY", "ROP", "APH",
                   "MSI", "TEL", "GLW", "HPQ", "HPE", "DELL", "NXPI", "MCHP", "ON", "MPWR", "KEYS", "IT",
                   "CTSH", "FICO", "PLTR", "UBER"],
    "communication_services": ["GOOGL", "META", "NFLX", "TMUS", "DIS", "VZ", "T", "CMCSA",
                               "CHTR", "TTWO", "OMC", "LYV", "FOXA", "RBLX", "PINS"],
    "consumer_cyclical": ["AMZN", "TSLA", "HD", "MCD", "LOW", "BKNG", "TJX", "NKE", "SBUX", "CMG", "ORLY",
                          "ABNB", "MAR", "HLT", "RCL", "ROST", "AZO", "GM", "F", "LULU", "DHI", "LEN", "YUM",
                          "DRI", "EBAY", "ULTA", "TSCO", "DECK", "GPC", "EXPE", "LVS", "DASH", "APTV"],
    "consumer_defensive": ["WMT", "COST", "PG", "KO", "PEP", "PM", "MDLZ", "CL", "MO",
                           "MNST", "KDP", "GIS", "HSY", "SYY", "KR", "TGT", "DG", "STZ", "CLX", "CHD", "KMB",
                           "ADM", "TSN", "EL"],
    "healthcare": ["LLY", "UNH", "JNJ", "ABBV", "MRK", "TMO", "ABT", "ISRG", "AMGN", "DHR", "PFE",
                   "VRTX", "BSX", "SYK", "GILD",
                   "MDT", "CVS", "CI", "ELV", "HCA", "ZTS", "BDX", "REGN", "BMY", "EW", "IDXX", "IQV", "A",
                   "RMD", "DXCM", "HUM", "MCK", "COR", "CAH", "BIIB", "MTD", "GEHC", "PODD", "VEEV", "STE"],
    "financial_services": ["BRK-B", "JPM", "V", "MA", "BAC", "WFC", "GS", "MS", "SPGI", "AXP", "BLK",
                           "SCHW", "C", "PGR", "CB",
                           "PNC", "USB", "TFC", "COF", "WTW", "AON", "AJG", "ICE", "CME", "MCO", "MET", "PRU",
                           "AIG", "TRV", "ALL", "AFL", "HIG", "BNY", "STT", "FITB", "MTB", "TROW", "AMP", "BX",
                           "KKR", "APO", "NDAQ", "MSCI", "PYPL", "IBKR", "SYF"],
    "industrials": ["GE", "CAT", "RTX", "UNP", "HON", "ETN", "DE", "LMT", "UPS", "ADP", "WM", "GD",
                    "BA", "NOC", "LHX", "TDG", "ITW", "EMR", "PH", "CMI", "PCAR", "CSX", "FDX", "ODFL", "CTAS",
                    "PAYX", "FAST", "GWW", "URI", "ROK", "AME", "OTIS", "CARR", "JCI", "TT", "PWR", "VRSK",
                    "CPRT", "RSG", "WAB", "HWM", "GEV", "DAL", "AXON"],
    "energy": ["XOM", "CVX", "COP", "EOG", "SLB", "PSX",
               "OXY", "MPC", "VLO", "WMB", "KMI", "OKE", "HAL", "BKR", "DVN", "FANG", "LNG"],
    "utilities": ["NEE", "SO", "DUK", "CEG", "AEP",
                  "D", "EXC", "SRE", "XEL", "PEG", "ED", "WEC", "PCG", "ETR", "AWK", "VST", "NRG"],
    "realestate": ["PLD", "AMT", "EQIX", "WELL", "O", "SPG",
                   "PSA", "CCI", "DLR", "VICI", "EXR", "MAA", "ESS", "IRM", "ARE", "INVH", "CBRE"],
    "basic_materials": ["LIN", "SHW", "APD", "ECL", "FCX", "NEM",
                        "NUE", "DOW", "DD", "PPG", "CTVA", "VMC", "MLM", "IFF", "CF", "IP"],
}

# Non-US companies, all traded in USD on a US exchange. region: canada | intl_dev | em.
# For a US investor Canada is international developed; it is kept separate for display and look-ups.
INTL_STOCKS = {
    "canada": {   # NYSE / Nasdaq listings of Canadian companies (TSX-only names left out)
        "financial_services": ["RY", "TD", "BMO", "BNS", "CM", "MFC", "SLF", "BN", "BAM"],
        "energy": ["ENB", "TRP", "CNQ", "SU", "CVE", "IMO", "CCJ"],
        "industrials": ["CNI", "CP", "WCN", "TRI", "TFII", "CAE", "GFL"],
        "technology": ["SHOP", "GIB", "OTEX", "CLS"],
        "basic_materials": ["NTR", "FNV", "WPM", "AEM", "KGC"],
        "communication_services": ["BCE", "TU", "RCI"],
        "consumer_cyclical": ["MGA", "QSR"],
        "utilities": ["FTS", "BEP", "BIP"],
    },
    "intl_dev": {   # ADRs and US listings of companies from Europe, Japan, Australia, Israel, Singapore
        "technology": ["ASML", "SAP", "SONY", "LOGI", "ARM", "ERIC", "NOK", "CHKP"],
        "healthcare": ["NVO", "AZN", "NVS", "SNY", "GSK", "ARGX", "PHG", "TEVA"],
        "energy": ["SHEL", "TTE", "BP", "E", "EQNR"],
        "consumer_defensive": ["UL", "DEO", "BTI"],
        "financial_services": ["HSBC", "MUFG", "SMFG", "MFG", "SAN", "BBVA", "ING", "UBS", "BCS", "LYG",
                               "NWG", "NMR"],
        "consumer_cyclical": ["TM", "HMC", "STLA", "RACE", "SE"],
        "basic_materials": ["BHP", "RIO", "CRH"],
        "communication_services": ["SPOT"],
        "utilities": ["NGG"],
    },
    "em": {   # ADRs of emerging-market companies
        "technology": ["TSM", "INFY", "WIT", "ASX", "UMC"],
        "consumer_cyclical": ["BABA", "PDD", "JD", "TCOM", "YUMC", "MELI"],
        "communication_services": ["BIDU", "NTES", "AMX"],
        "financial_services": ["HDB", "IBN", "ITUB", "NU", "KB", "BAP"],
        "basic_materials": ["VALE", "PKX"],
        "energy": ["PBR"],
        "consumer_defensive": ["FMX", "ABEV"],
    },
}
REGION_LABELS = {"us": "US", "canada": "Canada", "intl_dev": "International developed", "em": "Emerging markets"}

STOCK_SECTOR = {t: s for s, ts in STOCKS.items() for t in ts}
STOCK_REGION = {t: "us" for t in STOCK_SECTOR}
for _region, _by_sector in INTL_STOCKS.items():
    for _sec, _ts in _by_sector.items():
        for _t in _ts:
            STOCK_SECTOR[_t] = _sec
            STOCK_REGION[_t] = _region

# Values-based exclusion tags -> tickers / sectors they remove.
EXCLUSION_TAGS = {
    "fossil_fuels": {"sectors": ["energy"], "tickers": ["XLE", "DBC"]},
    "tobacco": {"sectors": [], "tickers": ["PM", "MO", "BTI"]},
    "weapons": {"sectors": [], "tickers": ["LMT", "RTX", "GD", "NOC", "LHX", "BA"]},
    "gambling_alcohol": {"sectors": [], "tickers": ["STZ", "DEO", "ABEV", "LVS"]},
}

# Per-ETF caps by category/asset class (share of total portfolio).
ETF_CAPS = {
    "core_equity": 0.70, "core_bond": 0.60, "style": 0.25, "factor": 0.25, "sector": 0.10,
    "High Yield": 0.10, "Real Estate": 0.10, "Gold": 0.10, "Commodities": 0.07, "TLT": 0.20,
    "Cash / T-Bills": 0.60,
    "EM Bonds (credit)": 0.08, "Bank Loans (credit)": 0.08, "Preferred Securities (credit)": 0.06,
    "Convertible Bonds (credit)": 0.08, "Infrastructure": 0.08, "Managed Futures": 0.08,
    "Municipal Bonds": 0.40, "Mortgage Bonds": 0.30, "Floating Rate Bonds": 0.30,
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
    if cat in TILT_CATEGORIES:                 # sector, industry, theme or single country
        return ETF_CAPS["sector"] + 0.05 * aggressiveness
    if cat in ("style", "factor"):
        return ETF_CAPS[cat] + 0.10 * aggressiveness
    return ETF_CAPS["core_equity"] if sleeve == "equity" else ETF_CAPS["core_bond"]


def all_tickers() -> list:
    return list(ETFS) + list(STOCK_SECTOR)
