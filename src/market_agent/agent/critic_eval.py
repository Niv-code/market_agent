"""Measuring the critic agent (plan 4.6): did the ideas it would have rejected really do worse?
Uses the same 10-session market-adjusted return as the forward test (forward.mature_returns). Decision rule fixed in
docs/PRE_REGISTRATION_agent_catalyst.md (amendment 2026-12-28) before any verdict existed."""
from __future__ import annotations
import math
import pandas as pd
from . import forward as fw

MIN_IDEAS, MIN_REJECTED, GAP, T_MAX = 40, 8, -0.01, -1.5

def evaluate(ideas: pd.DataFrame, C: pd.DataFrame, verdicts: list[dict]) -> dict:
    v = {r["key"]: r["verdict"] for r in verdicts}
    m = fw.mature_returns(ideas, C)
    m["verdict"] = m.signal_id.map(v)
    m = m[m.verdict.isin(["pass", "reject"])]
    p, r = m[m.verdict == "pass"].net, m[m.verdict == "reject"].net
    out = dict(matured=len(m), passed=len(p), rejected=len(r), mean_pass=p.mean() if len(p) else None,
               mean_reject=r.mean() if len(r) else None, gap=None, t=None, decision="not enough ideas yet")
    if len(p) >= 2 and len(r) >= 2:
        gap = r.mean() - p.mean(); se = math.sqrt(r.var(ddof=1) / len(r) + p.var(ddof=1) / len(p))
        out.update(gap=gap, t=gap / se if se > 0 else None)
    if len(m) >= MIN_IDEAS and len(r) >= MIN_REJECTED:
        ok = out["gap"] is not None and out["gap"] <= GAP and out["t"] is not None and out["t"] <= T_MAX
        out["decision"] = ("the critic's rejections were worse: propose making it a filter (needs the user's approval)" if ok
                           else "rejections were not clearly worse: it stays informational")
    return out
