"""The web API (shared by the local server and the Vercel function) and the local web server.

    .venv/Scripts/python -m webapp            -> http://127.0.0.1:8765

  GET  /api/status, /api/questionnaire
  POST /api/match    {text, kind}             typed industries / companies
  POST /api/plan     {answers}                questionnaire -> 3 options (slow: builds portfolios)
  POST /api/choose   {token, option_id, confirmed}   confirmed=true needed for an option above your risk level
  POST /api/apply    {token, changes}
  POST /api/what_if  {token, changes}         instant estimate
Every plan response carries a new `token`; the browser keeps it, so the server stores nothing.
"""
from __future__ import annotations

import json
import math
import threading
import traceback
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from portfolio_engine.planning import portfolio_view
from portfolio_engine.questionnaire import QUESTIONS
from portfolio_engine.report import to_jsonable

from . import stateless

STATIC = Path(__file__).parent / "static"

# ------------------------------------------------------------------ questionnaire layout
# 20 questions in 7 short steps. Beginner wording lives here (the engine keeps its own text for the CLI).
# "Is the goal in today's dollars?" and "fractional shares?" are not asked: both keep their default (True).
STEPS = [
    ("timeline", "Your timeline", ["age", "horizon_years", "initial_investment", "monthly_contribution"]),
    ("goal", "Your goal", ["goal_amount", "goal_priority"]),
    ("safety", "Your safety net", ["income_stability", "emergency_fund_months", "share_of_net_worth",
                                   "has_high_interest_debt"]),
    ("comfort", "Your risk comfort", ["drawdown_reaction", "max_acceptable_loss", "self_rated_risk"]),
    ("priorities", "Your priorities", ["objective", "knowledge"]),
    ("values", "Your values", ["exclusions", "preferred_sectors", "employment_sector"]),
    ("preferences", "Your preferences", ["etf_only", "max_holdings"]),
]

# Per field: simpler text / options for the web UI, plus input hints. Percent values are fractions.
UI = {
    "age": {"text": "How old are you?", "min": 18, "max": 100, "unit": "years", "placeholder": "32"},
    "horizon_years": {"text": "In how many years will you need this money?", "min": 1, "max": 60, "unit": "years",
                      "quick": [5, 10, 20, 30], "placeholder": "25"},
    "initial_investment": {"text": "How much are you investing today?", "min": 100, "max": 100_000_000,
                           "quick": [1000, 10000, 50000, 100000], "placeholder": "40,000"},
    "monthly_contribution": {"text": "How much will you add each month?", "min": 0, "max": 1_000_000,
                             "quick": [0, 250, 500, 1000], "placeholder": "800"},
    "goal_amount": {"text": "Do you have a target amount?", "min": 1000, "max": 1_000_000_000,
                    "quick": [100000, 500000, 1000000], "placeholder": "900,000", "skip_label": "No target"},
    "goal_priority": {"text": "How important is reaching it?",
                      "options": [("essential", "I must reach it"), ("important", "I'd really like to"),
                                  ("aspirational", "Nice to have")]},
    "income_stability": {"text": "How steady is your income?",
                         "options": [("stable", "Steady"), ("variable", "It varies"), ("unstable", "Unsteady or none")]},
    "emergency_fund_months": {"text": "How many months of expenses do you have saved in cash?", "min": 0, "max": 60,
                              "unit": "months", "quick": [0, 3, 6, 12], "placeholder": "6"},
    "share_of_net_worth": {"text": "How much of everything you own is this money?", "min": 0.05, "max": 1.0,
                           "step": 0.05, "default": 0.5, "low": "A small part", "high": "Almost all"},
    "has_high_interest_debt": {"text": "Do you have credit card or other high-interest debt?"},
    "drawdown_reaction": {"text": "Your investments drop 30% in a few months. What do you do?",
                          "options": [("sell_all", "Sell everything"), ("sell_some", "Sell some"),
                                      ("hold", "Wait it out"), ("buy_more", "Buy more")]},
    "max_acceptable_loss": {"text": "What's the biggest one-year drop you could live with?", "min": 0.05, "max": 0.5,
                            "step": 0.05, "default": 0.2, "negative": True, "low": "Small dips", "high": "Big swings"},
    "self_rated_risk": {"text": "How adventurous are you with money?", "low": "Cautious", "high": "Adventurous"},
    "objective": {"text": "What matters most to you?",
                  "options": [("preserve", "Protect what I have"), ("income", "Steady income"),
                              ("balanced", "Growth and safety"), ("growth", "Long-term growth"),
                              ("max_growth", "Maximum growth")]},
    "knowledge": {"text": "How much do you know about investing?",
                  "options": [("beginner", "I'm new"), ("intermediate", "Some experience"),
                              ("advanced", "Experienced"), ("expert", "Expert")]},
    "exclusions": {"text": "Any industries you want to avoid?", "skip_label": "None", "typed": "exclude",
                   "options": [("fossil_fuels", "Fossil fuels"), ("tobacco", "Tobacco"), ("weapons", "Weapons"),
                               ("gambling_alcohol", "Gambling & alcohol")],
                   "typed_placeholder": "Something else? e.g. banks, Tesla"},
    "preferred_sectors": {"text": "Any sectors you'd like more of?", "skip_label": "None", "typed": "prefer",
                          "typed_placeholder": "Something else? e.g. chips, clean energy"},
    "employment_sector": {"text": "Which industry do you work in?", "skip_label": "Other"},
    "etf_only": {"text": "What would you like to own?", "type": "choice",
                 "options": [(True, "Only funds (simpler)"), (False, "Funds and individual stocks")]},
    "max_holdings": {"text": "How many investments do you want to manage at most?", "min": 3, "max": 60,
                     "quick": [5, 10, 15, 25], "placeholder": "12", "skip_label": "No limit"},
}
UI_KEYS = {"text", "options", "type"}


