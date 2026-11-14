"""Catalyst extractor: DeepSeek reads ONE news item and returns structured catalysts.
Every answer passes a plain-code verifier; anything unverifiable is rejected and logged, never stored as a catalyst.
"""
from __future__ import annotations
import json, re
from datetime import datetime, timezone
import pandas as pd
from .. import llm

PROMPT_VERSION = "v3"   # v2: ticker must be the subject; added financing event. v3: SEC 8-K filing / press-release text
EVENTS = ["earnings", "guidance", "analyst", "m&a", "legal", "regulatory", "management", "product",
          "capital_return", "financing", "macro", "restructuring", "other"]
DIRECTIONS = ["positive", "negative", "neutral"]
HORIZONS = ["days", "weeks", "months"]

SYSTEM = f"""You are a careful financial news analyst. You receive ONE news item (title, summary, source, linked tickers).
Identify concrete catalysts that could move a linked stock's price over the next days to weeks.
Use ONLY the text provided. Do not use outside knowledge of what happened later. Do not predict prices.
Reply with JSON only, exactly this shape:
{{"catalysts": [{{"ticker": "<one of the linked tickers>", "event": "<one of {EVENTS}>",
  "direction": "<positive|negative|neutral>", "magnitude": <integer 1-5, 1 minor, 5 major>,
  "horizon": "<days|weeks|months>", "confidence": <number 0-1>,
  "evidence_quote": "<exact words copied from the title or summary, at least 8 characters>",
  "reason": "<one short sentence>"}}]}}
Rules: if the item is opinion, promotion, a listicle ("stocks to buy", "should you buy"), or has no concrete company
event, return {{"catalysts": []}}. If direction is unclear use "neutral". At most 3 catalysts.
The company must be the SUBJECT of the event, not just named in passing or listed among peers. If the item is really about a
different company (for example an analyst at a linked bank rating another stock, or a market-wide story), return {{"catalysts": []}}.
The source may be an SEC 8-K filing: then you also get the filing or press-release text. For earnings releases judge the
reported results against any stated outlook. Routine filings (credit-agreement amendments, at-the-market or distribution
programs, shelf registrations, board-size changes, director elections, ordinary-course contracts) have no catalyst.
Event guide: capital_return = dividends, buybacks and other cash paid TO shareholders; financing = the company RAISING money
(bond or note offerings, convertibles, share sales, credit lines); analyst = a rating or price-target change by a broker;
guidance = the company's own outlook; a routine dividend that is not raised or cut is neutral."""

PROMO = re.compile(r"(?i)\b(should you|is it (a )?(good )?(time to )?buy|here'?s why|top \d+|best (stocks|etfs)|stocks? to buy|"
                   r"dividend kings?|ways to|things to know|what to know|buy now|can .* stock (fall|rise|double))\b")

_GENERIC_FIRST = {"american", "united", "general", "first", "national", "global", "public", "southern", "western",
                  "dollar", "regions", "live", "mid", "new", "bank", "the"}
_names: dict[str, str] = {}

def _company_names(con) -> dict[str, str]:
    if not _names:
        _names.update(dict(con.execute("""SELECT ticker, name FROM universe
            QUALIFY row_number() OVER (PARTITION BY ticker ORDER BY ingested_at DESC)=1""").fetchall()))
    return _names

def mentions(text: str, ticker: str, name: str | None) -> bool:
    """Is this company actually named in the text? (ticker in brackets/cashtag/caps, or its distinctive first name word)"""
    t = re.escape(ticker)
    if re.search(rf"[(:$]\s*{t}\s*[):,]|\${t}\b", text): return True
    if len(ticker) >= 2 and re.search(rf"(?<![A-Za-z]){t}(?![A-Za-z])", text): return True      # CAPS symbol, case-sensitive
    words = [w for w in re.sub(r"[,.()!]", " ", name or "").split()
             if w.lower() not in ("inc", "corp", "corporation", "company", "companies", "co", "the", "holdings", "group", "plc", "ltd", "class")]
    if not words: return False
    first = words[0]
    if len(first) >= 4 and first.lower() not in _GENERIC_FIRST and re.search(rf"(?<![A-Za-z]){re.escape(first)}(?![A-Za-z])", text): return True
    full = " ".join(words[:2])
    return len(words) > 1 and full.lower() in text.lower()

def about_tickers(con, title: str, summary: str, tickers) -> list[str]:
    """Keep only linked tickers whose company is actually named in the item."""
    text = f"{title}. {summary or ''}"; names = _company_names(con)
    return [t for t in tickers if mentions(text, t, names.get(t))]

def ensure_tables(con):
    llm.ensure_tables(con)
    con.execute("""CREATE TABLE IF NOT EXISTS catalysts (doc_id VARCHAR, ticker VARCHAR, event VARCHAR, direction VARCHAR,
        magnitude INTEGER, horizon VARCHAR, confidence DOUBLE, quote VARCHAR, reason VARCHAR, model VARCHAR,
        prompt_version VARCHAR, extracted_at TIMESTAMP, PRIMARY KEY (doc_id, ticker, event, model, prompt_version))""")
    con.execute("""CREATE TABLE IF NOT EXISTS catalyst_runs (doc_id VARCHAR, model VARCHAR, prompt_version VARCHAR,
        n_valid INTEGER, n_rejected INTEGER, ts TIMESTAMP, PRIMARY KEY (doc_id, model, prompt_version))""")
    con.execute("CREATE TABLE IF NOT EXISTS catalyst_rejects (doc_id VARCHAR, model VARCHAR, reason VARCHAR, raw VARCHAR, ts TIMESTAMP)")

