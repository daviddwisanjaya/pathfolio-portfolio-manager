"""Vercel entry point: every /api/* request lands here (see vercel.json). The site itself is static."""
import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")                      # the free plan has one CPU
os.environ.setdefault("PORTFOLIO_SNAPSHOT", "1")        # frozen market data, read-only disk
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from webapp import server  # noqa: E402

server.APP = server.App(background=False)               # the engine loads on first use, then stays warm


class handler(server.ApiMixin, BaseHTTPRequestHandler):
    def _route(self) -> str:
        u = urlsplit(self.path)
        q = parse_qs(u.query).get("route")
        return q[0] if q else u.path.removeprefix("/api").strip("/")

    def do_GET(self):
        self._api("GET", self._route())

    def do_POST(self):
        self._api("POST", self._route())
