"""Forward-test status of the agent's BUY ideas against the pre-registered criteria.
    .venv/bin/python scripts/forward_report.py
Use it to look for bugs and data problems only. Do not tune the agent on these numbers (see the pre-registration)."""
import pandas as pd
from market_agent.db import connect
from market_agent import features as ft
from market_agent.agent import forward as fw

con = connect(); fw.ensure_tables(con)
ideas = con.execute("SELECT * FROM agent_ideas ORDER BY sent_at").df()
if ideas.empty: print("No agent BUY ideas have been sent yet."); raise SystemExit
P = ft.load_prices(con); sector = ft.load_sector_map(con)
stocks = [t for t in P["C"].columns if t in sector]
import sys
F = ft.compute(P, stocks, sector) if "--ablation" in sys.argv else None          # heavier: also tests news vs technicals alone
out = fw.evaluate(ideas, P["C"], stocks, F=F)
hashes = ideas.params_hash.dropna().unique() if "params_hash" in ideas else []
if len(hashes) > 1: print(f"WARNING: {len(hashes)} different parameter sets were used ({list(hashes)}): they are SEPARATE tests, not one sample")
for k, v in out.items(): print(f"{k:26s} {v:.4f}" if isinstance(v, float) else f"{k:26s} {v}")
