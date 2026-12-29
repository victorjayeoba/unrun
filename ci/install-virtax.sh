#!/usr/bin/env bash
# Installs virtax on this server alone, over SSH to itself, and writes .virtax/env.
set -euo pipefail

export VIRTAX_VERSION=${VIRTAX_VERSION:-0.1.26}
pool=${VIRTAX_POOL:-32GiB}
away=${VIRTAX_PUT_AWAY:-8GiB}

# The pool, the put-away file and the 20 GiB virtax keeps free.
if [ "$(df --output=avail -BG / | tail -1 | tr -dc 0-9)" -lt 62 ]; then
  echo "virtax needs 62 GiB of free disk here" >&2
  exit 1
fi
if sudo iptables -nL DOCKER-USER > /dev/null 2>&1; then
  # Docker drops forwarded packets, which would leave the machines without internet.
  sudo iptables -I DOCKER-USER -s 10.64.0.0/10 -j ACCEPT
  sudo iptables -I DOCKER-USER -d 10.64.0.0/10 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
fi

mkdir -p .virtax && cd .virtax

if [ ! -f key ]; then
  ssh-keygen -q -t ed25519 -N "" -f key
  mkdir -p ~/.ssh && chmod 700 ~/.ssh
  cat key.pub >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys
  cat >> ~/.ssh/config <<SSH
Host virtax-self
  HostName 127.0.0.1
  User $(id -un)
  IdentityFile $PWD/key
  StrictHostKeyChecking no
  UserKnownHostsFile /dev/null
  LogLevel ERROR
SSH
fi
command -v sshd > /dev/null || sudo apt-get install -y -qq openssh-server
sudo systemctl start ssh
ssh virtax-self 'sudo -n true'

curl -fsSL https://storage.googleapis.com/virtax-releases/install-virtax-install.sh | sh
curl -fsSL https://storage.googleapis.com/virtax-releases/install-vx.sh | sh

read -r card address < <(ip -4 route get 1.1.1.1 | awk '{for (i = 1; i < NF; i++) {if ($i == "dev") d = $(i + 1); if ($i == "src") s = $(i + 1)}} END {print d, s}' | tail -1)

cat > cluster.toml <<TOML
[release]
url = "https://storage.googleapis.com/virtax-releases"
version = "$VIRTAX_VERSION"

[cluster]
ssh = "virtax-self"
at = "$address"
name_servers = ["1.1.1.1", "8.8.8.8"]

[[cluster.ranges]]
name = "ports"
use = "ports"
blocks = ["$address/32"]
only = [{ from = 30000, to = 32767 }]

[[cluster.ranges]]
name = "hosts"
use = "hosts"
blocks = ["$address/32"]

[cluster.worker]
outside = "$card"
put_away = { file = "/var/lib/virtax/put-away", size = "$away" }

[[control]]
name = "ctl-0"

[[worker]]
name = "worker-0"

[worker.storage.pools.local]
file = "/var/lib/virtax/pool.img"
size = "$pool"

[[ingress]]
name = "ingress-0"
addresses = ["$address"]
TOML

./virtax-install up cluster.toml --dry-run
./virtax-install up cluster.toml || ./virtax-install up cluster.toml

umask 077
cat > env <<ENV
export VIRTAX_API=$address
export VIRTAX_API_KEY=\$(cat "$PWD/.virtax-state/api-key")
export PATH="$HOME/.local/bin:\$PATH"
ENV
