#!/usr/bin/env bash
# One-time setup on a fresh Raspberry Pi OS (Bookworm or newer).
# Usage, from the project folder:  ./scripts/install-pi.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v docker >/dev/null 2>&1; then
  echo "==> Installing Docker"
  curl -fsSL https://get.docker.com | sh
  sudo usermod -aG docker "$USER"
  echo "    (log out and back in to use docker without sudo)"
fi

echo "==> Making sure Docker starts on boot"
sudo systemctl enable --now docker

if [ ! -f .env ]; then
  cp .env.example .env
  echo "==> Created .env with default settings (edit it to set ENDPOINT_URL)"
fi

echo "==> Building and starting the agent"
sudo docker compose up -d --build

sleep 5
echo
sudo docker compose ps
echo
echo "Done. Useful commands:"
echo "  curl localhost:8080/status            # queue, totals, last error"
echo "  sudo docker compose logs -f agent     # live logs"
echo "  sudo docker compose restart agent     # after editing .env"
