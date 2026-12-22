#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 Lightsail instance for p-forex.
#
#   bash lightsail-setup.sh
#
# Run it as the default "ubuntu" user. It is safe to run again. It contains
# and asks for no secrets: .env is created by hand afterwards (see
# deploy/LIGHTSAIL.md).
#
# What it does:
#   1. Adds a 1 GB swap file (the 512 MB plan is tight while building).
#   2. Installs Docker and Compose from Ubuntu's own packages.
#   3. Caps Docker's log files so a year of heartbeats cannot fill the disk.
#   4. Makes a read-only GitHub deploy key and prints its public half.

set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
    echo "Run this as the ubuntu user, not as root." >&2
    exit 1
fi

echo "== 1/4 Swap"
if sudo swapon --show | grep -q .; then
    echo "Swap is already on."
else
    sudo fallocate -l 1G /swapfile
    sudo chmod 600 /swapfile
    sudo mkswap /swapfile >/dev/null
    sudo swapon /swapfile
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
    echo "Added a 1 GB swap file."
fi

echo "== 2/4 Docker"
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq docker.io docker-compose-v2 git
sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"

echo "== 3/4 Docker log size"
if [ ! -f /etc/docker/daemon.json ]; then
    echo '{ "log-driver": "json-file", "log-opts": { "max-size": "10m", "max-file": "3" } }' \
        | sudo tee /etc/docker/daemon.json >/dev/null
    sudo systemctl restart docker
    echo "Each container keeps at most 30 MB of logs."
else
    echo "/etc/docker/daemon.json already exists; left as it is."
fi

echo "== 4/4 GitHub deploy key"
KEY="$HOME/.ssh/p_forex_deploy"
mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
if [ ! -f "$KEY" ]; then
    ssh-keygen -q -t ed25519 -N "" -C "p-forex-lightsail" -f "$KEY"
fi
if ! grep -q "p_forex_deploy" "$HOME/.ssh/config" 2>/dev/null; then
    printf 'Host github.com\n    IdentityFile %s\n    IdentitiesOnly yes\n' "$KEY" >> "$HOME/.ssh/config"
    chmod 600 "$HOME/.ssh/config"
fi

echo
echo "Setup finished. Docker: $(docker --version 2>/dev/null || sudo docker --version)"
echo "Compose: $(sudo docker compose version)"
echo
echo "Add this PUBLIC key to the GitHub repository as a read-only deploy key"
echo "(Settings > Deploy keys > Add deploy key; leave 'Allow write access' off):"
echo
cat "$KEY.pub"
echo
echo "Then log out and back in (so the docker group applies) and continue with"
echo "step 4 of deploy/LIGHTSAIL.md."
