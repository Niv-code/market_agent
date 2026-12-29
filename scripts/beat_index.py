"""Tests M and F from docs/PRE_REGISTRATION_beat_index.md (rules written first).
    .venv/bin/python scripts/beat_index.py mix
    .venv/bin/python scripts/beat_index.py factors
    .venv/bin/python scripts/beat_index.py removal     # R: rebound after removal from the S&P 500 (Alpaca prices)
    .venv/bin/python scripts/beat_index.py fed         # D: SPY only around scheduled Fed decisions
    .venv/bin/python scripts/beat_index.py trend       # T1/T2: SPY with a 200-day exit
No database: prices from Yahoo (total returns) and Alpaca (R, and D's 14:00 version)."""
import argparse, io, re, time
from pathlib import Path
import requests
import numpy as np, pandas as pd, yfinance as yf
from market_agent.trading import book, engine

COST, CRYPTO_COST = 0.0005, 0.0025

def load(tickers, start="2004-01-01", end="2026-12-25"):
    px = yf.download(sorted(set(tickers) | {"SPY", "^IRX"}), start=start, auto_adjust=True, progress=False)["Close"]
    px = px[px.index < end]
    cash = (px["^IRX"].ffill() / 100 / 252).shift(1)
    return engine.sessions(px.drop(columns="^IRX")).ffill(limit=3), cash

def stats(r: pd.Series, start: str) -> dict:
    r = r[r.index >= start]; e = (1 + r).cumprod()
    y = r.groupby(r.index.year).apply(lambda x: (1 + x).prod() - 1)
    return dict(cagr=float(e.iloc[-1] ** (252 / len(r)) - 1), dd=float((e / e.cummax() - 1).min()), worst=float(y.min()), worst_year=int(y.idxmin()))

def mix(parts: dict[str, pd.Series], weights: dict[str, float], cost=COST) -> pd.Series:
    """Daily returns of an account holding sleeves (each a daily return series) at fixed weights, back to the weights at the
    first session of each month, drifting in between, paying `cost` on what is moved."""
    df = pd.DataFrame(parts).fillna(0); idx = df.index
    first = set(df.index.to_series().groupby(df.index.to_period("M")).first())
    w = np.array([weights[k] for k in df.columns]); v = w.copy(); out = []
    for t, d in enumerate(idx):
        v = v * (1 + df.iloc[t].to_numpy()); e = v.sum()
        if d in first:
            tgt = w * e; c = np.abs(tgt - v).sum() * cost; v = tgt * (1 - c / e)
        out.append(v.sum())
    eq = pd.Series(out, index=idx); return eq.pct_change().fillna(0)

def run_mix():
    u = engine.universe(); etf = [t for t in u if t not in book.CRYPTO]
    close, cash = load(u); spy = close["SPY"].pct_change(fill_method=None).fillna(0)
    versions = {"ETFs only, 2008+": (engine.backtest(close[etf], cash), "2008-01-01"),
                "with crypto, 2016+": (engine.backtest(close[u], cash), "2016-01-01")}
    accts = {"M0 100% SPY": {"spy": 1.0}, "M1 70/30": {"spy": 0.7, "eng": 0.3}, "M2 50/50": {"spy": 0.5, "eng": 0.5},
             "M3 30/70": {"spy": 0.3, "eng": 0.7}, "today: 70% engine + 30% cash": {"eng": 0.7, "cash": 0.3}}
    res = {}
    for vname, (eng, start) in versions.items():
        print(f"\n{vname}")
        parts = dict(spy=spy, eng=eng, cash=cash.reindex(spy.index).fillna(0))
        for a, w in accts.items():
            r = mix({k: parts[k] for k in w}, w); s, s22 = stats(r, start), stats(r, "2022-01-01")
            res[(vname, a)] = (s, s22)
            print(f"  {a:30} {s['cagr']:6.1%}/yr  maxDD {s['dd']:6.1%}  worst year {s['worst']:+.0%} ({s['worst_year']})  since 2022 {s22['cagr']:5.1%}")
    print("\nwhich mixes are worth it (all rules, both versions):")
    best = None
    for a in ("M1 70/30", "M2 50/50", "M3 30/70"):
        ok = True
        for vname in versions:
            (s, s22), (b, b22) = res[(vname, a)], res[(vname, "M0 100% SPY")]
            ok &= s["cagr"] >= b["cagr"] - 0.010 and s["dd"] >= b["dd"] + 0.10 and s22["cagr"] >= b22["cagr"] - 0.015
        print(f"  {a}: {'PASS' if ok else 'fail'}")
        if ok and (best is None or res[("with crypto, 2016+", a)][0]["cagr"] > res[("with crypto, 2016+", best)][0]["cagr"]): best = a
    print("DECISION:", best or "none passes -> option A: hold the index")

