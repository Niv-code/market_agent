"""Start the phone app's server.
    .venv/bin/python scripts/app_run.py [--port 8080]
Listens on 127.0.0.1 only. On the server, Tailscale serves it over HTTPS to your phone (deploy/README.md)."""
import argparse
import uvicorn
from market_agent.app.server import create_app

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, default=8080); a = ap.parse_args()
    uvicorn.run(create_app(), host="127.0.0.1", port=a.port, proxy_headers=True, forwarded_allow_ips="127.0.0.1", log_level="warning")
