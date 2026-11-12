"""Features at date D must be identical when computed from history truncated at D."""
import numpy as np, pandas as pd
from market_agent.db import connect
from market_agent import features as ft

def test_no_lookahead():
    con = connect(); P = ft.load_prices(con); sector = ft.load_sector_map(con)
    stocks = sorted(c for c in P["C"].columns if c in sector)[:40]
    full = ft.compute(P, stocks, sector)
    for d in ["2019-06-14", "2022-03-09", "2024-08-02"]:
        d = pd.Timestamp(d)
        trunc = {k: v.loc[:d] for k, v in P.items()}
        part = ft.compute(trunc, stocks, sector)
        bad = []
        for name in full:
            a, b = full[name].loc[d], part[name].loc[d]
            if not np.allclose(a.values.astype(float), b.values.astype(float), rtol=1e-4, atol=1e-6, equal_nan=True):
                bad.append(name)
        assert not bad, f"lookahead in features at {d.date()}: {bad}"
