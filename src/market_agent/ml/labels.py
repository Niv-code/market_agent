"""Triple-barrier labels that mirror the backtester's trade rules exactly.

For a signal at the close of day t:
  entry  = open[t+1] * (1 + cost)
  stop   = entry - stop_atr * ATR14[t];  target = entry + target_atr * ATR14[t]
  bars t+1 .. t+1+max_hold are scanned; stop wins ties, gaps fill at the open,
  otherwise time exit at the close of bar t+1+max_hold.
r_mult = realized (exit - entry) / (entry - stop), after costs.
The label is only *known* at the close of day t+1+max_hold -> that is its `end_idx`
(used for purging / embargo in walk-forward training).
"""
from __future__ import annotations
import numpy as np, pandas as pd

def triple_barrier(O, H, L, C, atr, stop_atr=2.0, target_atr=4.0, max_hold=10, cost_bps=5.0):
    o, h, l, c, a = (x.values for x in (O, H, L, C, atr))
    n, m = o.shape; cost = cost_bps / 1e4
    r = np.full((n, m), np.nan, np.float32)
    out = np.full((n, m), np.nan, np.float32)             # +1 target, -1 stop, 0 time
    end_idx = np.full(n, -1, np.int64)
    for t in range(n - 1 - max_hold):
        e = t + 1
        entry = o[e] * (1 + cost); at = a[t]
        ok = np.isfinite(entry) & np.isfinite(at) & (at > 0)
        stop, tgt = entry - stop_atr * at, entry + target_atr * at
        risk = entry - stop
        done = ~ok; exit_px = np.full(m, np.nan); res = np.zeros(m)
        for k in range(max_hold + 1):
            i = e + k
            hs = (l[i] <= stop) & ~done
            ht = (h[i] >= tgt) & ~done & ~hs
            exit_px = np.where(hs, np.minimum(o[i], stop), exit_px)
            exit_px = np.where(ht, np.maximum(o[i], tgt), exit_px)
            res = np.where(hs, -1, np.where(ht, 1, res))
            done = done | hs | ht
            if k == max_hold:
                rest = ~done & np.isfinite(c[i])
                exit_px = np.where(rest, c[i], exit_px); done = done | rest
        exit_px = exit_px * (1 - cost)
        good = ok & np.isfinite(exit_px)
        r[t] = np.where(good, (exit_px - entry) / risk, np.nan)
        out[t] = np.where(good, res, np.nan)
        end_idx[t] = e + max_hold
    idx = O.index
    mk = lambda x: pd.DataFrame(x, index=idx, columns=O.columns)
    return mk(r), mk(out), end_idx
