"""Text cleaning, ticker linking, event classification, embeddings."""
from __future__ import annotations
import html, re
from pathlib import Path
import numpy as np

# ---------------------------------------------------------------- cleaning
def clean(s: str | None) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()

# ---------------------------------------------------------------- ticker linking
_SUFFIX = {"inc", "inc.", "corp", "corp.", "corporation", "company", "co", "co.", "holdings", "holding",
           "ltd", "ltd.", "plc", "group", "the", "class", "a", "b", "c", "&", "technologies", "technology",
           "incorporated", "limited", "n.v.", "s.a.", "ag"}
# one-word company names that are also common words -> never link on name alone
_STOP = {"Target", "Best", "General", "American", "United", "Western", "First", "Southern", "National",
         "Public", "Global", "Ross", "Regions", "Dollar", "Mosaic", "Match", "Block", "Live", "Mid",
         "Corning", "Kraft", "Allegion", "Sealed", "Paycom", "Brown", "Hormel", "Cboe", "Copart",
         "Healthpeak", "Trade", "Franklin", "Principal", "Ventas", "Visa", "Fox", "News", "Waste"}

def build_aliases(universe: list[tuple[str, str]]) -> dict[str, list[str]]:
    """[(ticker, company name)] -> {alias string as it appears in text: [tickers]}"""
    al: dict[str, list[str]] = {}
    for tkr, name in universe:
        words = [w for w in re.sub(r"[,]", "", name or "").split() if w.lower() not in _SUFFIX]
        if not words: continue
        alias = " ".join(words)
        if len(words) == 1 and (len(alias) < 4 or alias in _STOP): continue
        if alias in _STOP: continue
        al.setdefault(alias, [])
        if tkr not in al[alias]: al[alias].append(tkr)
    return al

class Linker:
    def __init__(self, universe: list[tuple[str, str]]):
        self.tickers = {t for t, _ in universe}
        self.aliases = build_aliases(universe)
        # longest alias first so "Bank of America" wins over shorter overlaps
        pat = "|".join(re.escape(a) for a in sorted(self.aliases, key=len, reverse=True))
        self.name_re = re.compile(r"(?<![A-Za-z])(" + pat + r")(?![A-Za-z])")
        self.cash_re = re.compile(r"\$([A-Z]{1,5}(?:\.[A-Z])?)\b")
        self.exch_re = re.compile(r"\((?:NASDAQ|Nasdaq|NYSE|NYSE American|NYSE Arca)\s*[:\s]\s*([A-Z]{1,5}(?:[.-][A-Z])?)\)")

    def link(self, text: str) -> tuple[list[str], str | None]:
        found: dict[str, str] = {}
        for m in self.exch_re.finditer(text):
            t = m.group(1).replace(".", "-")
            if t in self.tickers: found[t] = "exchange_tag"
        for m in self.cash_re.finditer(text):
            t = m.group(1).replace(".", "-")
            if t in self.tickers: found.setdefault(t, "cashtag")
        for m in self.name_re.finditer(text):
            for t in self.aliases[m.group(1)]: found.setdefault(t, "name")
        if not found: return [], None
        order = ["exchange_tag", "cashtag", "name"]
        return sorted(found), min(found.values(), key=order.index)

# ---------------------------------------------------------------- event types
_EVENT_RULES = [
    ("bankruptcy", r"bankruptcy|chapter 11|insolven"),
    ("earnings", r"\bearnings\b|quarterly results|\bEPS\b|results of operations|beats? estimates|misses? estimates|revenue (?:rose|fell|jumped|tops)"),
    ("guidance", r"guidance|outlook|forecast|raises? (?:its )?(?:full-year|annual)|cuts? (?:its )?(?:full-year|annual)"),
    ("m&a", r"acqui(?:re|sition|res)|merger|takeover|buyout|to buy |agrees to buy|deal to"),
    ("analyst", r"upgrade|downgrade|price target|initiates coverage|reiterat|overweight|underweight|outperform"),
    ("regulatory", r"\bFDA\b|approval|clinical trial|antitrust|\bFTC\b|\bDOJ\b|recall"),
    ("legal", r"lawsuit|sued|settle(?:ment|s)|probe|investigation|subpoena|class action"),
    ("capital_return", r"dividend|buyback|repurchase|stock split"),
    ("restructuring", r"layoff|job cuts|restructuring|cuts? jobs|workforce reduction"),
    ("management", r"\bCEO\b.*(?:resign|step|appoint|named|replace)|resigns|appoints|steps down"),
    ("offering", r"public offering|secondary offering|convertible notes|raises \$"),
    ("macro_fed", r"\bFed\b|FOMC|Federal Reserve|rate (?:cut|hike|decision)|Powell"),
    ("macro_data", r"\bCPI\b|inflation|jobs report|payrolls|unemployment|\bGDP\b|retail sales|PPI"),
]
_EVENT_RE = [(n, re.compile(p, re.I if n != "earnings" else 0)) for n, p in _EVENT_RULES]
_SEC_ITEMS = {"2.02": "earnings", "1.03": "bankruptcy", "2.01": "m&a", "1.01": "material_agreement",
              "5.02": "management", "7.01": "reg_fd", "3.02": "offering", "2.05": "restructuring",
              "4.02": "accounting_restatement", "8.01": "other_event"}

def classify(title: str, summary: str, source: str) -> str:
    text = f"{title}. {summary}"
    if source.startswith("sec_"):
        items = re.findall(r"Item (\d\.\d\d)", text)
        for pri in ["4.02", "1.03", "2.02", "2.01", "5.02", "2.05", "1.01", "3.02"]:
            if pri in items: return _SEC_ITEMS[pri]
        if source in ("sec_10-K", "sec_10-Q"): return "periodic_report"
    for name, rx in _EVENT_RE:
        if rx.search(text): return name
    return "general"

RELIABILITY = {"sec_8-K": 1.0, "sec_10-K": 1.0, "sec_10-Q": 1.0, "fed_press": 1.0, "fred": 1.0,
               "cnbc_top": 0.7, "cnbc_invest": 0.7, "mw_top": 0.7, "mw_pulse": 0.7, "yahoo_ticker": 0.6}

# ---------------------------------------------------------------- embeddings
MODEL = "BAAI/bge-small-en-v1.5"
_emb = None

def embed(texts: list[str]) -> np.ndarray:
    global _emb
    if _emb is None:
        from fastembed import TextEmbedding
        cache = Path(__file__).resolve().parents[3] / "data" / "models"
        _emb = TextEmbedding(model_name=MODEL, cache_dir=str(cache))
    v = np.array(list(_emb.embed(texts)), dtype=np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)
