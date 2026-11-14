#!/bin/bash
# Run on a fresh Ubuntu 22.04/24.04 server (e.g. a free Oracle Cloud VM or a ~$4/month VPS), as your normal user:
#   bash deploy/setup_vps.sh
# Then copy your secrets and database from the PC (see deploy/README.md) and start the service.
set -e
sudo apt-get update && sudo apt-get install -y git curl build-essential
curl -LsSf https://astral.sh/uv/install.sh | sh; export PATH="$HOME/.local/bin:$PATH"
cd "$(dirname "$0")/.." && uv sync
mkdir -p data logs reports
sed "s|__DIR__|$(pwd)|g; s|__USER__|$USER|g" deploy/market-agent.service | sudo tee /etc/systemd/system/market-agent.service >/dev/null
sudo systemctl daemon-reload && sudo systemctl enable market-agent
sudo timedatectl set-timezone UTC
echo "Installed. Copy .env and data/market.duckdb here, then: sudo systemctl start market-agent && journalctl -u market-agent -f"
