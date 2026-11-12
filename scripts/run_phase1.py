"""Phase 1: universe + benchmarks + 10y backfill + quality report.
    .venv/bin/python scripts/run_phase1.py [--start 2015-01-01]
"""
import argparse, yaml
from pathlib import Path
from market_agent.db import connect
from market_agent.ingest import universe, prices
from market_agent import quality

ROOT = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser(); ap.add_argument("--start", default="2015-01-01")
a = ap.parse_args()

wiki, slick = universe.sp500(), universe.sp500_slickcharts()
diff = universe.compare_sources()
print(f"universe: wiki={diff['wikipedia']} slick={diff['slickcharts']} "
      f"only_wiki={diff['only_wikipedia']} only_slick={diff['only_slickcharts']}")
universe.save(wiki)

bm = yaml.safe_load((ROOT / "config/benchmarks.yaml").read_text())

print("IDX benchmarks:", prices.ingest("IDX", bm["IDX"], a.start))
print("US benchmarks/ETFs + S&P 500:", prices.ingest("US", sorted(set(bm["US"]) | set(wiki.ticker)), a.start))

res = quality.run(connect())
print("\n" + quality.summarize(res))
res["per_ticker"].to_csv(ROOT / "data/quality_report.csv", index=False)
print("per-ticker report -> data/quality_report.csv")
