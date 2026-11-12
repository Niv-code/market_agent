"""Read-only connection test (no orders):  .venv/bin/python scripts/alpaca_check.py"""
from market_agent.broker import AlpacaPaper
b = AlpacaPaper(); a = b.account(); c = b.clock()
print(f"status={a['status']} | equity=${float(a['equity']):,.2f} | cash=${float(a['cash']):,.2f} | "
      f"buying_power=${float(a['buying_power']):,.2f}")
print(f"market open now: {c['is_open']} | next open: {c['next_open']} | next close: {c['next_close']}")
print("positions:", len(b.positions()), "| open orders:", len(b.orders()))