def questionnaire_payload() -> dict:
    by_field = {q["field"]: q for q in QUESTIONS}
    steps, n = [], 0
    for key, title, fields in STEPS:
        qs = []
        for f in fields:
            base, ui = by_field[f], UI.get(f, {})
            opts = ui.get("options", base.get("options", []))
            qs.append({"field": f, "type": ui.get("type", base["type"]), "text": ui.get("text", base["text"]),
                       "optional": base.get("optional", False),
                       "options": [{"value": v, "label": lbl} for v, lbl in opts],
                       "hints": {k: v for k, v in ui.items() if k not in UI_KEYS}})
        n += len(qs)
        steps.append({"key": key, "title": title, "questions": qs})
    return {"steps": steps, "total_questions": n}


# ------------------------------------------------------------------ typed industries / companies
TAG_WORDS = {
    "fossil_fuels": ["fossil fuels", "fossil", "oil", "gas", "oil and gas", "coal", "petroleum", "drilling", "pipelines"],
    "tobacco": ["tobacco", "cigarettes", "cigarette", "smoking", "nicotine", "vaping"],
    "weapons": ["weapons", "weapon", "defense", "defence", "guns", "firearms", "arms", "military", "ammunition"],
    "gambling_alcohol": ["gambling", "casino", "casinos", "betting", "alcohol", "beer", "liquor", "wine", "spirits"],
}
SECTOR_WORDS = {
    "technology": ["technology", "tech", "software", "semiconductors", "semiconductor", "chips", "computers",
                   "artificial intelligence", "cloud", "hardware"],
    "financial_services": ["financials", "finance", "financial", "banks", "banking", "bank", "insurance", "insurers",
                           "fintech", "credit cards", "payments", "asset management"],
    "healthcare": ["healthcare", "health care", "health", "pharma", "pharmaceuticals", "drugs", "biotech",
                   "biotechnology", "medical", "hospitals", "medicine"],
    "consumer_cyclical": ["consumer discretionary", "retail", "cars", "autos", "automotive", "electric vehicles",
                          "restaurants", "travel", "hotels", "luxury", "ecommerce", "e-commerce", "shopping"],
    "consumer_defensive": ["consumer staples", "staples", "food", "groceries", "supermarkets", "beverages", "drinks",
                           "household products"],
    "communication_services": ["communication", "communications", "media", "telecom", "telecommunications",
                               "social media", "entertainment", "streaming", "internet", "advertising"],
    "industrials": ["industrials", "industrial", "manufacturing", "airlines", "aerospace", "transport",
                    "transportation", "railroads", "logistics", "machinery", "construction"],
    "energy": ["energy"],
    "utilities": ["utilities", "utility", "electricity", "power", "water", "clean energy", "renewables",
                  "renewable energy", "solar", "wind"],
    "realestate": ["real estate", "property", "properties", "reits", "reit", "housing"],
    "basic_materials": ["materials", "basic materials", "mining", "chemicals", "metals", "steel"],
}
# Sub-industries: fine for leaning toward a sector, but too narrow to exclude a whole sector for.
NARROW_WORDS = {"software", "semiconductors", "semiconductor", "chips", "computers", "artificial intelligence", "cloud",
                "hardware", "insurance", "insurers", "fintech", "credit cards", "payments", "asset management", "drugs",
                "biotech", "biotechnology", "hospitals", "medicine", "cars", "autos", "automotive", "electric vehicles",
                "restaurants", "travel", "hotels", "luxury", "ecommerce", "e-commerce", "shopping", "food",
                "groceries", "supermarkets", "beverages", "drinks", "household products", "social media",
                "entertainment", "streaming", "internet", "advertising", "airlines", "aerospace", "transport",
                "transportation", "railroads", "logistics", "machinery", "construction", "electricity", "power",
                "water", "clean energy", "renewables", "renewable energy", "solar", "wind", "housing", "mining",
                "chemicals", "metals", "steel"}
