"""Source fetchers. Each returns a list of RawDoc. No LLM, no interpretation here."""
from __future__ import annotations
import re, threading, time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
import feedparser, requests
from .. import env
from .enrich import clean

@dataclass
class RawDoc:
    source: str
    source_type: str
    title: str
    summary: str
    url: str
    published_at: datetime | None
    tickers: list[str] = field(default_factory=list)
    link_method: str | None = None

RSS = {
    "cnbc_top":    "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
    "cnbc_invest": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839069",
    "mw_top":      "https://feeds.content.dowjones.io/public/rss/mw_topstories",
    "mw_pulse":    "https://feeds.content.dowjones.io/public/rss/mw_marketpulse",
    "fed_press":   "https://www.federalreserve.gov/feeds/press_all.xml",
}
YAHOO = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={t}&region=US&lang=en-US"
UA_GENERIC = "MarketAgentResearch"

def _dt(e) -> datetime | None:
    for k in ("published_parsed", "updated_parsed"):
        t = e.get(k)
        if t: return datetime(*t[:6])          # feedparser gives UTC
    return None

def _get(url, ua=UA_GENERIC, **kw):
    r = requests.get(url, headers={"User-Agent": ua}, timeout=25, **kw)
    r.raise_for_status(); return r

def parse_feed(content: bytes, source: str, source_type="news", tickers=None, link=None) -> list[RawDoc]:
    out = []
    for e in feedparser.parse(content).entries:
        title = clean(e.get("title"))
        if not title: continue
        out.append(RawDoc(source, source_type, title, clean(e.get("summary", "")), e.get("link", ""),
                          _dt(e), list(tickers or []), link if tickers else None))
    return out

def fetch_rss(name: str) -> list[RawDoc]:
    return parse_feed(_get(RSS[name]).content, name)

def fetch_yahoo(tickers: list[str], workers=6) -> tuple[list[RawDoc], list[str]]:
    docs, failed = [], []
    def one(t):
        time.sleep(0.15)
        try: return t, parse_feed(_get(YAHOO.format(t=t)).content, "yahoo_ticker", tickers=[t], link="feed")
        except Exception: return t, None
    with ThreadPoolExecutor(workers) as ex:
        for t, d in ex.map(one, tickers):
            (failed.append(t) if d is None else docs.extend(d))
    return docs, failed

# ------------------------------------------------------------------ SEC EDGAR
def sec_agent() -> str | None:
    """SEC requires a descriptive User-Agent WITH contact info; set SEC_USER_AGENT in .env."""
    return env.get("SEC_USER_AGENT") or None

def sec_cik_map(ua: str) -> dict[int, str]:
    j = _get("https://www.sec.gov/files/company_tickers.json", ua=ua).json()
    return {int(v["cik_str"]): v["ticker"].replace(".", "-") for v in j.values()}

SEC_ITEMS = {"1.01": "Entry into a Material Definitive Agreement", "1.02": "Termination of a Material Agreement",
             "1.03": "Bankruptcy or Receivership", "2.01": "Completion of Acquisition or Disposition of Assets",
             "2.02": "Results of Operations and Financial Condition", "2.03": "Creation of a Direct Financial Obligation",
             "2.05": "Costs Associated with Exit or Disposal Activities", "2.06": "Material Impairments",
             "3.01": "Notice of Delisting", "3.02": "Unregistered Sales of Equity Securities",
             "4.02": "Non-Reliance on Previously Issued Financial Statements",
             "5.01": "Changes in Control of Registrant", "5.02": "Departure/Appointment of Directors or Officers",
             "5.07": "Submission of Matters to a Vote of Security Holders", "7.01": "Regulation FD Disclosure",
             "8.01": "Other Events", "9.01": "Financial Statements and Exhibits"}

def sec_cik_tickers(ua: str, universe_tickers: set[str]) -> dict[int, list[str]]:
    """CIK -> [S&P 500 tickers]. Share classes (GOOG/GOOGL) share one CIK."""
    j = _get("https://www.sec.gov/files/company_tickers.json", ua=ua).json()
    out: dict[int, list[str]] = {}
    for v in j.values():
        t = v["ticker"].replace(".", "-")
        if t in universe_tickers: out.setdefault(int(v["cik_str"]), []).append(t)
    return out

def parse_sec_submissions(j: dict, tickers: list[str], forms=("8-K", "10-K", "10-Q"),
                          since: datetime | None = None) -> list[RawDoc]:
    r = j.get("filings", {}).get("recent", {})
    cik = int(j["cik"]); name = j.get("name", "")
    out = []
    for i, form in enumerate(r.get("form", [])):
        if form not in forms: continue
        acc = r["accessionNumber"][i]
        ts = r["acceptanceDateTime"][i] if r.get("acceptanceDateTime") else r["filingDate"][i]
        pub = datetime.fromisoformat(ts.replace("Z", "+00:00")).replace(tzinfo=None)
        if since and pub < since: continue
        items = [x.strip() for x in (r["items"][i] if r.get("items") else "").split(",") if x.strip()]
        summ = "; ".join(f"Item {x}: {SEC_ITEMS.get(x, '')}".strip() for x in items)
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{r['primaryDocument'][i]}"
        out.append(RawDoc(f"sec_{form}", "filing", f"{form} - {name} ({', '.join(tickers)})", summ, url, pub,
                          list(tickers), "sec_cik"))
    return out