def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", " ", (s or "").lower()).strip()

def verify(raw_text: str, doc_text: str, linked: list[str]) -> tuple[list[dict], list[str]]:
    """Return (valid catalyst dicts, reasons for rejection). Pure function, unit-tested."""
    try: obj = json.loads(raw_text)
    except Exception: return [], ["not valid JSON"]
    items = obj.get("catalysts") if isinstance(obj, dict) else None
    if not isinstance(items, list): return [], ["missing 'catalysts' list"]
    ok, bad, haystack = [], [], _norm(doc_text)
    for c in items[:3]:
        try:
            if c["ticker"] not in linked: bad.append(f"ticker {c.get('ticker')} not linked to this item"); continue
            if c["event"] not in EVENTS: bad.append(f"bad event {c['event']}"); continue
            if c["direction"] not in DIRECTIONS: bad.append(f"bad direction {c['direction']}"); continue
            if c["horizon"] not in HORIZONS: bad.append(f"bad horizon {c['horizon']}"); continue
            m = int(c["magnitude"]); cf = float(c["confidence"])
            if not (1 <= m <= 5 and 0 <= cf <= 1): bad.append("magnitude/confidence out of range"); continue
            q = str(c["evidence_quote"])
            if len(_norm(q)) < 8: bad.append("quote too short"); continue
            if _norm(q) not in haystack: bad.append("quote NOT found in source text"); continue
            ok.append(dict(ticker=c["ticker"], event=c["event"], direction=c["direction"], magnitude=m, horizon=c["horizon"],
                           confidence=cf, quote=q, reason=str(c.get("reason", ""))[:300]))
        except Exception as e:
            bad.append(f"malformed item ({type(e).__name__})")
    return ok, bad

def _body(d) -> str:
    b = getattr(d, "body", None)
    return b if isinstance(b, str) else ""

def build_messages(d, tickers=None) -> list[dict]:
    tickers = list(d.tickers) if tickers is None else tickers
    user = (f"Source: {d.source}\nPublished: {d.published_at}\nLinked tickers: {tickers}\n"
            f"Title: {d.title}\nSummary: {(d.summary or '')[:800]}"
            + (f"\nFiling text: {_body(d)[:3000]}" if _body(d) else ""))
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]

def extract(con, d, tier: str, purpose="extract", notify=None, store=True) -> dict:
    """Run one document through one model tier. Stores verified catalysts + run record."""
    model = llm.CFG["models"][tier]; now = datetime.now(timezone.utc).replace(tzinfo=None)
    linked = about_tickers(con, d.title, d.summary, d.tickers)
    if not linked:                       # the item never names any linked company: skip the LLM call, free and safe
        if store: con.execute("INSERT OR REPLACE INTO catalyst_runs VALUES (?,?,?,?,?,?)", [d.doc_id, model, PROMPT_VERSION, 0, 0, now])
        return dict(valid=[], rejected=[], cost=0.0, cached=False, skipped="no linked company named")
    r = llm.chat(con, tier, build_messages(d, linked), purpose, max_tokens=800, thinking=False, notify=notify)
    ok, bad = verify(r["text"], f"{d.title} {d.summary or ''} {_body(d)[:3000]}", linked)
    if store:
        for c in ok:
            con.execute("INSERT OR REPLACE INTO catalysts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        [d.doc_id, c["ticker"], c["event"], c["direction"], c["magnitude"], c["horizon"], c["confidence"],
                         c["quote"], c["reason"], model, PROMPT_VERSION, now])
        for why in bad:
            con.execute("INSERT INTO catalyst_rejects VALUES (?,?,?,?,?)", [d.doc_id, model, why, r["text"][:500], now])
        con.execute("INSERT OR REPLACE INTO catalyst_runs VALUES (?,?,?,?,?,?)", [d.doc_id, model, PROMPT_VERSION, len(ok), len(bad), now])
    return dict(valid=ok, rejected=bad, cost=r["cost_usd"], cached=r["cached"])

def candidates(con, limit: int, tier: str, hours: int | None = None, order="recent") -> pd.DataFrame:
    """News items linked to S&P 500 tickers, one per story, not yet processed by this model+prompt."""
    model = llm.CFG["models"][tier]
    where = "AND d.published_at >= now()::TIMESTAMP - to_hours(%d)" % hours if hours else ""
    df = con.execute(f"""SELECT d.doc_id, d.source, d.title, d.summary, d.tickers, d.published_at, d.event_type, b.body
        FROM documents d LEFT JOIN doc_bodies b USING (doc_id)
        WHERE len(d.tickers)>0 AND d.dup_group=d.doc_id {where}
        AND (d.source_type='news' OR (d.source='sec_8-K' AND length(coalesce(b.body,''))>200))
        AND NOT EXISTS (SELECT 1 FROM catalyst_runs r WHERE r.doc_id=d.doc_id AND r.model=? AND r.prompt_version=?)
        ORDER BY (d.source='sec_8-K') DESC, d.published_at DESC""", [model, PROMPT_VERSION]).df()
    df = df[~df.title.map(lambda t: bool(PROMO.search(t or "")))]
    return df.head(limit)
