"""End-to-end test of the Vercel entry point: real HTTP, snapshot data, 1 thread, no server memory.

    .venv/Scripts/python tests/test_web_api.py

Every number must match the in-memory PlanSession, and a brand-new process state must not matter:
the Plan is rebuilt from the token on each request.
"""
import copy
import http.client
import json
import sys
import threading
import time
from dataclasses import replace
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))
import index  # noqa: E402  (sets snapshot mode and thread caps)

from portfolio_engine.planning import PlanSession  # noqa: E402
from portfolio_engine.profile import InvestorProfile  # noqa: E402

srv = ThreadingHTTPServer(("127.0.0.1", 0), index.handler)
index.handler.log_message = lambda *a: None
threading.Thread(target=srv.serve_forever, daemon=True).start()
fails = []


def call(route, body=None, method="POST", raw=None, rewritten=False):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=600)
    t = time.time()
    c.request(method, f"/api/index?route={route}" if rewritten else f"/api/{route}",
              raw if raw is not None else (json.dumps(body) if body is not None else None))
    r = c.getresponse()
    data = json.loads(r.read())
    return r.status, data, time.time() - t


def check(name, ok, extra=""):
    print(("PASS " if ok else "FAIL ") + name, extra)
    if not ok:
        fails.append(name)


def close(a, b, tol=2e-6):
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(close(a[k], b[k], tol) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(close(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) <= tol * max(1, abs(a), abs(b))
    return a == b


def same(name, web, session):
    from portfolio_engine.report import to_jsonable
    st = to_jsonable(session.state)
    w = web["state"]
    for k in ("options", "selected", "goal", "projection", "suggestions", "inputs", "risk"):
        a, b = copy.deepcopy(w[k]), copy.deepcopy(st[k])
        check(f"{name}: {k} matches", close(a, b))


answers = json.loads((ROOT / "profiles/demo_sample.json").read_text())
answers = {k: v for k, v in answers.items() if k != "name"}
for k in ("exclude_tickers", "exclude_sectors"):
    answers.setdefault(k, [])

check("questionnaire (rewritten url)", call("questionnaire", method="GET", rewritten=True)[0] == 200)
code, v, dt = call("plan", {"answers": answers})
check("plan built (cold start)", code == 200, f"{dt:.1f}s, {len(json.dumps(v)) / 1e3:.0f} KB, token {len(json.dumps(v['token'])) / 1e3:.0f} KB")
s = PlanSession(index.server.APP.engine, InvestorProfile(**{**answers}))
same("plan", v, s)

code, v2, dt = call("choose", {"token": v["token"], "option_id": 2}, rewritten=True)
check("choose", code == 200, f"{dt:.1f}s")
s.choose(2)
same("choose", v2, s)

# ---- risk-graded menu
roles = {o["role"]: o for o in v["state"]["options"]}
check("menu: recommended first, one per role", v["state"]["options"][0]["role"] == "recommended"
      and len(roles) == len(v["state"]["options"]), str([o["role"] for o in v["state"]["options"]]))
check("menu: every option has an index benchmark", all(o["benchmark"] for o in v["state"]["options"]))
rec_lvl = roles["recommended"]["risk_level"]
check("menu: risk levels ordered safer < recommended < growth",
      all(roles[a]["risk_level"] < roles[b]["risk_level"] for a, b in (("safer", "recommended"), ("recommended", "growth"))
          if a in roles and b in roles))
check("menu: recommended within limits", roles["recommended"]["within_limits"])
check("goal seek reported", v["state"]["goal_seek"] is not None, str(v["state"]["goal_seek"]))
hot = next((o for o in v["state"]["options"] if o["needs_confirmation"]), None)
if hot:
    code, x, _ = call("choose", {"token": v["token"], "option_id": hot["id"]})
    check("above-level option needs confirmation", code == 400, str(x)[:80])
    code, x, _ = call("choose", {"token": v["token"], "option_id": hot["id"], "confirmed": True})
    check("above-level option with confirmation", code == 200 and x["token"]["option"] == hot["id"])
t = copy.deepcopy(v["token"])
t["recs"][0]["options"][0]["risk_level"] = 10
code, x, _ = call("choose", {"token": t, "option_id": 1})
check("rejected token: risk level above capacity", code == 400, str(x)[:80])   # demo capacity is below 10

code, w, dt = call("what_if", {"token": v2["token"], "changes": {"monthly_contribution": 1500}})
check("what_if", code == 200 and close(w["chance"], s.what_if(monthly_contribution=1500)["chance"]), f"{dt:.2f}s")

code, v3, dt = call("apply", {"token": v2["token"], "changes": {"monthly_contribution": 1400, "initial_investment": 60000}})
check("apply money keeps the chosen option", code == 200 and v3["token"]["option"] == 2, f"{dt:.1f}s")
s.apply({"monthly_contribution": 1400, "initial_investment": 60000})
same("apply money", v3, s)
amt = sum(h["amount"] for h in v3["state"]["selected"]["holdings"])
check("holdings add up to the new amount invested", abs(amt - 60000) < 1, f"${amt:,.0f}")

card = next(c for c in v3["state"]["suggestions"] if c["id"].startswith(("more_risk", "less_risk")) and c["changes"])
code, v4, dt = call("apply", {"token": v3["token"], "changes": card["changes"]})
check("apply risk card", code == 200, f"{dt:.1f}s")
s.apply(card["id"])
same("apply risk", v4, s)

code, v5, dt = call("apply", {"token": v["token"], "changes": {"goal_amount": None}})
check("remove goal", code == 200 and v5["state"]["goal"] is None, f"{dt:.1f}s")

# ---- hostile input
cap = v["state"]["risk"]["capacity"]
code, x, _ = call("apply", {"token": v["token"], "changes": {"accept_risk_score": 10}})
check("risk never exceeds capacity", code == 200 and x["state"]["risk"]["risk_score"] <= cap + 1e-9)
bad = [
    ("huge horizon", "plan", {"answers": {**answers, "horizon_years": 10 ** 6}}),
    ("NaN amount", "plan", None),
    ("unknown objective", "plan", {"answers": {**answers, "objective": "yolo"}}),
    ("list as choice", "plan", {"answers": {**answers, "drawdown_reaction": ["hold"]}}),
    ("no answers", "plan", {}),
    ("missing token", "choose", {"option_id": 1}),
    ("bad option", "choose", {"token": v["token"], "option_id": 99}),
    ("empty change", "apply", {"token": v["token"], "changes": {"__fix_limits": True}}),
    ("change is a list", "apply", {"token": v["token"], "changes": [1]}),
]
for name, route, body in bad:
    raw = json.dumps({"answers": {**answers, "initial_investment": float("nan")}}) if body is None else None
    code, x, _ = call(route, body, raw=raw)
    check(f"rejected: {name}", code == 400 and "Traceback" not in json.dumps(x), str(x)[:80])
for name, edit in [("unknown ticker", lambda o: o.__setitem__("weights", [["EVIL", 1.0]])),
                   ("negative weight", lambda o: o["weights"][0].__setitem__(1, -1)),
                   ("bad template", lambda o: o.__setitem__("template", ["x"])),
                   ("no weights", lambda o: o.pop("weights"))]:
    t = copy.deepcopy(v["token"])
    edit(t["recs"][0]["options"][0])
    code, x, _ = call("what_if" if name != "bad template" else "choose", {"token": t, "changes": {}, "option_id": 1})
    check(f"rejected token: {name}", code == 400, str(x)[:80])
check("rejected: broken JSON", call("plan", raw="{")[0] == 400)
check("rejected: too large", call("plan", raw=" " * 400_000)[0] == 413)
check("unknown route", call("session", {})[0] == 404)
check("typed industries", call("match", {"text": "tesla, cigarets, xyzzy", "kind": "exclude"})[1]["ignored"] == ["xyzzy"])

try:
    import ctypes
    import ctypes.wintypes as wt

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("faults", wt.DWORD)] + [(n, ctypes.c_size_t) for n in (
            "peak", "ws", "a", "b", "c", "d", "pagefile", "peakpf")]
    p = PMC()
    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = wt.HANDLE
    ctypes.windll.psapi.GetProcessMemoryInfo(wt.HANDLE(k.GetCurrentProcess()), ctypes.byref(p), ctypes.sizeof(p))
    print(f"peak memory {p.peak / 1e6:.0f} MB (Vercel allows 2000), CPU {time.process_time():.0f}s")
except Exception:
    pass
print("yfinance loaded:", "yfinance" in sys.modules)
print(f"{len(fails)} failures", fails)
sys.exit(bool(fails))
