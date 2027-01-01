#!/usr/bin/env bash
# Tests that .claude/skills/verify-sfct-shared/scripts/prune-stale.sh removes the stack of a checkout that is gone
# (containers, compose networks, labelled volumes, the images compose built, the ai-atm-<suffix> network, the volume
# recording its checkout), and the volumes and images a stopped stack left once its recorded checkout is gone, and
# nothing else: not a stack, running or stopped, whose checkout still exists, not the volumes and images of a stopped
# stack that recorded no checkout, not another project's resources, not volumes without the compose label.
# Leftover stacks of deleted worktrees exhausted Docker's address pools and stopped new copies from starting, the
# volumes stacks stopped by cleanup.sh without --volumes left were never removed, and neither were the images any
# stopped stack left (ticket-agent-<suffix>-wrapper and the rest).
# The stacks are made by `docker compose create`, so they carry the labels real compose writes: the working directory on
# containers only, and the project on networks, volumes and built images. Hand-written labels that also put it on
# networks and volumes let a script that kept every real stack pass. Runs against the real Docker daemon on suffixes of
# its own, named through SFCT_PRUNE_ONLY so no real stack is looked at. Pulls no image: what compose builds starts
# FROM scratch. Usage: scripts/test-prune-stale.sh
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
prune="$root/.claude/skills/verify-sfct-shared/scripts/prune-stale.sh"
source "$root/scripts/lib/stack-network.sh"
source "$root/scripts/lib/stack-checkout.sh"
hex() { od -An -N3 -tx1 /dev/urandom | tr -d ' \n'; }
gone="-v$(hex)" kept="-v$(hex)" downed="-v$(hex)" emptied="-v$(hex)" parked="-v$(hex)" unrecorded="-v$(hex)"
other="disyard-v$(hex)"
work="$(mktemp -d)"
image="sfct-test-prune-image$gone"
P=com.docker.compose.project
# By label, so it finds what compose named; set -e holds inside the trap, so nothing already gone may fail it.
remove_project() {
  docker ps -aq --filter "label=$P=$1" | xargs -r docker rm -f -v >/dev/null 2>&1 || true
  docker network ls -q --filter "label=$P=$1" | xargs -r docker network rm >/dev/null 2>&1 || true
  docker volume ls -q --filter "label=$P=$1" | xargs -r docker volume rm >/dev/null 2>&1 || true
  docker image rm "$1-s" >/dev/null 2>&1 || true
}
cleanup() {
  for s in "$gone" "$kept" "$downed" "$emptied" "$parked" "$unrecorded"; do
    for k in temporal n8n-compose ticket-agent; do remove_project "$k$s"; done
    docker network rm "ai-atm$s" >/dev/null 2>&1 || true
    stack_checkout_forget "$s" || true
  done
  remove_project "$other"
  docker volume rm "vol-unlabelled$gone" >/dev/null 2>&1 || true
  docker rmi "$image" "ticket-agent$gone-unlabelled" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
fails=0
ok() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }
tar -cf "$work/empty.tar" --files-from /dev/null
docker import "$work/empty.tar" "$image" >/dev/null

# compose_create <project> <checkout> <kind> [shared network]: a compose project of one service with a named volume, on
# its default network and, as the real stacks are, on the shared network as an external one. The ticket-agent kind and
# any other project build their service's image, as the real ticket-agent stack does; temporal and n8n-compose do not.
compose_create() {
  local project="$1" dir="$2/stacks/$3" shared="${4:-}"
  mkdir -p "$dir"
  {
    printf 'services:\n  s:\n    command: /none\n'
    case "$3" in
      temporal | n8n-compose) printf '    image: %s\n    pull_policy: never\n' "$image" ;;
      *) printf '    build: .\n    pull_policy: build\n' ;;
    esac
    printf '    volumes: [data:/data]\n'
    [ -z "$shared" ] \
      || printf '    networks: [default, shared]\nnetworks:\n  shared: {external: true, name: %s}\n' "$shared"
    printf 'volumes:\n  data:\n'
  } >"$dir/compose.yml"
  printf 'FROM scratch\nCOPY compose.yml /\n' >"$dir/Dockerfile"
  local out
  out="$(docker compose -p "$project" -f "$dir/compose.yml" create 2>&1)" || { echo "$out" >&2; return 1; }
}
# make_stack <suffix> <checkout> [unrecorded]: the three compose projects of a verify stack, and the network and the
# record of its checkout stack.sh makes for them. `unrecorded` leaves the record out, as a stack.sh before it did.
make_stack() {
  local s="$1" k
  stack_network_create "ai-atm$s"
  [ "${3:-}" = unrecorded ] || stack_checkout_record "$s" "$2"
  for k in temporal n8n-compose ticket-agent; do compose_create "$k$s" "$2" "$k" "ai-atm$s"; done
}
# down_stack <suffix> [--volumes]: what cleanup.sh leaves. compose down removes the containers and networks and keeps
# the volumes and the built images, which record no working directory, and stack.sh down then removes the shared
# network. --volumes removes the volumes too, as cleanup.sh --volumes does, which keeps the record.
down_stack() {
  local k
  for k in temporal n8n-compose ticket-agent; do
    docker compose -p "$k$1" down >/dev/null 2>&1
    [ "${2:-}" != --volumes ] || docker volume ls -q --filter "label=$P=$k$1" | xargs -r docker volume rm >/dev/null
  done
  docker network rm "ai-atm$1" >/dev/null
}
count() { # resources of a suffix still there
  local s="$1" k n=0
  for k in temporal n8n-compose ticket-agent; do
    n=$((n + $(docker ps -aq --filter "label=$P=$k$s" | wc -l)))
    n=$((n + $(docker network ls -q --filter "label=$P=$k$s" | wc -l)))
    n=$((n + $(docker volume ls -q --filter "label=$P=$k$s" | wc -l)))
    docker image inspect "$k$s-s" >/dev/null 2>&1 && n=$((n + 1))
  done
  docker network inspect "ai-atm$s" >/dev/null 2>&1 && n=$((n + 1))
  docker volume inspect "$(stack_checkout_volume "$s")" >/dev/null 2>&1 && n=$((n + 1))
  echo "$n"
}