def run_factors():
    F = ["SPY", "MTUM", "QUAL", "VLUE", "USMV"]
    close, _ = load(F, start="2013-01-01"); r = close[F].pct_change(fill_method=None).fillna(0)
    start = "2014-07-01"
    f1 = mix({"MTUM": r.MTUM, "QUAL": r.QUAL}, {"MTUM": 0.5, "QUAL": 0.5})
    # F2: at each month's last close, rank by return over months -12..-1; hold from the next session
    me = close.index.to_series().groupby(close.index.to_period("M")).last()
    hold = pd.Series(index=close.index, dtype=object)
    for d in me:
        i = close.index.get_loc(d)
        if i < 252: continue
        mom = close[F].iloc[i - 21] / close[F].iloc[i - 252] - 1
        if mom.notna().all() and i + 1 < len(close): hold.iloc[i + 1] = mom.idxmax()
    hold = hold.ffill(); prev = hold.shift(1)
    f2 = pd.Series([r.at[d, h] if isinstance(h, str) else 0.0 for d, h in hold.items()], index=close.index)
    f2 = f2 - np.where((hold != prev) & hold.notna() & prev.notna(), 2 * COST, 0)        # sell one, buy the other
    spy = r.SPY; b, b22 = stats(spy, start), stats(spy, "2022-01-01")
    print(f"  {'SPY':22} {b['cagr']:6.1%}/yr  maxDD {b['dd']:6.1%}  since 2022 {b22['cagr']:5.1%}")
    for name, x in (("F1 50% MTUM + 50% QUAL", f1), ("F2 factor rotation", f2)):
        s, s22 = stats(x, start), stats(x, "2022-01-01")
        ok = s["cagr"] >= b["cagr"] + 0.010 and s["dd"] >= b["dd"] - 0.03 and s22["cagr"] >= b22["cagr"]
        print(f"  {name:22} {s['cagr']:6.1%}/yr  maxDD {s['dd']:6.1%}  since 2022 {s22['cagr']:5.1%}  -> {'BEATS THE INDEX' if ok else 'does not beat the index'}")
    print("  F2 held:", hold.dropna().value_counts().to_dict())
    for t in ("MTUM", "QUAL", "VLUE", "USMV"):
        s = stats(r[t], start); print(f"  (each alone) {t}: {s['cagr']:5.1%}/yr maxDD {s['dd']:6.1%}")

# ------------------------------------------------------------------ R: rebound after removal
ROOT = Path(__file__).resolve().parents[1]
CHANGES = ROOT / "data/research/sp500_changes.html"

def removals() -> pd.DataFrame:
    t = pd.read_html(io.StringIO(CHANGES.read_text()))[0]
    t.columns = ["date", "add", "add_name", "rem", "rem_name", "reason", "refs"]
    t["date"] = pd.to_datetime(t.date, errors="coerce")
    t = t[t.rem.notna() & t.reason.str.contains("market cap|capitalization", case=False, na=False)]
    return t[(t.date >= "2016-01-04") & (t.date <= "2026-11-20")][["date", "rem", "rem_name"]].reset_index(drop=True)

