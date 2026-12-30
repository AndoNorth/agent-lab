# The Docker network the three stacks share (SFCT_NETWORK). Every compose file names it as external, so no compose
# command creates or removes it: `stack.sh up` creates it, and `stack.sh down` removes it again.
# Source this file, do not run it. scripts/test-stack-network.sh tests it through stack.sh.

# Marks a network `up` created. `down` removes the main stack's network only when it carries this, so an `ai-atm` a
# person made by hand with `docker network create`, as the setup guides and CI do, stays.
STACK_NETWORK_LABEL=agent-lab.created-by=stack.sh

stack_network_create() { # <name>
  docker network inspect "$1" >/dev/null 2>&1 || docker network create --label "$STACK_NETWORK_LABEL" "$1" >/dev/null
}

# Each network holds a subnet from Docker's address pools. Isolated copies that leave theirs behind use the pools up, and
# then no new network, and so no new copy, can be made.
# <isolated> is yes for an isolated copy's own network (ai-atm<suffix>). Only `up` makes one, so it is removed even
# without the label, which a network an older stack.sh made lacks.
# A stopped container counts as using the network: Docker removes a network a stopped container still names, and that
# container then cannot start. Prints what it did with the network.
stack_network_remove_if_unused() { # <name> <isolated: yes|no>
  local made_by users
  made_by="$(docker network inspect -f "{{index .Labels \"${STACK_NETWORK_LABEL%%=*}\"}}" "$1" 2>/dev/null)" || return 0
  if [ "$made_by" != "${STACK_NETWORK_LABEL#*=}" ] && [ "$2" != yes ]; then
    echo "kept network $1: stack.sh up did not create it"
    return 0
  fi
  users="$(docker ps -aq --filter "network=$1" | wc -l | tr -d ' ')"
  if [ "$users" -gt 0 ]; then
    echo "kept network $1: $users container(s) still on it"
    return 0
  fi
  docker network rm "$1" >/dev/null
  echo "removed network $1"
}
