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
copy_net="ai-atm$suffix"
# A network name the caller chooses with SFCT_NETWORK is not an isolated copy's own, as the main stack's ai-atm is not:
# it stands in for that one, so the test never touches the real ai-atm.
own_net="sfct-test-net$suffix"
image="sfct-test-empty$suffix"
holder="sfct-test-holder$suffix"
work="$(mktemp -d)"
# set -e holds inside the trap too, so each removal of something a passing run already removed must not fail it.
cleanup() {
  docker rm -f "$holder" >/dev/null 2>&1 || true
  docker network rm "$copy_net" >/dev/null 2>&1 || true
  docker network rm "$own_net" >/dev/null 2>&1 || true
  docker rmi "$image" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
fails=0
ok() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }

# down reads the env files as a fresh clone has them, from the examples: compose interpolates every service even to stop
# nothing, and refuses an empty SFCT_INTEGRATION_KEY.
sed 's/^SFCT_INTEGRATION_KEY=.*/SFCT_INTEGRATION_KEY=test/' "$root/stacks/n8n/.env.example" >"$work/n8n.env"
sed 's/^SFCT_INTEGRATION_KEY=.*/SFCT_INTEGRATION_KEY=test/' "$root/stacks/ticket-agent/.env.example" >"$work/agent.env"
expect() { # <name> <network> <yes|no: the network is there after down>
  local said status=0 there chosen=()
  [ "$2" = "$copy_net" ] || chosen=(SFCT_NETWORK="$2")
  said="$(env -u SFCT_NETWORK -u SFCT_N8N_DEFAULT_NETWORK SFCT_STACK_SUFFIX="$suffix" SFCT_N8N_ENV_FILE="$work/n8n.env" \
    SFCT_AGENT_ENV_FILE="$work/agent.env" ${chosen[@]+"${chosen[@]}"} "$root/scripts/stack.sh" mock down 2>&1)" || status=$?
  there="$(docker network inspect "$2" >/dev/null 2>&1 && echo yes || echo no)"
  if [ "$status" = 0 ] && [ "$there" = "$3" ]; then
    ok "$1"
  else
    fail "$1 (down exited $status; network there after down: expected $3, got $there; down said: $(grep -i network <<<"$said" || echo "nothing about a network"))"
  fi
}
# An image with no files: `docker create` never runs its command, so the holder needs no pull.
tar -cf "$work/empty.tar" --files-from /dev/null
docker import "$work/empty.tar" "$image" >/dev/null

stack_network_create "$copy_net"
expect "down removes the copy's network up created when no container is on it" "$copy_net" no

stack_network_create "$copy_net"
docker create --name "$holder" --network "$copy_net" "$image" /none >/dev/null
expect "down keeps the copy's network while a stopped container is on it" "$copy_net" yes
docker rm "$holder" >/dev/null
expect "down removes the copy's network once that container is gone" "$copy_net" no

docker network rm "$copy_net" >/dev/null 2>&1 || true
docker network create "$copy_net" >/dev/null
expect "down removes the copy's network that an older up made without the label" "$copy_net" no

stack_network_create "$own_net"
expect "down removes a chosen network up created" "$own_net" no

docker network rm "$own_net" >/dev/null 2>&1 || true
docker network create "$own_net" >/dev/null
expect "down keeps a chosen network made by hand" "$own_net" yes

[ "$fails" = 0 ] && echo "stack network: all passed" || { echo "stack network: $fails failed"; exit 1; }