SHORT_WORDS = {"ai": ("sector", "technology"), "it": ("sector", "technology"), "ev": ("sector", "consumer_cyclical"),
               "evs": ("sector", "consumer_cyclical")}
_STOP = {"inc", "corp", "corporation", "co", "company", "the", "plc", "ltd", "holdings", "group", "class", "a", "b",
         "and", "&", "com", "incorporated"}


def _company_vocab() -> dict:
    """lower-case company names / first names / tickers -> ticker (individual stocks only)."""
    from portfolio_engine.universe import STOCK_SECTOR
    out = {}
    meta = APP.engine.est.meta if APP and APP.engine else None
    for t in STOCK_SECTOR:
        name = str(meta.at[t, "name"]) if meta is not None and t in meta.index else ""
        words = [w for w in name.lower().replace(",", " ").replace(".", " ").split() if w not in _STOP]
        if words:
            out[" ".join(words)] = t
            if len(words[0]) >= 4:
                out.setdefault(words[0], t)
    return out


def _company_name(t: str) -> str:
    meta = APP.engine.est.meta if APP and APP.engine else None
    if meta is not None and t in meta.index:
        n = str(meta.at[t, "name"]).split(",")[0]
        for suffix in (" Inc.", " Corporation", " Inc", " Corp.", " Company"):
            n = n.replace(suffix, "")
        return n.strip()
    return t


