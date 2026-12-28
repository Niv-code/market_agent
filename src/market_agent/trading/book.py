"""Who owns what in the account, and the hard limits. Pure functions: no network, so every rule is unit-tested.

Sleeves (parts of the account):
  engine : the market engine (ETFs + crypto), up to 70% of equity
  ideas  : the news agent's stock ideas, up to 30% (3% each)
  cash   : BOXX, where idle money earns interest
  manual : anything else (bought by hand) - never touched, but counted
Dead positions (asset no longer tradable, e.g. AES after its merger: Alpaca paper never completes mergers) are excluded
from equity for sizing and from every cap.
"""
from __future__ import annotations
import uuid
from datetime import datetime, timezone
from pathlib import Path

ENGINE_ETFS = {
    # US indices and sectors
    "SPY": "S&P 500", "QQQ": "נאסד״ק 100", "IWM": "מניות קטנות", "MDY": "מניות בינוניות",
    "XLK": "טכנולוגיה", "XLF": "פיננסים", "XLE": "אנרגיה", "XLV": "בריאות", "XLY": "צריכה", "XLP": "מוצרי צריכה בסיסיים",
    "XLI": "תעשייה", "XLB": "חומרי גלם", "XLU": "שירותים (חשמל ומים)",
    # countries
    "EWJ": "יפן", "EWG": "גרמניה", "EWU": "בריטניה", "EWC": "קנדה", "EWA": "אוסטרליה", "EWZ": "ברזיל", "EWT": "טייוואן",
    "EWY": "קוריאה", "EWH": "הונג קונג", "EWW": "מקסיקו", "EWP": "ספרד", "FXI": "סין", "EZA": "דרום אפריקה", "EWL": "שווייץ",
    "EWQ": "צרפת",
    # bonds
    "IEF": "אג״ח ממשלתי 7–10", "TLT": "אג״ח ממשלתי ארוך", "SHY": "אג״ח ממשלתי קצר", "LQD": "אג״ח קונצרני",
    "HYG": "אג״ח קונצרני בסיכון", "TIP": "אג״ח צמוד מדד", "AGG": "אג״ח כללי", "EMB": "אג״ח שווקים מתעוררים", "MBB": "אג״ח משכנתאות",
    # gold, commodities, real estate
    "GLD": "זהב", "SLV": "כסף", "DBC": "סל סחורות", "USO": "נפט", "DBA": "חקלאות", "VNQ": "נדל״ן",
}
CRYPTO = {"BTC-USD": ("BTC/USD", "ביטקוין"), "ETH-USD": ("ETH/USD", "את׳ריום")}   # price ticker -> (Alpaca order symbol, name)
CASH = "BOXX"

CAPS = dict(engine=0.70, ideas=0.30, idea_each=0.03, crypto=0.15, cash_buffer=0.01, sleeve_stop=0.10)
PIPE_SHARE, PIPE_MAX = 0.05, 3      # a pipeline sleeve gets 5% of the account, taken from the ideas' 30%; at most 3 of them
SLEEVES_FILE = Path(__file__).resolve().parents[3] / "config/sleeves.yaml"

def load_sleeves() -> list[dict]:
    """Pipeline sleeves the user approved (config/sleeves.yaml). Runtime status (on / closing / closed) lives in the state."""
    import yaml
    if not SLEEVES_FILE.exists(): return []
    rows = (yaml.safe_load(SLEEVES_FILE.read_text()) or {}).get("sleeves") or []
    if len(rows) > PIPE_MAX: raise ValueError(f"at most {PIPE_MAX} pipeline sleeves")
    return [dict(r, share=float(r.get("share", PIPE_SHARE))) for r in rows]

def pipe_map(sleeve_ids, registry) -> dict:
    """normalized symbol -> pipeline sleeve id, for the sleeves that still hold or trade."""
    return {norm(u): sid for sid in sleeve_ids for u in registry[sid].universe}

def shares(state: dict, pipeline: dict) -> dict:
    """Share of the account each part may use. pipeline = {sleeve id: share} for sleeves that are on.
    The allocator's changes (state['shares']) override the defaults."""
    over = state.get("shares", {})
    out = {"engine": over.get("engine", CAPS["engine"]),
           "ideas": max(0.0, over.get("ideas", CAPS["ideas"]) - sum(pipeline.values()))}
    out.update(pipeline)
    return out
TOL = 0.005                       # rounding tolerance on caps (0.5% of equity)

def norm(symbol: str) -> str:
    """Alpaca shows crypto positions as BTCUSD but takes orders as BTC/USD; prices use BTC-USD. One spelling for all."""
    s = symbol.upper().replace("/", "").replace("-", "")
    return s

CRYPTO_NORM = {norm(k): k for k in CRYPTO}
ENGINE_NORM = {norm(k) for k in ENGINE_ETFS} | set(CRYPTO_NORM)

def order_symbol(ticker: str) -> str:
    return CRYPTO[ticker][0] if ticker in CRYPTO else ticker

def is_crypto(symbol: str) -> bool: return norm(symbol) in CRYPTO_NORM

def key(symbol: str) -> str:
    """The spelling Alpaca uses in positions: BTCUSD for crypto, the ticker otherwise."""
    return norm(symbol) if is_crypto(symbol) else symbol

def to_order(symbol: str) -> str:
    """The spelling Alpaca wants in orders: BTC/USD for crypto, the ticker otherwise."""
    return CRYPTO[CRYPTO_NORM[norm(symbol)]][0] if is_crypto(symbol) else symbol

