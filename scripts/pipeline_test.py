"""Test one pipeline candidate on history by the fixed criteria (docs/PIPELINE.md), and record the result.
    .venv/bin/python scripts/pipeline_test.py D1            # test, append the result to docs/PIPELINE.md, update its status
    .venv/bin/python scripts/pipeline_test.py D1 --dry      # only print
Needs no database: prices come from Yahoo. A candidate that was already tested is refused (no re-runs with other settings)."""
import argparse, sys
from datetime import date
from pathlib import Path
import pandas as pd, yaml, yfinance as yf
from market_agent.trading import engine, pipeline, strategies

ROOT = Path(__file__).resolve().parents[1]
CAND, DOC = ROOT / "config/candidates.yaml", ROOT / "docs/PIPELINE.md"

def set_status(cid: str, status: str) -> None:
    """Change only this candidate's status line, so the comments and the written rules in the file stay as they were."""
    lines = CAND.read_text().splitlines(keepends=True); inside = False
    for i, l in enumerate(lines):
        if l.strip().startswith("- id:"): inside = l.split(":", 1)[1].strip() == cid
        elif inside and l.strip().startswith("status:"):
            lines[i] = l[: len(l) - len(l.lstrip())] + f"status: {status}\n"; break
    else: raise ValueError(f"no status line for {cid}")
    CAND.write_text("".join(lines))

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("id"); ap.add_argument("--dry", action="store_true"); a = ap.parse_args()
    cfg = yaml.safe_load(CAND.read_text()); c = next((x for x in cfg["candidates"] if x["id"] == a.id), None)
    if c is None: sys.exit(f"{a.id} is not in config/candidates.yaml")
    if c["status"] != "waiting" and not a.dry: sys.exit(f"{a.id} was already tested ({c['status']}); a changed idea needs a new id")
    s = strategies.REGISTRY[a.id]
    tick = sorted(set(engine.universe()) | set(s.universe) | set(s.needs) | {"SPY", "^IRX"})
    px = yf.download(tick, start="2004-01-01", auto_adjust=True, progress=False)["Close"]
    px = px[px.index < pd.Timestamp.now(tz="America/New_York").normalize().tz_localize(None)]
    cash = (px["^IRX"].ffill() / 100 / 252).shift(1); close = engine.sessions(px.drop(columns="^IRX")).ffill(limit=3)
    eng = engine.backtest(close[engine.universe()], cash)
    own = pipeline.sleeve_backtest(s, close, cash)
    first = min(close[u].first_valid_index() for u in s.universe)
    start = max(pd.Timestamp(pipeline.START), first + pd.Timedelta(days=365)).strftime("%Y-%m-%d")
    idx = own.index.intersection(eng.index); m = pipeline.judge(own[idx], eng[idx], cash.reindex(idx).fillna(0), start)
    for k, v in m["checks"].items(): print(f"  {'PASS' if v else 'FAIL'}  {k}")
    print(f"{a.id}: own {m['own']:.1%}/yr (T-bills {m['cash']:.1%}), own max drawdown {m['own_dd']:.1%}, since 2022 {m['own22']:.1%}"
          f" (T-bills {m['cash22']:.1%}); account {m['acct']:.2%} vs {m['base']:.2%}, drawdown {m['acct_dd']:.1%} vs {m['base_dd']:.1%}"
          f" => {'PASSED' if m['passed'] else 'FAILED'}")
    print("yearly:", {y: f"{x:+.0%}" for y, x in m["yearly"].items()})
    if a.dry: return
    row = (f"| {date.today():%Y-%m} | {a.id} | {c['name']} | {m['start']} → | {m['own']:.1%} | {m['cash']:.1%} | "
           f"{m['acct']:.2%} vs {m['base']:.2%} | {m['acct_dd']:.1%} vs {m['base_dd']:.1%} | "
           f"{'**עבר** (ממתין לאישור)' if m['passed'] else '**נכשל**: ' + ', '.join(k[2:] for k, v in m['checks'].items() if not v)} |\n")
    DOC.write_text(DOC.read_text() + row)
    set_status(a.id, ("passed" if m["passed"] else "tested (fail)") + f"   # tested {date.today()}")
    print("recorded in docs/PIPELINE.md and config/candidates.yaml")

if __name__ == "__main__": main()
