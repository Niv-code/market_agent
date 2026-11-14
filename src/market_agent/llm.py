"""DeepSeek client with a HARD daily budget, cost logging and response caching.

 * every call is checked BEFORE it is sent: logged spend today + worst-case cost of this call must fit the cap
 * spend is logged from the API's own usage numbers (cache-hit / cache-miss input tokens, output tokens)
 * identical requests (same model + messages + params) are served from cache for free
 * budget uses PEAK prices, so the logged cost is an upper bound of the real bill
"""
from __future__ import annotations
import hashlib, json, time
from datetime import datetime, timezone
from pathlib import Path
import requests, yaml
from . import env

CFG = yaml.safe_load((Path(__file__).resolve().parents[2] / "config/llm.yaml").read_text())

class BudgetExceeded(RuntimeError): pass

def ensure_tables(con):
    con.execute("""CREATE TABLE IF NOT EXISTS llm_usage (ts TIMESTAMP, day DATE, model VARCHAR, purpose VARCHAR,
                   in_hit BIGINT, in_miss BIGINT, out_tokens BIGINT, cost_usd DOUBLE, cached BOOLEAN)""")
    con.execute("CREATE TABLE IF NOT EXISTS llm_cache (key VARCHAR PRIMARY KEY, model VARCHAR, response VARCHAR, ts TIMESTAMP)")

def cost_usd(model: str, in_hit: int, in_miss: int, out: int) -> float:
    p = CFG["prices"][model]
    return (in_hit * p["hit"] + in_miss * p["miss"] + out * p["out"]) / 1e6

def spent_today(con, day=None) -> float:
    day = day or datetime.now(timezone.utc).date()
    return con.execute("SELECT coalesce(sum(cost_usd),0) FROM llm_usage WHERE day=? AND NOT cached", [day]).fetchone()[0]

def _worst_case(model: str, messages: list[dict], max_tokens: int) -> float:
    est_in = sum(len(m["content"]) for m in messages) / 3.0          # generous: ~3 chars/token
    return cost_usd(model, 0, int(est_in), max_tokens)

def chat(con, tier: str, messages: list[dict], purpose: str, max_tokens: int = 600, json_mode: bool = True,
         thinking: bool | None = None, use_cache: bool = True, notify=None) -> dict:
    """tier: 'bulk' (flash) or 'deep' (pro). Returns {'text', 'cost_usd', 'cached', 'usage'}."""
    ensure_tables(con)
    model = CFG["models"][tier]
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0}
    if json_mode: body["response_format"] = {"type": "json_object"}
    if thinking is not None:                    # DeepSeek models THINK BY DEFAULT; reasoning tokens eat max_tokens and cost money
        body["thinking"] = {"type": "enabled" if thinking else "disabled"}
    key = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if use_cache:
        hit = con.execute("SELECT response FROM llm_cache WHERE key=?", [key]).fetchone()
        if hit:
            con.execute("INSERT INTO llm_usage VALUES (?,?,?,?,0,0,0,0,TRUE)", [now, now.date(), model, purpose])
            return {"text": hit[0], "cost_usd": 0.0, "cached": True, "usage": {}}
    cap, spent, worst = CFG["daily_cap_usd"], spent_today(con, now.date()), _worst_case(model, messages, max_tokens)
    if spent + worst > cap:
        if notify: notify(f"⚠ LLM daily budget reached: ${spent:.2f} of ${cap:.2f} spent. Agent paused until tomorrow (UTC).")
        raise BudgetExceeded(f"spent ${spent:.4f} + worst case ${worst:.4f} would exceed the ${cap:.2f} daily cap")
    key_api = env.get("DEEPSEEK_API_KEY")
    if not key_api: raise RuntimeError("DEEPSEEK_API_KEY missing in .env")
    for attempt in range(3):
        try:
            r = requests.post(f"{CFG['base_url']}/chat/completions", json=body, timeout=120,
                              headers={"Authorization": f"Bearer {key_api}"})
            if r.status_code in (429, 500, 502, 503): time.sleep(2 ** attempt); continue
            r.raise_for_status(); break
        except requests.RequestException:
            if attempt == 2: raise
            time.sleep(2 ** attempt)
    j = r.json(); u = j.get("usage", {})
    hit_t = u.get("prompt_cache_hit_tokens", 0); miss_t = u.get("prompt_cache_miss_tokens", u.get("prompt_tokens", 0) - hit_t)
    out_t = u.get("completion_tokens", 0); c = cost_usd(model, hit_t, miss_t, out_t)
    text = j["choices"][0]["message"]["content"]
    con.execute("INSERT INTO llm_usage VALUES (?,?,?,?,?,?,?,?,FALSE)", [now, now.date(), model, purpose, hit_t, miss_t, out_t, c])
    con.execute("INSERT OR REPLACE INTO llm_cache VALUES (?,?,?,?)", [key, model, text, now])
    return {"text": text, "cost_usd": c, "cached": False, "usage": u}
