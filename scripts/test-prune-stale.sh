#!/usr/bin/env bash
# Tests that .claude/skills/verify-sfct-shared/scripts/prune-stale.sh removes the stack of a checkout that is gone
# (containers, compose networks, labelled volumes, the ai-atm-<suffix> network, the volume recording its checkout), and
# the volumes a stopped stack left once its recorded checkout is gone, and nothing else: not a stack, running or stopped,
# whose checkout still exists, not the volumes of a stopped stack that recorded no checkout, not another project's
# resources, not volumes without the compose label.
# Leftover stacks of deleted worktrees exhausted Docker's address pools and stopped new copies from starting, and the
# volumes stacks stopped by cleanup.sh without --volumes left were never removed.
# The stacks are made by `docker compose create`, so they carry the labels real compose writes: the working directory on
# containers only. Hand-written labels that also put it on networks and volumes let a script that kept every real stack
# pass. Runs against the real Docker daemon on suffixes of its own, named through SFCT_PRUNE_ONLY so no real stack is
# looked at. Pulls no image. Usage: scripts/test-prune-stale.sh
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
prune="$root/.claude/skills/verify-sfct-shared/scripts/prune-stale.sh"
source "$root/scripts/lib/stack-network.sh"
source "$root/scripts/lib/stack-checkout.sh"
hex() { od -An -N3 -tx1 /dev/urandom | tr -d ' \n'; }
gone="-v$(hex)" kept="-v$(hex)" downed="-v$(hex)" parked="-v$(hex)" unrecorded="-v$(hex)" other="disyard-v$(hex)"
work="$(mktemp -d)"
image="sfct-test-prune-image$gone"
P=com.docker.compose.project
# By label, so it finds what compose named; set -e holds inside the trap, so nothing already gone may fail it.
remove_project() {
  docker ps -aq --filter "label=$P=$1" | xargs -r docker rm -f -v >/dev/null 2>&1 || true
  docker network ls -q --filter "label=$P=$1" | xargs -r docker network rm >/dev/null 2>&1 || true
  docker volume ls -q --filter "label=$P=$1" | xargs -r docker volume rm >/dev/null 2>&1 || true
}
cleanup() {
  for s in "$gone" "$kept" "$downed" "$parked" "$unrecorded"; do
    for k in temporal n8n-compose ticket-agent; do remove_project "$k$s"; done
    docker network rm "ai-atm$s" >/dev/null 2>&1 || true
    stack_checkout_forget "$s" || true
  done
  remove_project "$other"
  docker volume rm "vol-unlabelled$gone" >/dev/null 2>&1 || true
  docker rmi "$image" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
fails=0
ok() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }
tar -cf "$work/empty.tar" --files-from /dev/null
docker import "$work/empty.tar" "$image" >/dev/null