def match_terms(text: str, kind: str) -> dict:
    """Free text -> exclusion tags / sectors / companies. Small typos are tolerated (fuzzy match); anything
    that can't be matched with confidence is ignored and reported back."""
    import difflib
    import re
    from portfolio_engine.universe import SECTOR_LABELS, STOCK_SECTOR
    terms = [t.strip().lower() for t in re.split(r",|;|/|\band\b|\bor\b|\n", text or "") if t.strip()]
    vocab = {}                                       # phrase -> (type, value)
    if kind == "exclude":
        for tag, ws in TAG_WORDS.items():
            vocab.update({w: ("tag", tag) for w in ws})
    else:                                            # liking "oil" means the energy sector
        vocab.update({w: ("sector", "energy") for w in TAG_WORDS["fossil_fuels"]})
    for sec, ws in SECTOR_WORDS.items():
        vocab.update({w: ("sector", sec) for w in ws if kind == "prefer" or w not in NARROW_WORDS})
    for w, t in _company_vocab().items():            # industry words win over company names ("bank")
        vocab.setdefault(w, ("ticker", t))
    tickers = set(STOCK_SECTOR)
    matches, ignored, seen = [], [], set()
    for raw in terms:
        term = re.sub(r"[^a-z0-9 &\-]", "", raw).strip()
        if not term:
            continue
        hit = (SHORT_WORDS.get(term) if kind == "prefer" else None) or vocab.get(term) or vocab.get(term.rstrip("s"))
        if hit is None and term.upper() in tickers and len(term) >= 2:
            hit = ("ticker", term.upper())
        if hit is None and len(term) >= 4:
            close = difflib.get_close_matches(term, list(vocab), n=1, cutoff=0.84 if len(term) < 6 else 0.78)
            hit = vocab[close[0]] if close else None
        if hit is None:
            ignored.append(raw)
            continue
        typ, val = hit
        if typ == "ticker" and kind == "prefer":     # a company you like -> lean toward its sector
            typ, val = "sector", STOCK_SECTOR[val]
        if (typ, val) in seen:
            continue
        seen.add((typ, val))
        if typ == "tag":
            label = {"fossil_fuels": "Fossil fuels", "gambling_alcohol": "Gambling & alcohol"}.get(val, val.capitalize())
        elif typ == "sector":
            label = SECTOR_LABELS.get(val, val)
        else:
            label = f"{_company_name(val)} ({val})"
        matches.append({"type": typ, "value": val, "label": label})
    return {"matches": matches, "ignored": ignored}


# ------------------------------------------------------------------ JSON helpers
def _clean(x):
    """to_jsonable + no NaN/inf (browsers reject them)."""
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_clean(v) for v in x]
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    return x


def _series(proj) -> dict:
    """Year-by-year bad/typical/good in today's dollars plus money put in."""
    real = proj["real"]
    return {int(y): {"bad": float(r["p10"]), "typical": float(r["p50"]), "good": float(r["p90"]),
                     "contributed": float(r["contributed"])} for y, r in real.iterrows()}


def view(s: stateless.Plan) -> dict:
    """The planner state plus what the cards need that the state does not carry."""
    prof = s.profile
    details = {}
    for o in s.recommendation["options"]:
        pv = portfolio_view(s._from_option(s.recommendation, o["id"]), prof)
        pr = o["projection"]
        details[o["id"]] = {
            "template": o["template"], "match_score": o.get("match_score"),
            "why_for_you": o.get("why_for_you", []),
            "by_year": _series(pr), "asset_mix": pv["asset_mix"],
            "top_holdings": [{"ticker": h["ticker"], "name": h["name"], "weight": h["weight"]}
                             for h in pv["holdings"][:5]],
            "prob_loss_1y": pr.get("prob_loss_1y"), "bad_year_1in20": pr.get("bad_year_1in20"),
            "median_annual_return": pr.get("median_annual_return"),
            "p10_annual_return": pr.get("p10_annual_return"), "p90_annual_return": pr.get("p90_annual_return"),
            "worst_drawdown": pv["worst_drawdown_since_2007"], "stock_share": pv["stock_share"],
        }
    out = _clean(to_jsonable({
        "state": s.state, "option_details": details,
        "selected_by_year": _series(s.selected["projection"]),
        "profile": prof.to_dict(),
        "disclaimer": s.recommendation.get("disclaimer"),
        "data_through": s.recommendation.get("market", {}).get("data_through"),
    }))
    out["token"] = s.token()          # full precision: weights must survive the round trip exactly
    return out


