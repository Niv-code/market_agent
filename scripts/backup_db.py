"""Daily database backup: data/backups/market-YYYY-MM-DD.duckdb, keeps the newest KEEP copies.
    .venv/bin/python scripts/backup_db.py
The scheduler runs it inside its job lock, so no job writes while the file is copied. Each copy is opened read-only and
checked (table count + newest price date) before old copies are deleted; a copy that fails the check is removed and exit=1."""
import shutil, sys
from datetime import date
from pathlib import Path
import duckdb

ROOT = Path(__file__).resolve().parents[1]; SRC = ROOT / "data/market.duckdb"; DIR = ROOT / "data/backups"; KEEP = 5

def check(p: Path):
    c = duckdb.connect(str(p), read_only=True)
    try:
        n = c.execute("SELECT count(*) FROM information_schema.tables").fetchall()[0][0]
        d = c.execute("SELECT max(trade_date) FROM prices_latest WHERE ticker='SPY'").fetchall()[0][0]
        return n, d
    finally: c.close()

def main():
    DIR.mkdir(parents=True, exist_ok=True)
    dst = DIR / f"market-{date.today()}.duckdb"; tmp = dst.with_suffix(".tmp")
    shutil.copy2(SRC, tmp)
    try: n, d = check(tmp)
    except Exception as e:
        tmp.unlink(missing_ok=True); print(f"backup FAILED the check: {type(e).__name__}: {e}"); sys.exit(1)
    tmp.replace(dst)
    old = sorted(DIR.glob("market-*.duckdb"))[:-KEEP]
    for p in old: p.unlink()
    print(f"backup ok: {dst.name} ({dst.stat().st_size/1e6:.0f} MB, {n} tables, prices to {d}); removed {len(old)} old")

if __name__ == "__main__": main()