def alpaca_daily(sym: str, start, end) -> pd.Series:
    from market_agent.broker import AlpacaPaper
    h = AlpacaPaper().h; out = {}; tok = None
    while True:
        p = dict(timeframe="1Day", start=str(start)[:10], end=str(end)[:10], adjustment="all", feed="sip", limit=10000)
        if tok: p["page_token"] = tok
        for k in range(5):
            r = requests.get(f"https://data.alpaca.markets/v2/stocks/{sym.replace('-', '.')}/bars", headers=h, params=p, timeout=60)
            if r.status_code != 429: break
            time.sleep(10 * (k + 1))
        if r.status_code in (400, 404, 422): return pd.Series(dtype=float)
        r.raise_for_status(); j = r.json()
        for b in j.get("bars") or []: out[pd.Timestamp(b["t"][:10])] = b["c"]
        tok = j.get("next_page_token")
        if not tok: return pd.Series(out, dtype=float).sort_index()
        time.sleep(0.32)

def date_interval(vals: np.ndarray, groups: np.ndarray, draws=10_000, seed=20261228):
    g = pd.Series(vals).groupby(groups); sums, cnts = g.sum().to_numpy(), g.size().to_numpy()
    rng = np.random.default_rng(seed); k = rng.integers(0, len(sums), (draws, len(sums)))
    m = sums[k].sum(1) / cnts[k].sum(1); return np.quantile(m, [0.05, 0.95])

def run_removal():
    ev = removals(); spy = alpaca_daily("SPY", "2015-12-01", "2026-12-25"); ijh = alpaca_daily("IJH", "2015-12-01", "2026-12-25")
    sess = spy.index; rows = []; skipped = []
    for e in ev.itertuples():
        i = sess.searchsorted(e.date) - 1                       # last session before the effective date
        if i < 0 or i + 60 >= len(sess): skipped.append((e.rem, "dates")); continue
        d0 = sess[i]; px = alpaca_daily(e.rem, d0 - pd.Timedelta(days=10), sess[i + 60] + pd.Timedelta(days=1)); time.sleep(0.32)
        if px.empty or d0 not in px.index: skipped.append((e.rem, "no price at entry")); continue
        rec = dict(ticker=e.rem, eff=e.date.date(), entry=d0.date())
        for n in (20, 60):
            d1 = sess[i + n]; last = px[px.index <= d1]
            r = last.iloc[-1] / px[d0] - 1
            rec[f"r{n}"] = r - (spy[d1] / spy[d0] - 1) - 2 * 0.001
            rec[f"m{n}"] = r - (ijh[d1] / ijh[d0] - 1) - 2 * 0.001
            rec[f"stopped{n}"] = last.index[-1] < d1
        rows.append(rec)
    x = pd.DataFrame(rows); x.to_csv(ROOT / "data/research/removal_trades.csv", index=False)
    print(f"{len(ev)} market-cap removals 2016-01..2026-11, {len(x)} traded, skipped {len(skipped)}: {skipped}")
    print(f"stopped trading inside 20 sessions: {int(x.stopped20.sum())}")
    lo, hi = date_interval(x.r20.to_numpy(), x.eff.astype(str).to_numpy())
    a = x[pd.to_datetime(x.eff) < "2021-01-01"].r20.mean(); b = x[pd.to_datetime(x.eff) >= "2021-01-01"].r20.mean()
    print(f"R main: 20 sessions vs SPY after costs: mean {x.r20.mean():+.2%} (median {x.r20.median():+.2%}, hit {np.mean(x.r20 > 0):.0%}), "
          f"90% by dates {lo:+.2%} .. {hi:+.2%};  2016-2020 {a:+.2%}, 2021-2026 {b:+.2%}")
    ok = x.r20.mean() >= 0.01 and lo > 0 and a > 0 and b > 0
    print("R VERDICT:", "PASS" if ok else "FAIL")
    print(f"reported only: 60 sessions vs SPY {x.r60.mean():+.2%};  20 vs IJH {x.m20.mean():+.2%};  60 vs IJH {x.m60.mean():+.2%}")
    print(x.groupby(pd.to_datetime(x.eff).dt.year).r20.agg(["count", "mean"]).round(4).T.to_string())