def fetch_sec_company(cik: int, tickers: list[str], ua: str, since: datetime | None = None) -> list[RawDoc]:
    time.sleep(0.12)                                       # stay under SEC's 10 req/s limit
    j = _get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", ua=ua).json()
    return parse_sec_submissions(j, tickers, since=since)

def fetch_sec_all(cik_map: dict[int, list[str]], ua: str, since: datetime) -> tuple[list[RawDoc], int]:
    docs, failed = [], 0
    for cik, tk in cik_map.items():
        try: docs.extend(fetch_sec_company(cik, tk, ua, since))
        except Exception: failed += 1
    return docs, failed

# ------------------------------------------------------------------ FRED
FRED_SERIES = {"DFF": "Fed funds rate", "DGS2": "2y Treasury", "DGS10": "10y Treasury", "T10Y2Y": "10y-2y spread",
               "CPIAUCSL": "CPI", "CPILFESL": "Core CPI", "UNRATE": "Unemployment", "PAYEMS": "Nonfarm payrolls",
               "ICSA": "Initial claims", "DCOILWTICO": "WTI oil", "DTWEXBGS": "Dollar index (broad)",
               "BAMLH0A0HYM2": "High-yield spread"}

def fetch_fred(series_id: str, key: str, start="2015-01-01") -> list[tuple]:
    r = requests.get("https://api.stlouisfed.org/fred/series/observations", timeout=30,
                     params={"series_id": series_id, "api_key": key, "file_type": "json",
                             "observation_start": start})
    r.raise_for_status()
    return [(o["date"], float(o["value"])) for o in r.json()["observations"] if o["value"] not in (".", "")]


# ------------------------------------------------------------------ parallel SEC pass (docs + earnings events)
_rl_lock, _rl_last = threading.Lock(), [0.0]

def _get_limited(url: str, ua: str) -> dict:
    with _rl_lock:                                        # global limiter: ~8 requests/second across threads
        wait = _rl_last[0] + 0.125 - time.time()
        if wait > 0: time.sleep(wait)
        _rl_last[0] = time.time()
    r = requests.get(url, headers={"User-Agent": ua}, timeout=30); r.raise_for_status(); return r.json()

def earnings_events(j: dict, tickers: list[str], since: datetime | None = None) -> list[tuple]:
    r = j.get("filings", {}).get("recent", {}); cik = int(j["cik"]); out = []
    for i, form in enumerate(r.get("form", [])):
        items = r["items"][i] if r.get("items") else ""
        if form != "8-K" or "2.02" not in items.split(","): continue
        pub = datetime.fromisoformat(r["acceptanceDateTime"][i].replace("Z", "+00:00")).replace(tzinfo=None)
        if since and pub < since: continue
        out.append((tickers[0], ",".join(tickers), cik, r["accessionNumber"][i], r["filingDate"][i], pub, items))
    return out

def fetch_sec_recent(cik_map: dict[int, list[str]], ua: str, since: datetime, workers=4):
    """One pass over every company's recent filings -> (docs, earnings_event_rows, failed_count)."""
    from concurrent.futures import ThreadPoolExecutor
    def one(item):
        cik, tk = item
        try:
            j = _get_limited(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", ua)
            return parse_sec_submissions(j, tk, since=since), earnings_events(j, tk, since), 0
        except Exception:
            return [], [], 1
    docs, ev, failed = [], [], 0
    with ThreadPoolExecutor(workers) as ex:
        for d, e, f in ex.map(one, cik_map.items()):
            docs += d; ev += e; failed += f
    return docs, ev, failed


# ------------------------------------------------------------------ SEC filing text (press releases)
import re as _re

def _get_text_limited(url: str, ua: str) -> str:
    with _rl_lock:
        wait = _rl_last[0] + 0.125 - time.time()
        if wait > 0: time.sleep(wait)
        _rl_last[0] = time.time()
    r = requests.get(url, headers={"User-Agent": ua}, timeout=30); r.raise_for_status(); return r.text

def pick_exhibit(names: list[str]) -> str | None:
    """The earnings/press-release exhibit (EX-99.1) of an 8-K, if it has one."""
    ok = [n for n in names if n.lower().endswith((".htm", ".html", ".txt")) and _re.search(r"(?i)ex-?99[._-]?1|exhibit[_-]?99|ex99", n)]
    return sorted(ok)[0] if ok else None

def strip_cover(text: str) -> str:
    """8-K main documents open with a long cover page; start at the first 'Item x.xx' heading."""
    m = _re.search(r"Item\s+\d\.\d\d", text)
    return text[m.start():] if m else text

def filing_text(url_primary: str, ua: str, max_chars=4000) -> tuple[str, str]:
    """(kind, text) for one 8-K: the EX-99.1 press release when present, else the filing's own body."""
    from .enrich import clean
    base, primary = url_primary.rsplit("/", 1)
    try:
        names = [i["name"] for i in _get_limited(base + "/index.json", ua)["directory"]["item"]]
    except Exception:
        names = []
    ex = pick_exhibit(names)
    txt = clean(_get_text_limited(f"{base}/{ex or primary}", ua))
    return ("press_release", txt[:max_chars]) if ex else ("filing", strip_cover(txt)[:max_chars])
