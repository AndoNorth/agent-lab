#!/usr/bin/env bash
# Tests that .claude/skills/verify-sfct-shared/scripts/prune-stale.sh removes the stack of a checkout that is gone
# (containers, compose networks, labelled volumes, the ai-atm-<suffix> network) and nothing else: not a stack whose
# checkout still exists, not another project's resources, not volumes without the compose label.
# Leftover stacks of deleted worktrees exhausted Docker's address pools and stopped new copies from starting.
# Runs against the real Docker daemon on two suffixes of its own, named through SFCT_PRUNE_ONLY so no real stack is looked
# at. Pulls no image. Usage: scripts/test-prune-stale.sh
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
prune="$root/.claude/skills/verify-sfct-shared/scripts/prune-stale.sh"
hex="$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')"
gone="-v$hex" kept="-vf$(printf %s "$hex" | cut -c1-5)"
work="$(mktemp -d)"
image="sfct-test-prune-image$gone"
P=com.docker.compose.project W=com.docker.compose.project.working_dir
cleanup() {
  for s in "$gone" "$kept"; do
    for k in temporal n8n-compose ticket-agent; do
      docker rm -f -v "t-$k$s" >/dev/null 2>&1 || true
      docker network rm "net-$k$s" >/dev/null 2>&1 || true
      docker volume rm "vol-$k$s" >/dev/null 2>&1 || true
    done
    docker network rm "ai-atm$s" >/dev/null 2>&1 || true
  done
  docker rm -f t-bystander >/dev/null 2>&1 || true
  docker volume rm vol-unlabelled-$hex vol-other-$hex >/dev/null 2>&1 || true
  docker network rm net-other-$hex >/dev/null 2>&1 || true
  docker rmi "$image" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
fails=0
ok() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }
tar -cf "$work/empty.tar" --files-from /dev/null
docker import "$work/empty.tar" "$image" >/dev/null
mkdir -p "$work/stacks/temporal"

# make_stack <suffix> <working dir>: one container, network and volume per compose project, plus the shared network.
make_stack() {
  local s="$1" dir="$2" k
  for k in temporal n8n-compose ticket-agent; do
    docker create --name "t-$k$s" --label "$P=$k$s" --label "$W=$dir" "$image" /none >/dev/null
    docker network create --label "$P=$k$s" --label "$W=$dir" "net-$k$s" >/dev/null
    docker volume create --label "$P=$k$s" --label "$W=$dir" "vol-$k$s" >/dev/null
  done
  docker network create --label agent-lab.created-by=stack.sh "ai-atm$s" >/dev/null
}
count() { # resources of a suffix still there
  local s="$1" k n=0
  for k in temporal n8n-compose ticket-agent; do
    docker container inspect "t-$k$s" >/dev/null 2>&1 && n=$((n + 1))
    docker network inspect "net-$k$s" >/dev/null 2>&1 && n=$((n + 1))
    docker volume inspect "vol-$k$s" >/dev/null 2>&1 && n=$((n + 1))
  done
  docker network inspect "ai-atm$s" >/dev/null 2>&1 && n=$((n + 1))
  echo "$n"
}

make_stack "$gone" "$work/deleted-worktree/stacks/temporal"
make_stack "$kept" "$work/stacks/temporal"
# Resources that look similar but are not a verify stack's: no compose label, and another project whose directory is gone.
docker volume create "vol-unlabelled-$hex" >/dev/null
docker volume create --label "$P=disyard-v$hex" --label "$W=$work/deleted-worktree" "vol-other-$hex" >/dev/null
docker network create --label "$P=disyard-v$hex" --label "$W=$work/deleted-worktree" "net-other-$hex" >/dev/null

export SFCT_PRUNE_ONLY="$gone $kept"
[ "$(count "$gone")" = 10 ] && [ "$(count "$kept")" = 10 ] || { fail "setup did not make both stacks"; exit 1; }

"$prune" --dry-run >/dev/null
[ "$(count "$gone")" = 10 ] && ok "--dry-run removes nothing" || fail "--dry-run removed resources of the gone stack"

"$prune" >/dev/null
[ "$(count "$gone")" = 0 ] && ok "the stack of a deleted checkout is removed whole: containers, networks, volumes, ai-atm" \
  || fail "$(count "$gone") of 10 resources of the gone stack remain"
[ "$(count "$kept")" = 10 ] && ok "a stack whose checkout still exists is untouched" || fail "the kept stack lost resources"
docker volume inspect "vol-unlabelled-$hex" >/dev/null 2>&1 && docker volume inspect "vol-other-$hex" >/dev/null 2>&1 \
  && docker network inspect "net-other-$hex" >/dev/null 2>&1 \
  && ok "an unlabelled volume and another project's resources are untouched" || fail "a bystander was removed"

# The checkout goes away: the next run removes the second stack too.
rmdir "$work/stacks/temporal" "$work/stacks"
"$prune" >/dev/null
[ "$(count "$kept")" = 0 ] && ok "a stack is removed once its checkout is deleted" || fail "the stack of a deleted checkout remains"

echo "$fails failure(s)"
[ "$fails" = 0 ]
