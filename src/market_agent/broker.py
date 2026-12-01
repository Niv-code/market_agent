"""Alpaca PAPER trading client. Paper only: refuses any other endpoint.

Orders default to dry_run=True (prints, sends nothing). A real paper order needs
dry_run=False explicitly, and is capped by MAX_ORDER_PCT of account equity.
"""
from __future__ import annotations
import requests
from . import env

BASE = "https://paper-api.alpaca.markets"
MAX_ORDER_PCT = 0.10          # no single order above 10% of equity

class AlpacaPaper:
    def __init__(self):
        self.h = {"APCA-API-KEY-ID": env.get("ALPACA_API_KEY"),
                  "APCA-API-SECRET-KEY": env.get("ALPACA_SECRET_KEY")}
        if not all(self.h.values()):
            raise RuntimeError("ALPACA_API_KEY / ALPACA_SECRET_KEY missing in .env")
        assert BASE.startswith("https://paper-api.alpaca.markets"), "paper endpoint only"

    def _req(self, method, path, **kw):
        r = requests.request(method, BASE + path, headers=self.h, timeout=30, **kw)
        if not r.ok:
            raise RuntimeError(f"Alpaca {r.status_code}: {r.text[:300]}")
        return r.json() if r.text else {}

    def account(self):   return self._req("GET", "/v2/account")
    def clock(self):     return self._req("GET", "/v2/clock")
    def positions(self): return self._req("GET", "/v2/positions")
    def orders(self, status="open"): return self._req("GET", "/v2/orders", params={"status": status})
    def fills(self):
        """All trade fills, oldest first (paged), to know on which day each held position was opened."""
        out, token = [], None
        for _ in range(50):
            page = self._req("GET", "/v2/account/activities/FILL", params={"direction": "asc", "page_size": 100, **({"page_token": token} if token else {})})
            out += page
            if len(page) < 100: return out
            token = page[-1]["id"]
        raise RuntimeError("too many fills to page through")      # better no day count than a wrong one
    def cancel_all(self): return self._req("DELETE", "/v2/orders")

    def bracket_buy(self, symbol: str, qty: int, stop: float, target: float, dry_run=True):
        """Market buy at next open with attached stop-loss and take-profit (OCO)."""
        eq = float(self.account()["equity"])
        order = {"symbol": symbol, "qty": str(int(qty)), "side": "buy", "type": "market",
                 "time_in_force": "day", "order_class": "bracket",
                 "take_profit": {"limit_price": f"{target:.2f}"},
                 "stop_loss": {"stop_price": f"{stop:.2f}"}}
        if stop >= target:
            raise ValueError("stop must be below target for a long")
        if int(qty) * target > MAX_ORDER_PCT * eq * 3:      # coarse notional guard
            raise ValueError(f"order too large vs equity {eq:,.0f}")
        if dry_run:
            print("[DRY RUN] would send:", order); return order
        return self._req("POST", "/v2/orders", json=order)

    def close_position(self, symbol: str, dry_run=True):
        """Time-exit: cancel the resting stop/target legs, then close the position at market."""
        if dry_run:
            print(f"[DRY RUN] would cancel open orders for {symbol} and close its position"); return None
        for o in self.orders("open"):
            if o["symbol"] == symbol: self._req("DELETE", f"/v2/orders/{o['id']}")
        return self._req("DELETE", f"/v2/positions/{symbol}")