def name(symbol: str) -> str:
    n = norm(symbol)
    if n in CRYPTO_NORM: return CRYPTO[CRYPTO_NORM[n]][1]
    return ENGINE_ETFS.get(symbol, "ריבית" if symbol == CASH else symbol)

def sleeve_of(symbol: str, idea_symbols: set, pipe: dict | None = None) -> str:
    n = norm(symbol)
    if symbol == CASH: return "cash"
    if n in ENGINE_NORM: return "engine"
    if pipe and n in pipe: return pipe[n]
    if symbol in idea_symbols: return "ideas"
    return "manual"

def alerts_apply(symbol: str, pipe: dict | None = None) -> bool:
    """Stop/target position alerts are for stock trades only, never for engine funds, crypto, pipeline sleeves or the cash fund."""
    return symbol != CASH and norm(symbol) not in ENGINE_NORM and not (pipe and norm(symbol) in pipe)

def snapshot(account: dict, positions: list[dict], dead: set, idea_symbols: set, pipe: dict | None = None) -> dict:
    """Values per sleeve. equity excludes dead positions, so sizing never counts money that cannot be used."""
    val = {"engine": 0.0, "ideas": 0.0, "cash": 0.0, "manual": 0.0, "crypto": 0.0, "dead": 0.0}
    val.update({sid: 0.0 for sid in set((pipe or {}).values())})
    held = {}
    for p in positions:
        s, mv = p["symbol"], float(p["market_value"])
        if s in dead: val["dead"] += mv; continue
        sl = sleeve_of(s, idea_symbols, pipe); val[sl] += mv; held[s] = dict(sleeve=sl, value=mv, qty=float(p["qty"]))
        if is_crypto(s): val["crypto"] += mv
    equity = float(account["equity"]) - val["dead"]
    return dict(equity=equity, cash=float(account["cash"]), val=val, held=held, dead=sorted(dead))

def check_buy(snap: dict, sleeve: str, symbol: str, usd: float, shares: dict | None = None) -> str | None:
    """None if the buy is allowed, else the reason. Never lets total positions exceed equity (no borrowing)."""
    eq, v = snap["equity"], snap["val"]; sh = shares or {"engine": CAPS["engine"], "ideas": CAPS["ideas"]}
    if usd <= 0: return "empty order"
    if usd > snap["cash"] + 0.01: return f"not enough cash (${snap['cash']:,.0f} for ${usd:,.0f}): no borrowing"
    if sleeve == "engine":
        if v["engine"] + usd > (sh["engine"] + TOL) * eq: return f"engine above {sh['engine']:.0%} of the account"
        if is_crypto(symbol) and v["crypto"] + usd > (CAPS["crypto"] + TOL) * eq: return "crypto above 15% of the account"
    elif sleeve == "ideas":
        cur = snap["held"].get(key(symbol), {}).get("value", 0.0)
        if cur + usd > (CAPS["idea_each"] + TOL) * eq: return "one idea above 3% of the account"
        if v["ideas"] + usd > (sh["ideas"] + TOL) * eq: return f"ideas above {sh['ideas']:.0%} of the account"
    elif sleeve in sh:                                      # a pipeline sleeve
        if v.get(sleeve, 0.0) + usd > (sh[sleeve] + TOL) * eq: return f"{sleeve} above {sh[sleeve]:.0%} of the account"
    elif sleeve != "cash":
        return f"unknown sleeve {sleeve}"
    return None

def apply_buy(snap: dict, sleeve: str, symbol: str, usd: float) -> None:
    """Update the snapshot after a filled buy, so the next check sees it."""
    snap["cash"] -= usd; snap["val"][sleeve] += usd
    if is_crypto(symbol): snap["val"]["crypto"] += usd
    h = snap["held"].setdefault(key(symbol), dict(sleeve=sleeve, value=0.0, qty=0.0)); h["value"] += usd

def apply_sell(snap: dict, symbol: str, usd: float) -> None:
    h = snap["held"].get(key(symbol))
    if not h: return
    usd = min(usd, h["value"]); snap["cash"] += usd; snap["val"][h["sleeve"]] -= usd; h["value"] -= usd
    if is_crypto(symbol): snap["val"]["crypto"] -= usd

def client_id(sleeve: str, symbol: str) -> str:
    """Every order carries its owner, e.g. engine-20261228-XLE-1a2b3c4d (Alpaca allows up to 128 chars, must be unique)."""
    return f"{sleeve}-{datetime.now(timezone.utc):%Y%m%d}-{norm(symbol)}-{uuid.uuid4().hex[:8]}"

def sleeve_pnl(fills: list[dict], positions: list[dict], since: str, idea_symbols: set, dead: set, pipe: dict | None = None) -> dict:
    """Profit per sleeve from fills after `since` (ISO time) plus what is still held. Positions bought before `since` count
    from their value at the start only if they were bought after it, so old manual trades never pollute a sleeve."""
    pnl = {"engine": 0.0, "ideas": 0.0, "cash": 0.0, "manual": 0.0}
    pnl.update({sid: 0.0 for sid in set((pipe or {}).values())})
    bought = set()
    for f in fills:
        if f.get("transaction_time", "") < since: continue
        s = f["symbol"]
        if s in dead: continue
        sl = sleeve_of(s, idea_symbols, pipe); bought.add(norm(s))
        amt = float(f["qty"]) * float(f["price"])
        pnl[sl] += amt if f["side"] == "sell" else -amt
    for p in positions:
        s = p["symbol"]
        if s in dead or norm(s) not in bought: continue
        pnl[sleeve_of(s, idea_symbols, pipe)] += float(p["market_value"])
    return pnl
