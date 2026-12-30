#!/usr/bin/env bash
# Tests that `stack.sh down` removes the shared network `stack.sh up` created once no container is on it, and keeps it
# while a container, even a stopped one, is on it or when a person made it by hand. An isolated copy that leaves its
# network behind holds a subnet of Docker's address pools, and enough of them stop any new copy from starting.
# Runs against the real Docker daemon, on a stack suffix of its own: it never touches a running stack or its network.
# Needs Docker and nothing else, pulls no image. Usage: scripts/test-stack-network.sh
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$root/scripts/lib/stack-network.sh"

suffix="-tnet$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
net="ai-atm$suffix"
image="sfct-test-empty$suffix"
holder="sfct-test-holder$suffix"
work="$(mktemp -d)"
trap 'docker rm -f "$holder" >/dev/null 2>&1; docker network rm "$net" >/dev/null 2>&1; docker rmi "$image" >/dev/null 2>&1; rm -rf "$work"' EXIT
fails=0
ok() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }
exists() { docker network inspect "$net" >/dev/null 2>&1; }

# down reads the env files as a fresh clone has them, from the examples: compose interpolates every service even to stop
# nothing, and refuses an empty SFCT_INTEGRATION_KEY.
sed 's/^SFCT_INTEGRATION_KEY=.*/SFCT_INTEGRATION_KEY=test/' "$root/stacks/n8n/.env.example" >"$work/n8n.env"
sed 's/^SFCT_INTEGRATION_KEY=.*/SFCT_INTEGRATION_KEY=test/' "$root/stacks/ticket-agent/.env.example" >"$work/agent.env"
expect() { # <name> <yes|no: the network is there after down>
  local said status=0 there
  said="$(env -u SFCT_NETWORK -u SFCT_N8N_DEFAULT_NETWORK SFCT_STACK_SUFFIX="$suffix" SFCT_N8N_ENV_FILE="$work/n8n.env" \
    SFCT_AGENT_ENV_FILE="$work/agent.env" "$root/scripts/stack.sh" mock down 2>&1)" || status=$?
  there="$(exists && echo yes || echo no)"
  if [ "$status" = 0 ] && [ "$there" = "$2" ]; then
    ok "$1"
  else
    fail "$1 (down exited $status; network there after down: expected $2, got $there; down said: $(grep -i network <<<"$said" || echo "nothing about a network"))"
  fi
}
# An image with no files: `docker create` never runs its command, so the holder needs no pull.
tar -cf "$work/empty.tar" --files-from /dev/null
docker import "$work/empty.tar" "$image" >/dev/null

stack_network_create "$net"
expect "down removes the network up created when no container is on it" no

stack_network_create "$net"
docker create --name "$holder" --network "$net" "$image" /none >/dev/null
expect "down keeps the network while a stopped container is on it" yes
docker rm "$holder" >/dev/null
expect "down removes the network once that container is gone" no

docker network rm "$net" >/dev/null 2>&1 || true
docker network create "$net" >/dev/null
expect "down keeps a network made by hand" yes

[ "$fails" = 0 ] && echo "stack network: all passed" || { echo "stack network: $fails failed"; exit 1; }
