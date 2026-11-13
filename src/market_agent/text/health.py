"""Freshness monitor: the worst failure is a source that silently stops delivering."""
import pandas as pd
from .store import now_utc

# max hours (weekend hours excluded) a source may go without a NEW document
MAX_STALE_H = {"cnbc_top": 6, "cnbc_invest": 12, "mw_top": 12, "mw_pulse": 24, "fed_press": 24 * 10,
               "yahoo_ticker": 8, "sec_8-K": 24, "sec_10-K": 24 * 45, "sec_10-Q": 24 * 21}
# one ingest job feeds several sources
JOB_OF = {"sec_10-K": "sec_8-K", "sec_10-Q": "sec_8-K"}

def _hours_excl_weekend(a: pd.Timestamp, b: pd.Timestamp) -> float:
    """Hours that count toward staleness: weekdays, 11:00-23:00 UTC (7am-7pm ET). Quiet overnight hours are ignored."""
    hrs = pd.date_range(a.floor("h"), b.floor("h"), freq="h")
    return float(((hrs.dayofweek < 5) & (hrs.hour >= 11) & (hrs.hour < 23)).sum())

def report(con) -> pd.DataFrame:
    now = pd.Timestamp(now_utc())
    docs = con.execute("""SELECT source, max(ingested_at) last_ingested, max(published_at) last_published,
                          count(*) FILTER (WHERE ingested_at >= now()::TIMESTAMP - INTERVAL 24 HOUR) docs_24h,
                          count(*) total FROM documents GROUP BY 1""").df().set_index("source")
    runs = con.execute("""SELECT replace(job,'text:','') source, status last_status, finished_at last_run, detail
                          FROM ingest_log WHERE job LIKE 'text:%'
                          QUALIFY row_number() OVER (PARTITION BY job ORDER BY finished_at DESC)=1""").df().set_index("source")
    rows = []
    for s, lim in MAX_STALE_H.items():
        d = docs.loc[s] if s in docs.index else None
        r = runs.loc[JOB_OF.get(s, s)] if JOB_OF.get(s, s) in runs.index else None
        h = _hours_excl_weekend(pd.Timestamp(d.last_ingested), now) if d is not None else None
        flag = "OK"
        if r is None: flag = "NEVER RUN"
        elif r.last_status != "ok": flag = f"LAST RUN FAILED: {str(r.detail)[:60]}"
        elif _hours_excl_weekend(pd.Timestamp(r.last_run), now) > lim: flag = "RUN OVERDUE"
        elif d is None: flag = "NO DOCS EVER"
        elif h > lim: flag = f"STALE {h:.0f}h > {lim}h"
        rows.append(dict(source=s, status=flag, last_new_doc=None if d is None else d.last_ingested,
                         docs_24h=None if d is None else int(d.docs_24h), total=None if d is None else int(d.total)))
    return pd.DataFrame(rows)
