"""Verify the DeepSeek key and the real model IDs (costs a fraction of a cent):  .venv/bin/python scripts/llm_check.py"""
import requests
from market_agent import env, llm
from market_agent.db import connect
k = env.get("DEEPSEEK_API_KEY")
if not k: raise SystemExit("DEEPSEEK_API_KEY is empty in .env")
r = requests.get(f"{llm.CFG['base_url']}/models", headers={"Authorization": f"Bearer {k}"}, timeout=30)
print("status", r.status_code)
ids = [m["id"] for m in r.json().get("data", [])] if r.ok else []
print("models the API accepts:", ids or r.text[:200])
for tier, name in llm.CFG["models"].items(): print(f"  config {tier}: {name} -> {'OK' if name in ids else 'NOT FOUND, fix config/llm.yaml'}")
bal = requests.get(f"{llm.CFG['base_url']}/user/balance", headers={"Authorization": f"Bearer {k}"}, timeout=30)
print("balance:", bal.json() if bal.ok else f"unavailable ({bal.status_code})")