# Stacks stopped by cleanup.sh without --volumes, which leaves their volumes and images: one whose checkout is deleted,
# one whose checkout is still there, and one whose checkout is deleted but was never recorded, as by a stack.sh before
# it. And one stopped by cleanup.sh --volumes, which leaves only its images, whose checkout is deleted.
# Each is stopped before the next is made: Docker's default address pools hold 31 networks, and stacks already running
# on this daemon use some of them.
make_stack "$downed" "$work/downed-worktree"
down_stack "$downed"
make_stack "$emptied" "$work/emptied-worktree"
down_stack "$emptied" --volumes
make_stack "$parked" "$work/parked-worktree"
down_stack "$parked"
make_stack "$unrecorded" "$work/unrecorded-worktree" unrecorded
down_stack "$unrecorded"
make_stack "$gone" "$work/deleted-worktree"
make_stack "$kept" "$work/worktree"
# Resources that look similar but are not a verify stack's: no compose label, and another project whose checkout is gone.
docker volume create "vol-unlabelled$gone" >/dev/null
docker tag "$image" "ticket-agent$gone-unlabelled"
compose_create "$other" "$work/deleted-worktree" other
rm -rf "$work/deleted-worktree" "$work/downed-worktree" "$work/emptied-worktree" "$work/unrecorded-worktree"

# A stack's resources: 3 containers, 3 compose networks, 3 volumes, the ticket-agent image, ai-atm and the record.
export SFCT_PRUNE_ONLY="$gone $kept $downed $emptied $parked $unrecorded"
[ "$(count "$gone")" = 12 ] && [ "$(count "$kept")" = 12 ] && [ "$(count "$downed")" = 5 ] \
  && [ "$(count "$emptied")" = 2 ] && [ "$(count "$parked")" = 5 ] && [ "$(count "$unrecorded")" = 4 ] \
  || { fail "setup did not make the stacks"; exit 1; }

"$prune" --dry-run >/dev/null
[ "$(count "$gone")" = 12 ] && [ "$(count "$downed")" = 5 ] && [ "$(count "$emptied")" = 2 ] \
  && ok "--dry-run removes nothing" || fail "--dry-run removed resources of a gone stack"

"$prune" >/dev/null
[ "$(count "$gone")" = 0 ] \
  && ok "the stack of a deleted checkout is removed whole: containers, networks, volumes, image, ai-atm, the record" \
  || fail "$(count "$gone") of 12 resources of the gone stack remain"
[ "$(count "$kept")" = 12 ] && ok "a stack whose checkout still exists is untouched" || fail "the kept stack lost resources"
[ "$(count "$downed")" = 0 ] \
  && ok "the volumes and image a stopped stack left are removed once its recorded checkout is deleted" \
  || fail "$(count "$downed") of 5 resources of the stopped stack of a deleted checkout remain"
[ "$(count "$emptied")" = 0 ] \
  && ok "the image a stack stopped with --volumes left is removed once its recorded checkout is deleted" \
  || fail "$(count "$emptied") of 2 resources of the stack stopped with --volumes of a deleted checkout remain"
[ "$(count "$parked")" = 5 ] && ok "the volumes and image of a stopped stack whose checkout still exists are untouched" \
  || fail "the volumes or image of a stopped stack whose checkout exists were removed"
[ "$(count "$unrecorded")" = 4 ] && ok "the volumes and image of a stopped stack that recorded no checkout are untouched" \
  || fail "the volumes or image of a stopped stack that recorded no checkout were removed"
docker volume inspect "vol-unlabelled$gone" >/dev/null 2>&1 \
  && [ "$(docker volume ls -q --filter "label=$P=$other" | wc -l)" -eq 1 ] \
  && [ "$(docker ps -aq --filter "label=$P=$other" | wc -l)" -eq 1 ] \
  && [ "$(docker network ls -q --filter "label=$P=$other" | wc -l)" -eq 1 ] \
  && docker image inspect "$other-s" >/dev/null 2>&1 && docker image inspect "ticket-agent$gone-unlabelled" >/dev/null 2>&1 \
  && ok "an unlabelled volume, an unlabelled image and another project's resources are untouched" \
  || fail "a bystander was removed"

# The checkouts go away: the next run removes those stacks too.
rm -rf "$work/worktree" "$work/parked-worktree"
"$prune" >/dev/null
[ "$(count "$kept")" = 0 ] && [ "$(count "$parked")" = 0 ] && ok "a stack is removed once its checkout is deleted" \
  || fail "the stack of a deleted checkout remains"

echo "$fails failure(s)"
[ "$fails" = 0 ]
