#!/bin/bash
# Prepares a fresh Ubuntu 24.04 server (Hetzner CX23 or similar) to run the market agent 24/7.
# Run ON THE SERVER, as root, once:   bash setup_vps.sh
# (deploy/move_to_server.sh copies this file to the server and runs it for you.)
#
# What it does: a normal user 'market' (the system never runs as root), firewall that only lets SSH in, automatic security
# updates, Python via uv, the two services (scheduler + phone app), and Tailscale for private HTTPS to your phone.
set -euo pipefail
U=market; HOME_U=/home/$U; DIR=$HOME_U/market_agent

[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -yq git curl rsync ufw unattended-upgrades build-essential
dpkg-reconfigure -f noninteractive unattended-upgrades
timedatectl set-timezone UTC

# a normal user that can log in with the same SSH key as root
id $U >/dev/null 2>&1 || { useradd -m -s /bin/bash $U; mkdir -p $HOME_U/.ssh; cp /root/.ssh/authorized_keys $HOME_U/.ssh/; chown -R $U:$U $HOME_U/.ssh; chmod 700 $HOME_U/.ssh; }

# SSH: keys only, no passwords
sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
systemctl reload ssh || systemctl reload sshd || true

# firewall: only SSH from outside. The phone app is reached through Tailscale, never through an open port.
ufw default deny incoming; ufw default allow outgoing; ufw allow OpenSSH; ufw --force enable

# Python environment (as the normal user)
sudo -u $U bash -c 'curl -LsSf https://astral.sh/uv/install.sh | sh'
mkdir -p $DIR && chown $U:$U $DIR

for svc in market-agent market-agent-app; do
  sed "s|__DIR__|$DIR|g; s|__USER__|$U|g" $(dirname "$0")/$svc.service > /etc/systemd/system/$svc.service
done
systemctl daemon-reload; systemctl enable market-agent market-agent-app

# Tailscale: private network between the server and your phone, with real HTTPS (needed for the app and its notifications)
command -v tailscale >/dev/null || curl -fsSL https://tailscale.com/install.sh | sh
echo
echo "Server ready. Next: 'tailscale up' on the server (it prints a link to sign in), then move_to_server.sh copies the code and data."