# ------------------------------------------------------------------ app state
class App:
    """Holds the engine only. Plans live in the browser (see stateless.py)."""

    def __init__(self, background: bool = True):
        self.engine = None
        self.error = None
        self.lock = threading.RLock()          # the engine and cvxpy are not thread-safe
        if background:
            threading.Thread(target=self._boot, daemon=True).start()

    def _boot(self):
        with self.lock:
            if self.engine is not None:
                return
            try:
                from portfolio_engine.recommender import Engine
                self.engine = Engine(verbose=False)
                self.error = None
                print("  engine ready")
            except Exception as exc:          # pragma: no cover
                self.error = f"{type(exc).__name__}: {exc}"
                traceback.print_exc()

    def need_engine(self):
        self._boot()
        if self.engine is None:
            raise RuntimeError("The engine could not load its market data. Please try again later.")
        return self.engine


APP: App | None = None
MAX_BODY = 300_000


def dispatch(method: str, route: str, body: dict) -> tuple[int, dict]:
    """The whole API, shared by the local server and the Vercel function. -> (status, JSON-ready object)"""
    try:
        if method == "GET" and route == "status":
            return 200, {"ready": APP.engine is not None, "error": APP.error}
        if method == "GET" and route == "questionnaire":
            return 200, _clean(to_jsonable(questionnaire_payload()))
        if method != "POST" or route not in ("match", "plan", "choose", "apply", "what_if"):
            return 404, {"error": "Not found"}
        if not isinstance(body, dict):
            raise ValueError("Invalid request")
        with APP.lock:
            eng = APP.need_engine()
            if route == "match":
                return 200, match_terms(str(body.get("text", ""))[:300], str(body.get("kind", "exclude")))
            if route == "what_if":
                r = stateless.what_if(eng, body.get("token"), body.get("changes"))
                r["by_year"] = _series(r.pop("mc"))
                return 200, _clean(to_jsonable(r))
            if route == "plan":
                s = stateless.new_plan(eng, body.get("answers"))
            elif route == "choose":
                s = stateless.choose(eng, body.get("token"), body.get("option_id"), body.get("confirmed") is True)
            else:
                s = stateless.apply(eng, body.get("token"), body.get("changes"))
            return 200, view(s)
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        if not isinstance(exc, ValueError):
            traceback.print_exc()
        return 400, {"error": str(exc) if isinstance(exc, ValueError) else "Invalid request"}
    except RuntimeError as exc:
        return 503, {"error": str(exc)}
    except Exception:                         # pragma: no cover
        traceback.print_exc()
        return 500, {"error": "Something went wrong. Please try again."}


# ------------------------------------------------------------------ HTTP
class ApiMixin:
    """JSON request/response handling on top of BaseHTTPRequestHandler."""

    def _json(self, code: int, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _api(self, method: str, route: str):
        body = {}
        if method == "POST":
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 <= n <= MAX_BODY:
                    return self._json(413, {"error": "Request too large"})
                body = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, RecursionError):
                return self._json(400, {"error": "Invalid request"})
        self._json(*dispatch(method, route, body))


class Handler(ApiMixin, SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(STATIC), **kw)

    def log_message(self, fmt, *args):
        if "/api/" in str(args[0] if args else ""):
            super().log_message(fmt, *args)

    def end_headers(self):
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self._api("GET", self.path.split("?")[0][5:].strip("/"))
        return super().do_GET()

    def do_POST(self):
        if self.path.startswith("/api/"):
            return self._api("POST", self.path.split("?")[0][5:].strip("/"))
        self._json(404, {"error": "Not found"})


def run(host: str = "127.0.0.1", port: int = 8765):
    global APP
    APP = App()
    srv = ThreadingHTTPServer((host, port), Handler)
    print(f"  Portfolio planner running at http://{host}:{port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run()