# compose_create <project> <checkout> <kind> [shared network]: a compose project of one service with a named volume, on
# its default network and, as the real stacks are, on the shared network as an external one.
compose_create() {
  local project="$1" dir="$2/stacks/$3" shared="${4:-}"
  mkdir -p "$dir"
  {
    printf 'services:\n  s:\n    image: %s\n    command: /none\n    pull_policy: never\n' "$image"
    printf '    volumes: [data:/data]\n'
    [ -z "$shared" ] \
      || printf '    networks: [default, shared]\nnetworks:\n  shared: {external: true, name: %s}\n' "$shared"
    printf 'volumes:\n  data:\n'
  } >"$dir/compose.yml"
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
# down_stack <suffix>: what cleanup.sh without --volumes leaves. compose down removes the containers and networks and
# keeps the volumes, which record no working directory, and stack.sh down then removes the shared network.
down_stack() {
  local k
  for k in temporal n8n-compose ticket-agent; do docker compose -p "$k$1" down >/dev/null 2>&1; done
  docker network rm "ai-atm$1" >/dev/null
}
count() { # resources of a suffix still there
  local s="$1" k n=0
  for k in temporal n8n-compose ticket-agent; do
    n=$((n + $(docker ps -aq --filter "label=$P=$k$s" | wc -l)))
    n=$((n + $(docker network ls -q --filter "label=$P=$k$s" | wc -l)))
    n=$((n + $(docker volume ls -q --filter "label=$P=$k$s" | wc -l)))
  done
  docker network inspect "ai-atm$s" >/dev/null 2>&1 && n=$((n + 1))
  docker volume inspect "$(stack_checkout_volume "$s")" >/dev/null 2>&1 && n=$((n + 1))
  echo "$n"
}

make_stack "$gone" "$work/deleted-worktree"
make_stack "$kept" "$work/worktree"
# Stacks stopped by cleanup.sh without --volumes, which leaves only their volumes: one whose checkout is deleted, one
# whose checkout is still there, and one whose checkout is deleted but was never recorded, as by a stack.sh before it.
make_stack "$downed" "$work/downed-worktree"
make_stack "$parked" "$work/parked-worktree"
make_stack "$unrecorded" "$work/unrecorded-worktree" unrecorded
for s in "$downed" "$parked" "$unrecorded"; do down_stack "$s"; done
# Resources that look similar but are not a verify stack's: no compose label, and another project whose checkout is gone.
docker volume create "vol-unlabelled$gone" >/dev/null
compose_create "$other" "$work/deleted-worktree" other
rm -rf "$work/deleted-worktree" "$work/downed-worktree" "$work/unrecorded-worktree"

export SFCT_PRUNE_ONLY="$gone $kept $downed $parked $unrecorded"
[ "$(count "$gone")" = 11 ] && [ "$(count "$kept")" = 11 ] && [ "$(count "$downed")" = 4 ] \
  && [ "$(count "$parked")" = 4 ] && [ "$(count "$unrecorded")" = 3 ] || { fail "setup did not make the stacks"; exit 1; }

"$prune" --dry-run >/dev/null
[ "$(count "$gone")" = 11 ] && [ "$(count "$downed")" = 4 ] && ok "--dry-run removes nothing" \
  || fail "--dry-run removed resources of a gone stack"

"$prune" >/dev/null
[ "$(count "$gone")" = 0 ] \
  && ok "the stack of a deleted checkout is removed whole: containers, networks, volumes, ai-atm, the checkout record" \
  || fail "$(count "$gone") of 11 resources of the gone stack remain"
[ "$(count "$kept")" = 11 ] && ok "a stack whose checkout still exists is untouched" || fail "the kept stack lost resources"
[ "$(count "$downed")" = 0 ] && ok "the volumes a stopped stack left are removed once its recorded checkout is deleted" \
  || fail "$(count "$downed") of 4 volumes of the stopped stack of a deleted checkout remain"
[ "$(count "$parked")" = 4 ] && ok "the volumes of a stopped stack whose checkout still exists are untouched" \
  || fail "the volumes of a stopped stack whose checkout exists were removed"
[ "$(count "$unrecorded")" = 3 ] && ok "the volumes of a stopped stack that recorded no checkout are untouched" \
  || fail "the volumes of a stopped stack that recorded no checkout were removed"
docker volume inspect "vol-unlabelled$gone" >/dev/null 2>&1 \
  && [ "$(docker volume ls -q --filter "label=$P=$other" | wc -l)" -eq 1 ] \
  && [ "$(docker ps -aq --filter "label=$P=$other" | wc -l)" -eq 1 ] \
  && [ "$(docker network ls -q --filter "label=$P=$other" | wc -l)" -eq 1 ] \
  && ok "an unlabelled volume and another project's resources are untouched" || fail "a bystander was removed"

# The checkouts go away: the next run removes those stacks too.
rm -rf "$work/worktree" "$work/parked-worktree"
"$prune" >/dev/null
[ "$(count "$kept")" = 0 ] && [ "$(count "$parked")" = 0 ] && ok "a stack is removed once its checkout is deleted" \
  || fail "the stack of a deleted checkout remains"

echo "$fails failure(s)"
[ "$fails" = 0 ]