# ------------------------------------------------------------------ D: around scheduled Fed decisions
FED = ROOT / "data/research/fomc_statement_days.csv"

def fomc_days() -> list[pd.Timestamp]:
    if FED.exists(): return [pd.Timestamp(d) for d in pd.read_csv(FED).day]
    ua = {"User-Agent": "Mozilla/5.0 (research script)"}; days = []
    for y in range(2008, 2021):
        s = requests.get(f"https://www.federalreserve.gov/monetarypolicy/fomchistorical{y}.htm", headers=ua, timeout=30).text
        for h in re.findall(r"<h5[^>]*>(.*?)</h5>", s, re.S):
            h = re.sub(r"\s+", " ", re.sub("<[^>]+>", "", h)).strip()
            if " Meeting" not in h or "unscheduled" in h or "cancelled" in h: continue
            m = re.match(r"(\w+)(?:/(\w+))? (\d+)(?:-(\d+))?", h)          # "April/May 30-1": the statement is on the last day
            days.append(pd.Timestamp(f"{m[2] or m[1]} {m[4] or m[3]} {y}"))
    s = requests.get("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", headers=ua, timeout=30).text
    days += [pd.Timestamp(d) for d in sorted(set(re.findall(r"monetary(\d{8})a\.htm", s))) if d != "20250822"]  # 08-22: framework note, no meeting
    days = sorted(d for d in set(days) if d < pd.Timestamp("2026-12-25"))
    pd.DataFrame({"day": [d.date() for d in days]}).to_csv(FED, index=False); return days

def run_fed():
    days = fomc_days(); close, cash = load(["SPY"], start="2007-06-01")
    print("statement days per year:", pd.Series(days).dt.year.value_counts().sort_index().to_dict())
    r = close.SPY.pct_change(fill_method=None); rows = []
    for d in days:
        if d not in r.index: print("  not a session:", d.date()); continue
        rows.append(dict(day=d, ex=r[d] - cash[d] - 2 * COST))
    x = pd.DataFrame(rows).set_index("day").ex
    def show(lab, v): print(f"  {lab:24} n={len(v):3}  mean {v.mean():+.3%}  t={v.mean() / v.std() * np.sqrt(len(v)):+.2f}  hit {np.mean(v > 0):.0%}")
    main = x[x.index >= "2015-07-01"]; a = main[main.index < "2021-01-01"]; b = main[main.index >= "2021-01-01"]
    show("D main 2015-07..2026", main); show("  2015-07..2020", a); show("  2021-2026", b); show("reported: 2008..2015-06", x[x.index < "2015-07-01"])
    t = main.mean() / main.std() * np.sqrt(len(main))
    print("D VERDICT:", "PASS" if main.mean() >= 0.0015 and t >= 2 and a.mean() > 0 and b.mean() > 0 else "FAIL")
    allday = (close.SPY.pct_change(fill_method=None) - cash)[close.index >= "2015-07-01"]
    print(f"  (for scale: an average SPY day 2015-07+ minus cash: {allday.mean():+.3%})")
    try: fed_2pm([d for d in days if d >= pd.Timestamp("2016-01-04")], close.SPY)
    except Exception as e: print("  14:00 version not run:", e)

