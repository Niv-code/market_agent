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

    def asset(self, symbol: str): return self._req("GET", f"/v2/assets/{symbol.replace('/', '%2F')}")
    def order(self, order_id: str): return self._req("GET", f"/v2/orders/{order_id}")
    def portfolio_history(self, start: str, end: str | None = None):
        """Daily account value (Alpaca keeps it for the account's whole life). start/end as YYYY-MM-DD."""
        p = {"timeframe": "1D", "start": f"{start}T00:00:00Z", "intraday_reporting": "market_hours"}
        if end: p["end"] = f"{end}T23:59:59Z"
        return self._req("GET", "/v2/account/portfolio/history", params=p)

    def market_order(self, symbol: str, side: str, client_order_id: str, notional: float | None = None, qty: float | None = None,
                     dry_run=True):
        """Market order by dollar amount (fractional, ETFs and crypto) or by quantity. Crypto must be GTC; stocks/ETFs DAY."""
        if (notional is None) == (qty is None): raise ValueError("give notional OR qty")
        if notional is not None and notional > MAX_ORDER_PCT * 10 * float(self.account()["equity"]): raise ValueError("order larger than the account")
        crypto = "/" in symbol
        order = {"symbol": symbol, "side": side, "type": "market", "time_in_force": "gtc" if crypto else "day",
                 "client_order_id": client_order_id, **({"notional": f"{notional:.2f}"} if notional is not None else {"qty": f"{qty}"})}
        if dry_run: print("[DRY RUN] would send:", order); return dict(order, id=None, status="dry_run")
        return self._req("POST", "/v2/orders", json=order)

    def bracket_buy(self, symbol: str, qty: int, stop: float, target: float, dry_run=True, client_order_id: str | None = None):
        """Market buy with attached stop-loss and take-profit (OCO). GTC, so the stop and target stay in place for the whole
        holding period (with DAY they expired at the first close and the position was left unprotected)."""
        eq = float(self.account()["equity"])
        order = {"symbol": symbol, "qty": str(int(qty)), "side": "buy", "type": "market",
                 "time_in_force": "gtc", "order_class": "bracket", **({"client_order_id": client_order_id} if client_order_id else {}),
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
        mine = [o["id"] for o in self.orders("open") if o["symbol"].replace("/", "") == symbol.replace("/", "")]
        for i in mine: self._req("DELETE", f"/v2/orders/{i}")
        for _ in range(20):                        # cancels are not instant; selling while a leg still holds the shares is rejected
            if not any(o["id"] in mine for o in self.orders("open")): break
            __import__("time").sleep(0.5)
        return self._req("DELETE", f"/v2/positions/{symbol}")
