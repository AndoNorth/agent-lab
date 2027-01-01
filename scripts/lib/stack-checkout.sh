# The checkout an isolated copy of the stacks belongs to, recorded on an empty volume, agent-lab-checkout<suffix>.
# `stack.sh up` records it and `stack.sh down` keeps it, as `down` keeps the copy's data volumes and built images.
# Docker Compose labels its volumes and images with the project but no working directory, and the suffix is a one-way
# hash of the checkout path, so once a stopped copy's containers are gone this label is the only thing that says whose
# its volumes and images are. prune-stale.sh of the verify skill reads it to remove them once the checkout is deleted,
# and removes the record last.
# It is not a label on the compose volumes: Docker cannot relabel a volume, and Compose offers to recreate, losing its
# data, every existing volume whose labels differ from its compose file.
# Source this file, do not run it. scripts/test-prune-stale.sh tests it through prune-stale.sh.

STACK_CHECKOUT_LABEL=agent-lab.checkout

stack_checkout_volume() { # <suffix>
  echo "agent-lab-checkout$1"
}

stack_checkout_record() { # <suffix> <checkout directory>
  local volume recorded
  volume="$(stack_checkout_volume "$1")"
  if recorded="$(docker volume inspect -f "{{index .Labels \"$STACK_CHECKOUT_LABEL\"}}" "$volume" 2>/dev/null)"; then
    [ "$recorded" != "$2" ] || return 0
    # A suffix set by hand (SFCT_VERIFY_ID) can move a copy to another checkout, and a label cannot be changed in place.
    docker volume rm "$volume" >/dev/null
  fi
  docker volume create --label "$STACK_CHECKOUT_LABEL=$2" "$volume" >/dev/null
}

stack_checkout_forget() { # <suffix>
  local volume
  volume="$(stack_checkout_volume "$1")"
  docker volume inspect "$volume" >/dev/null 2>&1 || return 0
  docker volume rm "$volume" >/dev/null
}

# "<suffix>\t<checkout directory>" for every recorded copy.
stack_checkout_list() {
  docker volume ls --filter "label=$STACK_CHECKOUT_LABEL" --format "{{.Name}}	{{.Label \"$STACK_CHECKOUT_LABEL\"}}" \
    | sed -n "s/^$(stack_checkout_volume '')\([^	]*\)	/\1	/p"
}