def fed_2pm(days, spy_close):
    from market_agent.broker import AlpacaPaper
    h = AlpacaPaper().h; v = []
    for d in days:
        p = dict(timeframe="1Min", start=f"{d.date()}T17:00:00Z", end=f"{d.date()}T20:00:00Z", adjustment="all", feed="sip", limit=1000)
        j = requests.get("https://data.alpaca.markets/v2/stocks/SPY/bars", headers=h, params=p, timeout=60).json(); time.sleep(0.32)
        b = pd.DataFrame(j.get("bars") or [])
        if b.empty: continue
        b["t"] = pd.to_datetime(b.t).dt.tz_convert("America/New_York"); b = b[b.t.dt.strftime("%H:%M") < "14:00"]
        prev = spy_close.index[spy_close.index.get_loc(d) - 1]
        pre = alpaca_daily("SPY", prev, prev + pd.Timedelta(days=1)); time.sleep(0.32)
        if b.empty or pre.empty: continue
        v.append(b.c.iloc[-1] / pre.iloc[-1] - 1 - 2 * COST)
    v = pd.Series(v); print(f"  reported: exit 14:00 ET 2016+  n={len(v)}  mean {v.mean():+.3%}  t={v.mean() / v.std() * np.sqrt(len(v)):+.2f}")

# ------------------------------------------------------------------ T: SPY with a 200-day exit
def run_trend():
    close, cash = load(["SPY"], start="1993-01-29"); spy = close.SPY.dropna(); cash = cash.reindex(spy.index).fillna(0)
    r = spy.pct_change().fillna(0); above = spy > spy.rolling(200).mean()
    me = spy.index.to_series().groupby(spy.index.to_period("M")).transform("max") == spy.index.to_series()
    out = {"SPY": r}; sw = {}
    for name, sig in (("T1 daily", above), ("T2 monthly", above.where(me).ffill())):
        pos = sig.shift(1).fillna(True).astype(float)            # decided at a close, held from the next session
        out[name] = pos * r + (1 - pos) * cash - pos.diff().abs().fillna(0) * COST
        sw[name] = float(pos[pos.index >= '1994-01-01'].diff().abs().sum() / 33)
    res = {}
    for start in ("1994-01-01", "2008-01-01"):
        for k, v in out.items(): res[(k, start)] = stats(v, start)
    for k, v in out.items(): res[(k, "2022")] = stats(v, "2022-01-01")
    for k in out:
        print(f"  {k:11}  1994+: {res[(k,'1994-01-01')]['cagr']:5.1%} maxDD {res[(k,'1994-01-01')]['dd']:6.1%}   "
              f"2008+: {res[(k,'2008-01-01')]['cagr']:5.1%} maxDD {res[(k,'2008-01-01')]['dd']:6.1%}   since 2022: {res[(k,'2022')]['cagr']:5.1%}"
              + (f"   trades/yr {sw[k]:.1f}" if k in sw else ""))
    for k in ("T1 daily", "T2 monthly"):
        worth = all(res[(k, s)]["cagr"] >= res[("SPY", s)]["cagr"] - 0.010 and res[(k, s)]["dd"] >= res[("SPY", s)]["dd"] + 0.10
                    for s in ("1994-01-01", "2008-01-01")) and res[(k, "2022")]["cagr"] >= res[("SPY", "2022")]["cagr"] - 0.015
        beats = worth and all(res[(k, s)]["cagr"] > res[("SPY", s)]["cagr"] for s in ("1994-01-01", "2008-01-01"))
        print(f"  {k} VERDICT: {'BEATS THE INDEX' if beats else 'WORTH IT (less drop, near the return)' if worth else 'FAIL'}")
    y = pd.DataFrame(out)[lambda d: d.index >= "2000-01-01"].groupby(lambda d: d.year).apply(lambda x: (1 + x).prod() - 1)
    print((y * 100).round(0).astype(int).T.to_string())

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("test", choices=["mix", "factors", "removal", "fed", "trend"]); a = ap.parse_args()
    dict(mix=run_mix, factors=run_factors, removal=run_removal, fed=run_fed, trend=run_trend)[a.test]()
